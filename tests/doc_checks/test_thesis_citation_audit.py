"""thesis_citation_audit.py（引用の原典確認表と本文の突き合わせ）のテスト。"""

from __future__ import annotations

from pathlib import Path

from src.doc_checks.thesis_citation_audit import (
    audit_chapter,
    collect_chapter_occurrences,
    extract_citation_keys,
    format_authors,
    main,
    normalize_sentence,
    parse_audit_table,
    parse_extra_bib,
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
        ("S1", "1.1 第1段落"),
        ("S9", "1.1.1 第1段落"),
        ("S9", "1.1.1 表「対象地域」の行"),
        ("S2", "1.1.1 表「対象地域」の行"),
        ("S10", "1.1.1 表「対象地域」の行"),
    ]


def test_sentence_is_the_sentence_or_table_clause(tmp_path: Path) -> None:
    """本文では引用を含む文を，表では行の見出しと引用を含む句を使い，その引用を太字にする。"""
    _make_chapter(tmp_path)

    sentences = [o.sentence for o in collect_chapter_occurrences("01_intro", tmp_path)]

    assert sentences[0] == "都市の高温化は深刻である**[@S7]**．"
    assert sentences[1] == "要因は複数ある**[@S1; @jma_faq]**，影響も大きい[@S1]．"
    assert sentences[3] == "要因は複数ある[@S1; @jma_faq]，影響も大きい**[@S1]**．"
    assert sentences[6] == "対象地域: ダナン**[@S2; @S10]**"


def test_normalize_sentence_ignores_co_citations_and_spaces_but_not_position() -> None:
    """共引用の追加と空白の違いは無視し，太字の引用の位置の違いは区別する。"""
    assert normalize_sentence("LST は 高い**[@S1]**．") == normalize_sentence(
        "LST は高い**[@S1; @S2]**．"
    )
    assert normalize_sentence("A は生じ**[@S1]**，B に効く[@S1]．") != normalize_sentence(
        "A は生じ[@S1]，B に効く**[@S1]**．"
    )


def test_sentence_is_not_split_inside_brackets_and_trailing_citation_joins(
    tmp_path: Path,
) -> None:
    """括弧の中の「．」では文を区切らず，句点の後の引用は直前の文に含める。"""
    _make_chapter(
        tmp_path,
        "## 1.1　背景\n\nLST は高い（平均は 2.9 °C．2.2 項）[@S2]．次の文である．[@S3]\n",
    )

    sentences = [o.sentence for o in collect_chapter_occurrences("01_intro", tmp_path)]

    assert sentences == [
        "LST は高い（平均は 2.9 °C．2.2 項）**[@S2]**．",
        "次の文である．**[@S3]**",
    ]


def test_list_items_count_as_paragraphs(tmp_path: Path) -> None:
    """箇条書きの 1 項目を 1 段落と数え，見出しより前の引用は「見出しの前」と表す。"""
    _make_chapter(
        tmp_path,
        "前置きである[@S1]．\n\n## 2.3.2　データ\n\n"
        "導入である．\n\n- **土地被覆**: 30 m である[@S4]．\n",
    )

    assert _summary(tmp_path) == [("S1", "（見出しの前） 第1段落"), ("S4", "2.3.2 第2段落")]


def test_bare_citation_key_is_warned(tmp_path: Path, caplog) -> None:
    """角括弧の無い引用キーは拾わずに警告し，相互参照は警告しない。"""
    _make_chapter(tmp_path, "## 1.1　背景\n\n@S7 によれば暑い．@fig:map を見よ．\n")

    assert collect_chapter_occurrences("01_intro", tmp_path) == []
    assert "@S7" in caplog.text
    assert "fig:map" not in caplog.text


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
    assert result.moved == []
    assert len(result.unconfirmed) == len(occurrences) == 8


def test_removing_one_of_two_same_citations_drops_its_confirmation(tmp_path: Path) -> None:
    """同じ文の中の同じ引用の片方を消すと，消えた側の確認済みの行が削除になる。"""
    _make_chapter(tmp_path, "## 1.1　背景\n\nA は生じ，B に効く[@S1]．\n")
    table = (
        "| No | 引用キー | 本文の場所 | 本文で引用した文 | 確認済み |\n"
        "|---|---|---|---|---|\n"
        "| 1 | `S1` | 1.1 第1段落 | A は生じ**[@S1]**，B に効く[@S1]． | 済 |\n"
        "| 2 | `S1` | 1.1 第1段落 | A は生じ[@S1]，B に効く**[@S1]**． |  |\n"
    )
    _write(tmp_path / "thesis" / "citation_checks" / "01_intro.md", table)

    result = audit_chapter("01_intro", tmp_path)

    assert [row.number for row in result.deleted] == ["1"]
    assert [row.number for row in result.unconfirmed] == ["2"]
    assert result.new == []


def test_location_change_is_reported(tmp_path: Path) -> None:
    """文が同じで本文の場所だけが変わった行は「場所の変更」になる。"""
    _make_chapter(tmp_path, "## 1.1　背景\n\n前に足した段落である．\n\n都市は暑い[@S7]．\n")
    table = (
        "| No | 引用キー | 本文の場所 | 本文で引用した文 | 確認済み |\n"
        "|---|---|---|---|---|\n"
        "| 1 | `S7` | 1.1 第1段落 | 都市は暑い**[@S7]**． | 済 |\n"
    )
    _write(tmp_path / "thesis" / "citation_checks" / "01_intro.md", table)

    result = audit_chapter("01_intro", tmp_path)

    assert [(row.number, occ.location) for row, occ in result.moved] == [("1", "1.1 第2段落")]
    assert result.new == []
    assert result.deleted == []


