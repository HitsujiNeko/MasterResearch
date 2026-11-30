"""paper_scout.py（引用スノーボーリングによる文献候補探索）のテスト。

OpenAlex アクセス・正規化・スコアリング等の共有処理のテストは test_openalex.py にあり、
本ファイルはスノーボーリング固有部（起点解決・引用取得・候補集約・scout 統合）を検証する。
ネットワークアクセスは monkeypatch で共有ツールキット ``openalex.safe_fetch`` をモックする。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.literature import openalex, paper_scout


def test_short_openalex_id() -> None:
    """OpenAlex の URL 形式の ID から末尾の W 番号を取り出し、None は None のまま返す。"""
    assert paper_scout.short_openalex_id("https://openalex.org/W123") == "W123"
    assert paper_scout.short_openalex_id("https://openalex.org/W456/") == "W456"
    assert paper_scout.short_openalex_id(None) is None


# ---------------------------------------------------------------------------
# papers_database.csv の読み込み（起点）
# ---------------------------------------------------------------------------
_CSV_CONTENT = (
    "ID,著者,年,タイトル,掲載誌,主目的,データ種別,主要手法,対象地域,DOI_URL,"
    "PDF有無,重要度,RQ1関連,RQ2関連,RQ3関連,キーワード,メモ\n"
    "S1,A,2020,First Paper,J1,,,,,https://doi.org/10.3390/rs13214256,,,,,,,\n"
    "S2,B,2021,Second Paper,J2,,,,,掲載なし,,,,,,,\n"
    "S3,C,2022,Third Paper,J3,,,,,https://www.mdpi.com/2072-4292/12/9/1471,,,,,,,\n"
)


@pytest.fixture()
def csv_path(tmp_path: Path) -> Path:
    """テスト用の文献 DB（CSV）を一時ディレクトリに書き出し、そのパスを返す。"""
    path = tmp_path / "papers_database.csv"
    path.write_text(_CSV_CONTENT, encoding="utf-8")
    return path


def test_read_starting_papers_all(csv_path: Path) -> None:
    """S 番号を指定しなければ、登録済みの全文献を起点として DOI とともに読む。"""
    papers = paper_scout.read_starting_papers(csv_path, None)
    assert [p[0] for p in papers] == ["S1", "S2", "S3"]
    assert papers[0][2] == "10.3390/rs13214256"
    assert papers[1][2] is None  # S2 は DOI なし


def test_read_starting_papers_filtered(csv_path: Path) -> None:
    """指定した S 番号（大文字小文字を問わない）の文献だけを起点として読む。"""
    papers = paper_scout.read_starting_papers(csv_path, ["S1", "s3"])
    assert [p[0] for p in papers] == ["S1", "S3"]


# ---------------------------------------------------------------------------
# 候補集約（突合・重複統合）
# ---------------------------------------------------------------------------
def _work(
    work_id: str,
    doi: str | None = None,
    title: str = "",
    year: int | None = 2021,
) -> dict[str, Any]:
    return {
        "id": f"https://openalex.org/{work_id}",
        "doi": doi,
        "title": title,
        "publication_year": year,
        "primary_location": {"source": {"display_name": "Some Journal"}},
        "abstract_inverted_index": None,
    }


def test_add_candidate_excludes_registered_doi() -> None:
    """DOI が登録済みの文献は候補に加えない。"""
    candidates: dict[str, paper_scout.Candidate] = {}
    work = _work("W1", doi="https://doi.org/10.3390/rs13214256", title="Registered")
    paper_scout.add_candidate(candidates, work, "S1", "前方", {"10.3390/rs13214256"}, set())
    assert candidates == {}


def test_add_candidate_excludes_registered_title() -> None:
    """タイトルが登録済みの文献は候補に加えない。"""
    candidates: dict[str, paper_scout.Candidate] = {}
    work = _work("W2", doi=None, title="Already Registered Paper")
    paper_scout.add_candidate(candidates, work, "S1", "前方", set(), {"already registered paper"})
    assert candidates == {}


def test_add_candidate_merges_via_and_directions() -> None:
    """同じ文献が複数の起点・方向から見つかったら、1 件にまとめて経由と方向を併記する。"""
    candidates: dict[str, paper_scout.Candidate] = {}
    work = _work("W3", doi="https://doi.org/10.1000/new", title="New Urban Heat Island Study")
    paper_scout.add_candidate(candidates, work, "S1", "前方", set(), set())
    paper_scout.add_candidate(candidates, work, "S2", "後方", set(), set())
    assert len(candidates) == 1
    cand = next(iter(candidates.values()))
    assert cand.via_papers == {"S1", "S2"}
    assert cand.directions == {"前方", "後方"}
    assert cand.score > 0  # "urban heat island" にマッチ


# ---------------------------------------------------------------------------
# scout 統合（ネットワークをモック）
# ---------------------------------------------------------------------------
def test_scout_end_to_end(monkeypatch: pytest.MonkeyPatch, csv_path: Path) -> None:
    # 起点 S1(DOI) を解決 → 前方1件・後方1件、うち後方は既登録(S3タイトル)で除外
    """起点を解決して前方・後方引用を集め、登録済みを除いた候補を返す。"""
    start_work = {
        "id": "https://openalex.org/W100",
        "doi": "https://doi.org/10.3390/rs13214256",
        "title": "First Paper",
        "publication_year": 2020,
        "primary_location": {"source": {"display_name": "J1"}},
        "referenced_works": ["https://openalex.org/W200"],
    }
    forward_work = _work(
        "W300", doi="https://doi.org/10.1000/forward", title="Forward Citing LST Study"
    )
    backward_work = _work("W200", doi=None, title="Third Paper")  # 既登録タイトル

    def fake_safe_fetch(url: str, timeout: int) -> dict[str, Any] | None:
        if "filter=doi:" in url:
            return {"results": [start_work]}
        if "filter=ids.openalex:" in url:
            return {"results": [backward_work]}
        if "filter=cites:" in url:
            return {"results": [forward_work]}
        return {"results": []}

    monkeypatch.setattr(openalex, "safe_fetch", fake_safe_fetch)

    candidates, skipped = paper_scout.scout(
        csv_path=csv_path,
        s_numbers=["S1"],
        mailto=None,
        timeout=5,
        max_forward=400,
    )
    assert skipped == []
    # 後方(既登録)は除外され、前方1件のみ残る
    assert len(candidates) == 1
    assert candidates[0].title == "Forward Citing LST Study"
    assert candidates[0].via_papers == {"S1"}
    assert candidates[0].directions == {"前方"}


def test_scout_records_unresolved_start(monkeypatch: pytest.MonkeyPatch, csv_path: Path) -> None:
    # 常に空 → 起点解決失敗を skipped に記録する
    """起点を解決できなかった S 番号を、候補なしとともに記録する。"""
    monkeypatch.setattr(openalex, "safe_fetch", lambda url, timeout: {"results": []})
    candidates, skipped = paper_scout.scout(
        csv_path=csv_path,
        s_numbers=["S2"],  # DOI なし → タイトル検索も空
        mailto=None,
        timeout=5,
        max_forward=400,
    )
    assert candidates == []
    assert len(skipped) == 1
    assert "S2" in skipped[0]


# ---------------------------------------------------------------------------
# 起点解決
# ---------------------------------------------------------------------------
def test_title_similarity() -> None:
    """タイトルの類似度は同一なら 1.0、空なら 0.0、別の論文なら低い値になる。"""
    assert paper_scout.title_similarity("Urban Heat Island Study", "Urban Heat Island Study") == 1.0
    assert paper_scout.title_similarity("Urban Heat Island", "") == 0.0
    # 無関係なタイトルは低い類似度
    assert (
        paper_scout.title_similarity(
            "Assessment of Temperature Change in Da Nang City",
            "Internet of Things is a revolutionary approach",
        )
        < 0.5
    )


def test_resolve_start_work_adopts_similar_title(monkeypatch: pytest.MonkeyPatch) -> None:
    # DOI なし・完全一致なしでも、類似度が閾値以上なら採用する
    """タイトル検索の結果が起点のタイトルと十分に似ていれば起点として採る。"""
    similar = _work("W9", doi=None, title="Urban Heat Island in Hanoi Vietnam 2021")
    monkeypatch.setattr(openalex, "safe_fetch", lambda url, timeout: {"results": [similar]})
    work = paper_scout.resolve_start_work(
        "Urban Heat Island in Hanoi, Vietnam (2021)", None, None, timeout=5
    )
    assert work is similar


def test_resolve_start_work_rejects_dissimilar_title(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 最上位候補が無関係なら採用せず None（起点スキップ）
    """タイトル検索の結果が起点のタイトルと似ていなければ採らない。"""
    unrelated = _work("W8", doi=None, title="Internet of Things revolutionary review")
    monkeypatch.setattr(openalex, "safe_fetch", lambda url, timeout: {"results": [unrelated]})
    work = paper_scout.resolve_start_work(
        "Assessment of Temperature Change in Da Nang City Vietnam", None, None, timeout=5
    )
    assert work is None


def test_resolve_start_work_requests_referenced_works(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 起点 work の取得 URL には後方引用用の referenced_works が含まれること
    """起点を取得する URL に、後方引用に使う referenced_works を含める。"""
    captured: list[str] = []

    def fake_safe_fetch(url: str, timeout: int) -> dict[str, Any]:
        captured.append(url)
        return {"results": [_work("W1", doi="https://doi.org/10.1000/x", title="T")]}

    monkeypatch.setattr(openalex, "safe_fetch", fake_safe_fetch)
    paper_scout.resolve_start_work("Title", "10.1000/x", None, timeout=5)
    assert captured
    assert "referenced_works" in captured[0]


def test_resolve_start_work_encodes_special_chars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # タイトルの & や # がクエリを壊さないよう URL エンコードされる
    """タイトル検索の & や # を URL エンコードしてクエリを壊さない。"""
    captured: list[str] = []

    def fake_safe_fetch(url: str, timeout: int) -> dict[str, Any]:
        captured.append(url)
        return {"results": []}

    monkeypatch.setattr(openalex, "safe_fetch", fake_safe_fetch)
    paper_scout.resolve_start_work("Heat & Cities #1", None, None, timeout=5)
    assert captured
    # 生の & / # がタイトル由来でクエリに現れない（%26 / %23 にエンコード）
    assert "search=Heat%20%26%20Cities%20%231" in captured[0]


