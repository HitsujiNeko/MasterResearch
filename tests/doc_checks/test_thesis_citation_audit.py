"""thesis_citation_audit.py（引用の原典確認表と本文の突き合わせ）のテスト。"""

from __future__ import annotations

from pathlib import Path

from src.doc_checks.thesis_citation_audit import (
    audit_chapter,
    collect_chapter_occurrences,
    extract_citation_keys,
    main,
    normalize_sentence,
    parse_audit_table,
    render_draft_table,
)

_SECTION = """<!--
見出し: 1.1　研究背景
状態: 初稿
依拠する正本:
  - docs/01_planning/research_guide.md @ 4f7f98d222
-->

## 1.1　研究背景

都市の高温化は深刻である[@S7]．要因は複数ある[@S1; @jma_faq]，影響も大きい[@S1]．

`[@S99]` はコードなので拾わない．図は @fig:lst_map のとおりである．

### 1.1.1　対象

ハノイ市を扱う[@S9; @fig:map]．

| 比較項目 | 主な既往研究 |
|---|---|
| 対象地域 | ハノイ市[@S9]，ダナン[@S2; @S10] など |
"""


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _make_chapter(tmp_path: Path, body: str = _SECTION) -> None:
    _write(tmp_path / "thesis" / "chapters" / "01_intro" / "00_chapter.md", "# 第1章　はじめに\n")
    _write(tmp_path / "thesis" / "chapters" / "01_intro" / "01_background.md", body)


def _summary(tmp_path: Path) -> list[tuple[str, str]]:
    return [(o.key, o.location) for o in collect_chapter_occurrences("01_intro", tmp_path)]


def test_extract_citation_keys_skips_crossrefs_and_duplicates() -> None:
    """引用記法から引用キーを出現順に取り出し，相互参照と重複は除く。"""
    assert extract_citation_keys("[@S12; @S13; @fig:map; @S12]") == ["S12", "S13"]
    assert extract_citation_keys("[@usgs_landsat89_c2_l2]") == ["usgs_landsat89_c2_l2"]


def test_occurrences_have_key_location_and_sentence(tmp_path: Path) -> None:
    """引用キーごとに見出しの番号・段落・表の行で場所を表し，コード・相互参照は拾わない。"""
    _make_chapter(tmp_path)

    assert _summary(tmp_path) == [
        ("S7", "1.1 第1段落"),
        ("S1", "1.1 第1段落"),
        ("jma_faq", "1.1 第1段落"),
        ("S1", "1.1 第1段落・文中の2か所目"),
        ("S9", "1.1.1 第1段落"),
        ("S9", "1.1.1 表「対象地域」の行"),
        ("S2", "1.1.1 表「対象地域」の行"),
        ("S10", "1.1.1 表「対象地域」の行"),
    ]


def test_sentence_is_the_sentence_or_table_clause(tmp_path: Path) -> None:
    """本文では引用を含む文を，表では行の見出しと引用を含む句を「本文で引用した文」とする。"""
    _make_chapter(tmp_path)

    sentences = {
        (o.key, o.location): o.sentence for o in collect_chapter_occurrences("01_intro", tmp_path)
    }

    assert sentences[("S7", "1.1 第1段落")] == "都市の高温化は深刻である[@S7]．"
    assert sentences[("S1", "1.1 第1段落")] == "要因は複数ある[@S1; @jma_faq]，影響も大きい[@S1]．"
    assert sentences[("S2", "1.1.1 表「対象地域」の行")] == "対象地域: ダナン[@S2; @S10]"


def test_normalize_sentence_ignores_citations_and_spaces() -> None:
    """文の比較では引用記法と空白の違いを無視する。"""
    assert normalize_sentence("LST は 高い[@S1]．") == normalize_sentence("LST は高い[@S1; @S2]．")


def test_draft_table_round_trips_without_differences(tmp_path: Path) -> None:
    """下書きの表を読み戻すと，本文と過不足なく対応し，全行が未確認になる。"""
    _make_chapter(tmp_path)
    occurrences = collect_chapter_occurrences("01_intro", tmp_path)
    labels = {"S7": ("Derdouri et al. (2021)", "Understanding | the Links", "文献 DB")}
    _write(
        tmp_path / "thesis" / "citation_checks" / "01_intro.md",
        render_draft_table("01_intro", occurrences, labels),
    )

    result = audit_chapter("01_intro", tmp_path)

    assert result.new == []
    assert result.deleted == []
    assert len(result.unconfirmed) == len(occurrences) == 8


def test_audit_reports_confirmed_new_and_deleted_rows(tmp_path: Path) -> None:
    """確認済みの行は未確認から外れ，本文に無い行は削除，表に無い引用は新規になる。"""
    _make_chapter(tmp_path, "## 1.1　背景\n\n都市は暑い[@S7]．緑は涼しい[@S3]．\n")
    table = (
        "# 表\n\n"
        "| No | 引用キー | 本文の場所 | 本文で引用した文 | 確認済み |\n"
        "|---|---|---|---|---|\n"
        "| 1 | `S7` | 1.1 第1段落 | 都市は暑い[@S7]． | 済 |\n"
        "| 2 | `S5` | 1.1 第1段落 | 消えた文である[@S5]． |  |\n"
    )
    _write(tmp_path / "thesis" / "citation_checks" / "01_intro.md", table)

    result = audit_chapter("01_intro", tmp_path)

    assert result.confirmed_count == 1
    assert result.unconfirmed == []
    assert [o.key for o in result.new] == ["S3"]
    assert [row.key for row in result.deleted] == ["S5"]


def test_parse_audit_table_unescapes_pipes_and_reads_columns_by_name(tmp_path: Path) -> None:
    """列の並びに依らず列名で読み，セル内の `\\|` を `|` に戻す。"""
    table_path = tmp_path / "table.md"
    _write(
        table_path,
        "| 確認済み | 本文で引用した文 | 引用キー |\n|---|---|---|\n"
        "| ✓ | A \\| B[@S1]． | `S1` |\n",
    )

    rows = parse_audit_table(table_path)

    assert [(row.key, row.sentence, row.confirmed) for row in rows] == [
        ("S1", "A | B[@S1]．", True)
    ]


def test_main_draft_refuses_to_overwrite(tmp_path: Path, capsys) -> None:
    """下書きを書き出し，既に確認表があるときは上書きせず終了コード 2 を返す。"""
    _make_chapter(tmp_path)

    assert main(["--draft", "01_intro"], project_root=tmp_path) == 0
    table_path = tmp_path / "thesis" / "citation_checks" / "01_intro.md"
    first = table_path.read_text(encoding="utf-8")
    assert main(["--draft", "01_intro"], project_root=tmp_path) == 2
    assert table_path.read_text(encoding="utf-8") == first

    assert main([], project_root=tmp_path) == 0
    output = capsys.readouterr().out
    assert "01_intro: 本文の引用 8 件・表 8 行（確認済み 0・未確認 8・新規 0・削除 0）" in output


def test_main_reports_chapter_without_table(tmp_path: Path, capsys) -> None:
    """確認表の無い章は件数だけを表示する。"""
    _make_chapter(tmp_path)

    assert main(["01_intro"], project_root=tmp_path) == 0
    assert "01_intro: 確認表なし（本文の引用 8 件）" in capsys.readouterr().out