def test_audit_reports_confirmed_new_and_deleted_rows(tmp_path: Path) -> None:
    """確認済みの行は未確認から外れ，本文に無い行は削除，表に無い引用は新規になる。"""
    _make_chapter(tmp_path, "## 1.1　背景\n\n都市は暑い[@S7]．緑は涼しい[@S3]．\n")
    table = (
        "# 表\n\n"
        "| No | 引用キー | 本文の場所 | 本文で引用した文 | 確認済み |\n"
        "|---|---|---|---|---|\n"
        "| 1 | `S7` | 1.1 第1段落 | 都市は暑い**[@S7]**． | 済み |\n"
        "| 2 | `S5` | 1.1 第1段落 | 消えた文である**[@S5]**． |  |\n"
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
    assert (
        "01_intro: 本文の引用 8 件・表 8 行（確認済み 0・未確認 8・新規 0・削除 0・場所の変更 0）"
        in output
    )


def test_main_reports_chapter_without_table(tmp_path: Path, capsys) -> None:
    """確認表の無い章は件数だけを表示する。"""
    _make_chapter(tmp_path)

    assert main(["01_intro"], project_root=tmp_path) == 0
    assert "01_intro: 確認表なし（本文の引用 8 件）" in capsys.readouterr().out


def test_main_returns_2_for_table_without_header_or_missing_chapter(tmp_path: Path) -> None:
    """確認表の見出し行が無いとき・章が無いときは終了コード 2 を返す。"""
    _make_chapter(tmp_path)
    _write(
        tmp_path / "thesis" / "citation_checks" / "01_intro.md", "# 表\n\n| a | b |\n|---|---|\n"
    )

    assert main(["01_intro"], project_root=tmp_path) == 2
    assert main(["99_none"], project_root=tmp_path) == 2
    assert main(["--draft", "99_none"], project_root=tmp_path) == 2


def test_format_authors_shortens_bibtex_authors() -> None:
    """1 名は姓，2 名は「姓 & 姓」，3 名以上は「姓 et al.」，機関名はそのまま。"""
    assert format_authors("Ermida, Sofia L.") == "Ermida"
    assert format_authors("Le, Ngoc Hanh and Tran, Thi An") == "Le & Tran"
    assert format_authors("Sun, A and Gao, B and Li, C") == "Sun et al."
    assert format_authors("気象庁") == "気象庁"


def test_parse_extra_bib_reads_entries_and_skips_comments() -> None:
    """コメント行の例は読まず，発行年の無い Web ページは参照日を示す。"""
    text = (
        "% @book{example, title = {例}}\n"
        "@online{jma_faq,\n  author = {{気象庁}},\n  title = {よくある質問},\n"
        "  urldate = {2026-12-03},\n}\n"
        "@article{gee,\n  author = {Gorelick, Noel and Hancher, Matt and Dixon, Mike},\n"
        "  title = {Google Earth Engine},\n  year = {2017},\n}\n"
    )

    assert parse_extra_bib(text) == {
        "jma_faq": ("気象庁 (参照 2026-12-03)", "よくある質問", "extra.bib"),
        "gee": ("Gorelick et al. (2017)", "Google Earth Engine", "extra.bib"),
    }


def test_figure_equation_and_caption_lines_are_not_paragraphs(tmp_path: Path) -> None:
    """図・数式の行と表のキャプションは段落として数えない。"""
    _make_chapter(
        tmp_path,
        "## 3.1　方法\n\n$$ a = b $$ {#eq:a}\n\n![図](f.png){#fig:f}\n\n"
        ": 表の題 {#tbl:t}\n\n係数は既往研究に従う[@S1]．\n",
    )

    assert _summary(tmp_path) == [("S1", "3.1 第1段落")]


def test_row_with_wrong_column_count_is_warned(tmp_path: Path, caplog) -> None:
    """列の数が見出しと違う行（セルの中の | の書き忘れ）は警告する。"""
    table_path = tmp_path / "table.md"
    _write(
        table_path,
        "| 引用キー | 本文で引用した文 | 確認済み |\n|---|---|---|\n| `S1` | A | B[@S1]． | 済 |\n",
    )

    rows = parse_audit_table(table_path)

    assert rows[0].confirmed is False
    assert "列の数" in caplog.text


def test_confirmed_count_excludes_deleted_rows(tmp_path: Path) -> None:
    """本文から消えた確認済みの行は確認済みの数に入れない。"""
    _make_chapter(tmp_path, "## 1.1　背景\n\n言い直した文である[@S7]．\n")
    table = (
        "| No | 引用キー | 本文の場所 | 本文で引用した文 | 確認済み |\n"
        "|---|---|---|---|---|\n"
        "| 1 | `S7` | 1.1 第1段落 | 元の文である**[@S7]**． | 済 |\n"
    )
    _write(tmp_path / "thesis" / "citation_checks" / "01_intro.md", table)

    result = audit_chapter("01_intro", tmp_path)

    assert result.confirmed_count == 0
    assert len(result.deleted) == 1