def test_fetch_backward_uses_documented_filter_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 後方引用取得の URL は文書化された filter=ids.openalex を使う
    """後方引用の取得に、文書化された filter=ids.openalex を使う。"""
    captured: list[str] = []

    def fake_safe_fetch(url: str, timeout: int) -> dict[str, Any]:
        captured.append(url)
        return {"results": []}

    monkeypatch.setattr(openalex, "safe_fetch", fake_safe_fetch)
    work = {"referenced_works": ["https://openalex.org/W1", "https://openalex.org/W2"]}
    paper_scout.fetch_backward(work, None, timeout=5)
    assert captured
    assert "filter=ids.openalex:W1|W2" in captured[0]


def test_fetch_forward_pages_with_page_number_up_to_max_forward(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # cursor ではなく page=1,2,... で送り、max_forward 件まで取得する（満杯のページが続く場合）
    """前方引用をページ番号で送りながら、上限件数まで取得する。"""
    captured: list[str] = []

    def fake_safe_fetch(url: str, timeout: int) -> dict[str, Any]:
        captured.append(url)
        page = len(captured)
        start = (page - 1) * openalex.PER_PAGE
        return {"results": [_work(f"W{start + i}") for i in range(openalex.PER_PAGE)]}

    monkeypatch.setattr(openalex, "safe_fetch", fake_safe_fetch)
    works = paper_scout.fetch_forward("W9", None, timeout=5, max_forward=450)
    assert len(works) == 450
    assert len(captured) == 3
    for page, url in enumerate(captured, start=1):
        assert "filter=cites:W9" in url
        assert f"&page={page}&" in url
        assert "cursor" not in url
        assert "&sort=cited_by_count:desc,ids.openalex&" in url
