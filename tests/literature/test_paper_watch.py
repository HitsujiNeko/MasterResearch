"""paper_watch.py（OpenAlex 新着文献ウォッチ）のテスト。

ネットワークアクセスは monkeypatch でモックし、検索式生成・日付計算・
新着取得のページング・突合（既登録の除外）・重複排除・スコア降順・
取得失敗時のスキップ・テーブル整形・CLI の動作を検証する。
"""

from __future__ import annotations

import datetime as dt
import logging
from pathlib import Path
from typing import Any

import pytest

from src.literature import openalex, paper_watch
from tests.helpers import log_messages


# ---------------------------------------------------------------------------
# 語彙共有の保証
# ---------------------------------------------------------------------------
def test_core_search_terms_are_shared_vocabulary() -> None:
    # 中核語はすべて openalex の KEYWORD_WEIGHTS に定義されている（語彙のドリフト防止）
    """検索語はすべて採点用のキーワード表にも含まれる（語彙を共有している）。"""
    for term in paper_watch.CORE_SEARCH_TERMS:
        assert term in openalex.KEYWORD_WEIGHTS


# ---------------------------------------------------------------------------
# 日付・検索式
# ---------------------------------------------------------------------------
def test_default_from_date_subtracts_days() -> None:
    """既定の開始日は、今日から指定日数をさかのぼった日付になる。"""
    today = dt.date(2026, 7, 22)
    assert paper_watch.default_from_date(7, today) == "2026-07-15"


def test_build_search_filter_includes_date_and_core_terms() -> None:
    """検索フィルタに開始日と、検索語を OR でつないだ全文検索の条件が入る。"""
    filter_value = paper_watch.build_search_filter("2026-07-15")
    assert filter_value.startswith("from_publication_date:2026-07-15,")
    assert "title_and_abstract.search:" in filter_value
    assert '"land surface temperature"' in filter_value
    assert " OR " in filter_value


# ---------------------------------------------------------------------------
# 新着取得（ネットワークをモック）
# ---------------------------------------------------------------------------
def _work(
    work_id: str,
    doi: str | None = None,
    title: str = "",
    year: int | None = 2026,
) -> dict[str, Any]:
    return {
        "id": f"https://openalex.org/{work_id}",
        "doi": doi,
        "title": title,
        "publication_year": year,
        "primary_location": {"source": {"display_name": "Some Journal"}},
        "abstract_inverted_index": None,
    }


def _full_page(start: int) -> dict[str, Any]:
    """ID が start から連番の work を1ページ分（PER_PAGE 件）含むページを返す。"""
    return {"results": [_work(f"W{start + i}") for i in range(openalex.PER_PAGE)]}


def test_fetch_recent_paginates_with_page_number(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 満杯のページが続く間は page=1,2,... で送り、件数が1ページ未満のページで終わる
    """ページが満杯なら、ページ番号を進めて続きを取得する。"""
    pages = [_full_page(0), {"results": [_work("W_last")]}]
    calls: list[str] = []

    def fake_safe_fetch(url: str, timeout: int) -> dict[str, Any] | None:
        calls.append(url)
        return pages.pop(0)

    monkeypatch.setattr(openalex, "safe_fetch", fake_safe_fetch)
    works, ok = paper_watch.fetch_recent("2026-07-15", None, 5, max_results=1000)
    assert ok is True
    assert len(works) == openalex.PER_PAGE + 1
    assert works[-1]["id"] == "https://openalex.org/W_last"
    assert len(calls) == 2
    # cursor ではなくページ番号で2ページ目を要求している
    assert "&page=2&" in calls[1]
    # 全ページで、検索式の後ろに新しい順・同日は ID 順の並び順を付け、ページの境目を安定させている
    for url in calls:
        assert "&sort=publication_date:desc,ids.openalex&" in url
    assert "cursor" not in calls[1]


def test_fetch_recent_respects_max_results(monkeypatch: pytest.MonkeyPatch) -> None:
    """取得件数が上限を超えないよう打ち切る。"""

    def fake_safe_fetch(url: str, timeout: int) -> dict[str, Any] | None:
        return {
            "results": [_work("W1"), _work("W2"), _work("W3")],
        }

    monkeypatch.setattr(openalex, "safe_fetch", fake_safe_fetch)
    works, ok = paper_watch.fetch_recent("2026-07-15", None, 5, max_results=2)
    assert ok is True
    assert len(works) == 2


def test_fetch_recent_keeps_partial_results_when_later_page_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1ページ目成功・2ページ目失敗（None）でも、取得済みの1ページ目結果を破棄しない
    """2 ページ目以降の取得に失敗しても、それまでの結果を成功扱いで返す。"""
    pages: list[dict[str, Any] | None] = [
        _full_page(0),
        None,  # 2ページ目で取得失敗
    ]

    def fake_safe_fetch(url: str, timeout: int) -> dict[str, Any] | None:
        return pages.pop(0)

    monkeypatch.setattr(openalex, "safe_fetch", fake_safe_fetch)
    works, ok = paper_watch.fetch_recent("2026-07-15", None, 5, max_results=1000)
    # 部分取得成功: 1ページ目は保持され、1回でも成功したため ok=True
    assert len(works) == openalex.PER_PAGE
    assert ok is True


def test_fetch_recent_stops_on_empty_results_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # results が空のページで打ち切り、次のページを要求しない
    """空のページが返ったら取得を終える。"""
    calls: list[str] = []

    def fake_safe_fetch(url: str, timeout: int) -> dict[str, Any] | None:
        calls.append(url)
        return {"results": []}

    monkeypatch.setattr(openalex, "safe_fetch", fake_safe_fetch)
    works, ok = paper_watch.fetch_recent("2026-07-15", None, 5, max_results=100)
    # 取得自体は成功（=セクションはスキップせず0件扱い）だが、無限ループせず1回で止まる
    assert works == []
    assert ok is True
    assert len(calls) == 1


def test_fetch_recent_reports_failure_when_first_page_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """最初のページの取得に失敗したら空の結果と失敗を返す。"""
    monkeypatch.setattr(openalex, "safe_fetch", lambda url, timeout: None)
    works, ok = paper_watch.fetch_recent("2026-07-15", None, 5, max_results=100)
    assert works == []
    assert ok is False


# ---------------------------------------------------------------------------
# 候補集約（突合・重複排除・スコア降順）
# ---------------------------------------------------------------------------
def test_collect_candidates_excludes_registered_and_dedupes() -> None:
    """登録済みの文献（DOI・タイトル一致）を除き、同じ DOI の重複をまとめる。"""
    works = [
        _work("W1", doi="https://doi.org/10.1000/known", title="Known LST Paper"),
        _work("W2", doi="https://doi.org/10.1000/new1", title="Urban Heat Island in Hanoi"),
        _work("W3", doi="https://doi.org/10.1000/new1", title="Duplicate DOI Paper"),
        _work("W4", doi=None, title="Registered By Title"),
    ]
    candidates = paper_watch.collect_candidates(
        works,
        registered_dois={"10.1000/known"},
        registered_titles={"registered by title"},
    )
    # 既登録(DOI・タイトル)は除外、重複 DOI は1件に統合 → W2 のみ残る
    assert len(candidates) == 1
    assert candidates[0].doi == "10.1000/new1"
    assert candidates[0].score > 0  # "urban heat island" + "hanoi" にマッチ


def test_collect_candidates_sorts_by_score_desc() -> None:
    """候補を得点の高い順に並べる。"""
    works = [
        _work("W1", doi="https://doi.org/10.1000/aaa", title="Thermal note"),  # 低スコア
        _work(
            "W2",
            doi="https://doi.org/10.1000/bbb",
            title="Land Surface Temperature and Urban Structure in Vietnam",
        ),  # 高スコア
    ]
    candidates = paper_watch.collect_candidates(works, set(), set())
    assert [c.doi for c in candidates] == ["10.1000/bbb", "10.1000/aaa"]
    assert candidates[0].score > candidates[1].score


# ---------------------------------------------------------------------------
# watch 統合
# ---------------------------------------------------------------------------
_CSV_CONTENT = (
    "ID,著者,年,タイトル,掲載誌,主目的,データ種別,主要手法,対象地域,DOI_URL,"
    "PDF有無,重要度,RQ1関連,RQ2関連,RQ3関連,キーワード,メモ\n"
    "S1,A,2020,Known LST Paper,J1,,,,,https://doi.org/10.1000/known,,,,,,,\n"
)


@pytest.fixture()
def csv_path(tmp_path: Path) -> Path:
    """テスト用の文献 DB（CSV）を一時ディレクトリに書き出し、そのパスを返す。"""
    path = tmp_path / "papers_database.csv"
    path.write_text(_CSV_CONTENT, encoding="utf-8")
    return path


def test_watch_end_to_end(monkeypatch: pytest.MonkeyPatch, csv_path: Path) -> None:
    """開始日で検索し、登録済みを除いた新しい文献だけを候補として返す。"""
    known = _work("W1", doi="https://doi.org/10.1000/known", title="Known LST Paper")
    fresh = _work("W2", doi="https://doi.org/10.1000/fresh", title="New Urban Heat Island Study")

    def fake_safe_fetch(url: str, timeout: int) -> dict[str, Any] | None:
        assert "from_publication_date:2026-07-15" in url
        return {"results": [known, fresh]}

    monkeypatch.setattr(openalex, "safe_fetch", fake_safe_fetch)
    candidates, from_date, ok = paper_watch.watch(
        csv_path=csv_path,
        days=7,
        mailto=None,
        timeout=5,
        max_results=100,
        today=dt.date(2026, 7, 22),
    )
    assert ok is True
    assert from_date == "2026-07-15"
    # 既登録の known は除外、fresh のみ残る
    assert [c.doi for c in candidates] == ["10.1000/fresh"]


def test_watch_returns_not_ok_on_fetch_failure(
    monkeypatch: pytest.MonkeyPatch, csv_path: Path
) -> None:
    """取得に失敗したら、候補なしで失敗を返す。"""
    monkeypatch.setattr(openalex, "safe_fetch", lambda url, timeout: None)
    candidates, from_date, ok = paper_watch.watch(
        csv_path=csv_path,
        days=7,
        mailto=None,
        timeout=5,
        max_results=100,
        today=dt.date(2026, 7, 22),
    )
    assert candidates == []
    assert ok is False
    assert from_date == "2026-07-15"


# ---------------------------------------------------------------------------
# テーブル整形
# ---------------------------------------------------------------------------
def test_format_watch_table_escapes_pipes_and_limits_rows() -> None:
    """Markdown の表で | をエスケープし、上位の件数だけを一致キーワードを並べて出す。"""
    cands = [
        openalex.Candidate(
            openalex_id="W1",
            title="A | B study",
            year=2026,
            venue="Jour|nal",
            doi="10.1/x",
            score=6.0,
            matched_keywords={"urban heat island", "lst"},
        ),
        openalex.Candidate(
            openalex_id="W2", title="Second", year=2026, venue=None, doi=None, score=1.0
        ),
    ]
    table = paper_watch.format_watch_table(cands, top=1)
    # ヘッダ2行 + データ1行（top=1 で2件目は出さない）
    assert len(table.splitlines()) == 3
    assert "A \\| B study" in table
    assert "Jour\\|nal" in table
    assert "Second" not in table
    # マッチキーワードがソートされて出力される
    assert "lst;urban heat island" in table


def test_write_watch_candidates_csv_omits_scout_only_columns(tmp_path: Path) -> None:
    """新着監視の候補 CSV には、引用探索でしか使わない列を出さない。"""
    cand = openalex.Candidate(
        openalex_id="W1",
        title="LST Study",
        year=2026,
        venue="Remote Sensing",
        doi="10.1000/x",
        score=6.0,
        matched_keywords={"lst", "urban heat island"},
    )
    output = tmp_path / "watch.csv"
    paper_watch.write_watch_candidates_csv([cand], output)
    text = output.read_text(encoding="utf-8-sig")
    header = text.splitlines()[0]
    # 表示テーブルと同じ列構成。scout 専用の「経由」「方向」列は持たない
    assert header == "スコア,タイトル,年,掲載誌,DOI,マッチKW"
    assert "経由" not in header
    assert "方向" not in header
    assert "10.1000/x" in text
    assert "lst;urban heat island" in text


def test_write_watch_candidates_csv_sanitizes_formula_cells(tmp_path: Path) -> None:
    """候補 CSV の数式になりうる値を無害化する。"""
    cand = openalex.Candidate(
        openalex_id="W1",
        title="=1+2 injection",
        year=2026,
        venue="@evil",
        doi="10.1000/x",
        score=6.0,
        matched_keywords={"lst"},
    )
    output = tmp_path / "watch.csv"
    paper_watch.write_watch_candidates_csv([cand], output)
    text = output.read_text(encoding="utf-8-sig")
    # 数式起点の外部文字列は先頭に ' が付与されて無害化される
    assert "'=1+2 injection" in text
    assert "'@evil" in text


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def test_main_prints_skip_message_on_failure(
    monkeypatch: pytest.MonkeyPatch, csv_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """取得に失敗しても main は終了コード 0 で、スキップした旨を標準エラーに出す。"""
    monkeypatch.setattr(openalex, "safe_fetch", lambda url, timeout: None)
    exit_code = paper_watch.main(["--csv", str(csv_path)])
    assert exit_code == 0
    assert "スキップ" in log_messages(caplog, logging.WARNING)


def test_main_writes_csv_and_table(
    monkeypatch: pytest.MonkeyPatch,
    csv_path: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """main が候補 CSV と Markdown の表を書き出す。"""
    fresh = _work(
        "W2", doi="https://doi.org/10.1000/fresh", title="New Land Surface Temperature Study"
    )
    monkeypatch.setattr(
        openalex,
        "safe_fetch",
        lambda url, timeout: {"results": [fresh]},
    )
    output = tmp_path / "out.csv"
    exit_code = paper_watch.main(["--csv", str(csv_path), "--output", str(output), "--top", "5"])
    assert exit_code == 0
    captured = capsys.readouterr()
    assert "新着の未登録候補" in captured.out
    assert output.exists()
    csv_text = output.read_text(encoding="utf-8-sig")
    assert "10.1000/fresh" in csv_text
    # CLI 経由でも watch 用の列構成（経由/方向なし）で書き出される
    assert csv_text.splitlines()[0] == "スコア,タイトル,年,掲載誌,DOI,マッチKW"
