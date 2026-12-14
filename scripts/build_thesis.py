"""修士論文の md から docx を生成する（1 コマンドビルド）。

``thesis/chapters/`` 配下の md を相対パスの昇順で結合し、pandoc と pandoc-crossref で
``thesis/build/thesis.docx`` を生成する。書式は ``thesis/templates/reference.docx``、
題目・目次・図表番号の設定は ``thesis/metadata.yaml`` に従う。

本文中の引用（``[@S1]`` 等）は pandoc の citeproc で処理する。ビルドのたびに文献 DB から
``.bib`` を生成し（``scripts/make_thesis_bib.py``。出力 docx と同じディレクトリの
``references.bib``）、文献 DB 未登録の文献を手書きした ``thesis/references/extra.bib`` と
合わせて渡す。書式は ``thesis/templates/thesis-ja.csl``（卒業論文に準拠した番号順）に従う。

生成した docx は、表の直後の本文段落の前に空きを入れる後処理をする（表の後の空きは
Word の表スタイルでは付けられないため。図の前後・表題の前の空きは reference.docx の
スタイルで付けている）。あわせて、表が途中で改ページしないよう、表の各行に「行の途中で
改ページしない」、最後の行以外の段落に「次の段落と同じページに置く」を設定する（表題は
reference.docx のスタイルで次の段落と同じページに置かれる）。1 ページに収まらない表は、
この設定があっても途中で改ページされる。

原稿中の欧文の記号「°」「−」「±」「×」（本文・表・見出し・図表題・参考文献など）は、
Lua フィルタ ``thesis/filters/latin_symbols.lua`` で欧文フォントの文字スタイル
（reference.docx に定義）に分ける。和文フォントではこれらが全角幅になり、「°C」が空いて
見えたり記号の幅が揃わなかったりするため。

``--pdf`` を付けると、Word（COM）で docx を開いて目次と相互参照を更新し、docx を上書き
保存したうえで PDF も書き出す（目視確認用。Windows かつ Word がある環境のみ）。pandoc が
出力する目次は Word のフィールドであり、Word で更新するまでページ番号が入らないため。

使い方:
    python scripts/build_thesis.py
    python scripts/build_thesis.py --pdf
    python scripts/build_thesis.py --output path/to/out.docx

pandoc・pandoc-crossref は PATH 上か、実行中の Python と同じ conda 環境
（``Library/bin`` 等）から探す。
"""

from __future__ import annotations

import argparse
import importlib.util
import logging
import os
import re
import shutil
import subprocess
import sys
import zipfile
from collections.abc import Callable, Sequence
from pathlib import Path
from types import ModuleType

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[1]
THESIS_DIR = REPO_ROOT / "thesis"
CHAPTERS_DIR = THESIS_DIR / "chapters"
METADATA_FILE = THESIS_DIR / "metadata.yaml"
REFERENCE_DOCX = THESIS_DIR / "templates" / "reference.docx"
CSL_FILE = THESIS_DIR / "templates" / "thesis-ja.csl"
EXTRA_BIBLIOGRAPHY = THESIS_DIR / "references" / "extra.bib"
# 欧文の記号（「°」「−」「±」「×」）を欧文フォントの文字スタイルに分ける Lua フィルタ
LATIN_SYMBOLS_FILTER = THESIS_DIR / "filters" / "latin_symbols.lua"
# 文献 DB から生成する .bib のファイル名（出力 docx と同じディレクトリに置く）
GENERATED_BIBLIOGRAPHY_NAME = "references.bib"
DEFAULT_OUTPUT = THESIS_DIR / "build" / "thesis.docx"

# 目次に載せる見出しの深さ（章・節・項）
TOC_DEPTH = 3

# Word（COM）の操作の上限秒数。Word がダイアログで止まった場合にビルドを打ち切るため
WORD_TIMEOUT_SECONDS = 300

# pandoc（pandoc-crossref フィルタを含む）の実行の上限秒数。応答しない場合に打ち切るため
PANDOC_TIMEOUT_SECONDS = 300

# 表の後（本文との間）の空き（1/100 行単位。100 で 1 行）。reference.docx の図表の空き
# （scripts/make_thesis_reference_docx.py の FLOAT_SPACE_LINES）と同じ値にする
SPACE_AFTER_TABLE_LINES = 100
# 表の直後に来たときに空きを入れる本文の段落スタイル（pandoc の本文の段落）
BODY_PARAGRAPH_STYLES = ("BodyText", "FirstParagraph")
# 表の終わりと、直後の段落の書式の先頭（段落スタイルの指定まで）。表と段落の間には
# pandoc-crossref の表の番号の目印（w:bookmarkEnd 等）が入ることがあるため、読み飛ばす
_PARAGRAPH_AFTER_TABLE = re.compile(
    r"(</w:tbl>(?:\s*<w:bookmark(?:Start|End)\b[^>]*/>)*"
    r'\s*<w:p(?:\s[^>]*)?>\s*<w:pPr>\s*<w:pStyle w:val="([^"]+)"\s*/>)'
)
# 段落書式で w:spacing より前に置く要素（OOXML の CT_PPrBase の順序）。これらが段落スタイルの
# 直後にある段落には、要素の順序を崩さないよう空きを入れない（pandoc の本文の段落には現れない）
_PPR_BEFORE_SPACING = re.compile(
    r"\s*<w:(keepNext|keepLines|pageBreakBefore|framePr|widowControl|numPr|"
    r"suppressLineNumbers|pBdr|shd|tabs|suppressAutoHyphens|kinsoku|wordWrap|"
    r"overflowPunct|topLinePunct|autoSpaceDE|autoSpaceDN|bidi|adjustRightInd|"
    r"snapToGrid|spacing)\b"
)
# 表（入れ子の表は原稿で使わないため、最初の </w:tbl> までを 1 つの表とみなす）
_TABLE = re.compile(r"<w:tbl>.*?</w:tbl>", re.DOTALL)
# 表の行（空要素 <w:tr /> は対象外）
_TABLE_ROW = re.compile(r"<w:tr(?:\s[^>]*?)?(?<!/)>.*?</w:tr>", re.DOTALL)
# 行の開始タグと、行の書式（w:trPr）より前に置く表の書式の例外（w:tblPrEx）
_ROW_START = re.compile(r"<w:tr(?:\s[^>]*?)?>(?:\s*<w:tblPrEx>.*?</w:tblPrEx>)?", re.DOTALL)
# 段落の開始タグと、続く段落書式の先頭（段落スタイルの指定まで）または空の段落書式
# （<w:pPr />）。空要素 <w:p /> は対象外
_PARAGRAPH_START = re.compile(
    r"(<w:p(?:\s[^>]*?)?(?<!/)>)"
    r"(?:(\s*<w:pPr>(?:\s*<w:pStyle\b[^>]*/>)?)|(\s*<w:pPr\s*/>))?"
)

# 文献 DB の論文の引用キー（S 番号）の形。手書きの .bib では使わない
RESERVED_KEY_PATTERN = re.compile(r"^S\d+$")
# .bib のエントリの型と引用キー（@comment 等の非エントリは後で除く）。
# BibTeX は「@book{key,」と「@book(key,」の両方を受け付ける
BIB_ENTRY_PATTERN = re.compile(r"^[ \t]*@([A-Za-z]+)[ \t]*[{(][ \t]*([^,\s]+)[ \t]*,", re.MULTILINE)
BIB_NON_ENTRY_TYPES = {"comment", "string", "preamble"}

# 終了コード
EXIT_OK = 0
EXIT_ERROR = 2

# Word COM で目次・フィールドを更新し、docx を保存して PDF を書き出す PowerShell スクリプト。
# パスは引用符の扱いを避けるため環境変数で渡す。17 は wdExportFormatPDF
WORD_EXPORT_SCRIPT = r"""
# 出力の文字コードはコンソールの設定で変わる（日本語環境の既定は cp932）ため、UTF-8 に固定する
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'
$word = New-Object -ComObject Word.Application
$word.Visible = $false
$word.DisplayAlerts = 0
try {
    $doc = $word.Documents.Open($env:THESIS_DOCX, $false, $false)
    try {
        $doc.Fields.Update() | Out-Null
        foreach ($toc in $doc.TablesOfContents) { $toc.Update() }
        $doc.Save()
        $doc.ExportAsFixedFormat($env:THESIS_PDF, 17)
    } finally {
        $doc.Close($false)
    }
} finally {
    $word.Quit()
}
"""


def _load_bib_module() -> ModuleType:
    """同じディレクトリの make_thesis_bib.py を読み込む（scripts/ はパッケージでないため）。"""
    name = "make_thesis_bib"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


make_thesis_bib = _load_bib_module()


def collect_chapter_files(chapters_dir: Path) -> list[Path]:
    """章・節の md ファイルを結合順（相対パスの昇順）で返す。

    Args:
        chapters_dir: 章ディレクトリを並べた親ディレクトリ。

    Returns:
        md ファイルのパスの一覧。

    Raises:
        FileNotFoundError: ディレクトリが無い、または md が 1 つも無い場合。
    """
    if not chapters_dir.is_dir():
        raise FileNotFoundError(f"章のディレクトリがありません: {chapters_dir}")
    files = sorted(
        (path for path in chapters_dir.rglob("*.md") if path.is_file()),
        key=lambda path: path.relative_to(chapters_dir).parts,
    )
    if not files:
        raise FileNotFoundError(f"md ファイルがありません: {chapters_dir}")
    return files


def find_executable(name: str, explicit: str | None = None) -> str:
    """実行ファイルのパスを探す。

    明示指定があればそれを、無ければ PATH を、それでも無ければ実行中の Python と同じ
    conda 環境の ``Library/bin``（Windows）・``bin`` を探す。conda 環境の Python を
    フルパスで呼ぶと、PATH に環境の bin が入らないため。

    Args:
        name: 実行ファイル名（拡張子なし）。
        explicit: 利用者が指定したパス（指定時は存在確認のみ）。

    Returns:
        実行ファイルのパス。

    Raises:
        FileNotFoundError: 見つからない場合。
    """
    if explicit:
        found = shutil.which(explicit)
        if found is None:
            raise FileNotFoundError(f"{name} が見つかりません: {explicit}")
        return found
    found = shutil.which(name)
    if found:
        return found
    prefix = Path(sys.prefix)
    for directory in (prefix / "Library" / "bin", prefix / "bin", prefix / "Scripts"):
        found = shutil.which(name, path=str(directory))
        if found:
            return found
    raise FileNotFoundError(
        f"{name} が見つかりません。conda 環境 masterresearch の Python で実行するか、"
        "環境に依存を入れてください（conda env update -n masterresearch -f environment.yml）"
    )


def bibliography_keys(text: str) -> list[str]:
    """.bib の本文から引用キーを出現順に取り出す（@comment 等は除く）。

    Args:
        text: .bib の本文（先頭の BOM は無視する）。

    Returns:
        引用キーの一覧（重複を含む）。
    """
    return [
        key
        for entry_type, key in BIB_ENTRY_PATTERN.findall(text.removeprefix("\ufeff"))
        if entry_type.lower() not in BIB_NON_ENTRY_TYPES
    ]


def check_extra_bibliography(extra_text: str) -> None:
    """手書きの .bib の引用キーが、文献 DB の論文・手書き分の中で衝突しないことを確かめる。

    文献 DB から生成する .bib の引用キーはすべて S 番号の形のため、手書き分で S 番号の形を
    禁じれば生成分との衝突も防げる。

    Args:
        extra_text: 手書きの .bib の本文。

    Raises:
        make_thesis_bib.BibliographyError: S 番号の形のキー・重複キーがある場合。
    """
    extra_keys = bibliography_keys(extra_text)
    problems = [
        f"{key}: 手書きの .bib では S 番号の形のキーを使わない（文献 DB の論文用）"
        for key in extra_keys
        if RESERVED_KEY_PATTERN.match(key)
    ]
    seen: set[str] = set()
    for key in extra_keys:
        if key in seen:
            problems.append(f"{key}: 手書きの .bib で引用キーが重複しています")
        seen.add(key)
    if problems:
        raise make_thesis_bib.BibliographyError(problems)


def build_pandoc_command(
    pandoc: str,
    crossref: str,
    inputs: Sequence[Path],
    output: Path,
    metadata_file: Path,
    reference_docx: Path,
    resource_paths: Sequence[Path],
    bibliographies: Sequence[Path],
    csl_file: Path,
    lua_filters: Sequence[Path] = (),
) -> list[str]:
    """md → docx の pandoc コマンドを組み立てる。

    pandoc-crossref は citeproc より先に適用する（``@fig:`` 等を引用と誤認させないため）。
    Lua フィルタは pandoc-crossref と citeproc の後に、指定した順で適用する（crossref が
    付ける図表番号・表題と、citeproc が作る参考文献リストも処理の対象にするため）。

    Args:
        pandoc: pandoc のパス。
        crossref: pandoc-crossref のパス（フィルタとして渡す）。
        inputs: 結合する md（この順に結合される）。
        output: 出力する docx。
        metadata_file: 題目・目次・crossref 設定の YAML。
        reference_docx: 書式の雛形。
        resource_paths: 図のパスを解決する基準ディレクトリ（先頭から順に探す）。
        bibliographies: 引用に使う .bib（文献 DB の生成分と手書き分）。
        csl_file: 引用・参考文献の書式（CSL）。
        lua_filters: 適用する Lua フィルタ。

    Returns:
        subprocess に渡す引数リスト。
    """
    return [
        pandoc,
        *(str(path) for path in inputs),
        "--from=markdown",
        "--to=docx",
        f"--filter={crossref}",
        "--citeproc",
        *(f"--lua-filter={path}" for path in lua_filters),
        *(f"--bibliography={path}" for path in bibliographies),
        f"--csl={csl_file}",
        f"--metadata-file={metadata_file}",
        f"--reference-doc={reference_docx}",
        "--toc",
        f"--toc-depth={TOC_DEPTH}",
        f"--resource-path={os.pathsep.join(str(path) for path in resource_paths)}",
        f"--output={output}",
    ]


def build_docx(
    chapters_dir: Path,
    output: Path,
    *,
    pandoc: str,
    crossref: str,
    metadata_file: Path = METADATA_FILE,
    reference_docx: Path = REFERENCE_DOCX,
    resource_paths: Sequence[Path] = (THESIS_DIR, REPO_ROOT),
    csl_file: Path = CSL_FILE,
    extra_bibliography: Path = EXTRA_BIBLIOGRAPHY,
    latin_symbols_filter: Path = LATIN_SYMBOLS_FILTER,
) -> str:
    """章・節の md を結合して docx を生成する。

    図のパスは ``thesis/`` からの相対（``figures/...``）か、リポジトリルートからの相対
    （``images/...``）で書ける（``resource_paths`` の既定値）。文献 DB から生成する .bib は
    出力 docx と同じディレクトリの ``references.bib`` に書き出す（同名のファイルは上書きする）。

    Returns:
        pandoc・pandoc-crossref の標準エラー（警告。無ければ空文字列）。

    Raises:
        FileNotFoundError: 入力が無い場合。
        make_thesis_bib.BibliographyError: 文献 DB と引用用書誌が整合しない場合、手書きの
            .bib の引用キーが衝突する場合。
        subprocess.CalledProcessError: pandoc が異常終了した場合（標準エラーを含む）。
        subprocess.TimeoutExpired: pandoc の実行が上限秒数を超えた場合。
        KeyError: 表の後処理（後の空き・改ページの制御）で、生成した docx に
            ``word/document.xml`` が無い場合。
        zipfile.BadZipFile: 表の後処理（後の空き・改ページの制御）で、生成した docx を
            zip として読めない場合。
    """
    for path in (metadata_file, reference_docx, csl_file, extra_bibliography, latin_symbols_filter):
        if not path.is_file():
            raise FileNotFoundError(f"ファイルがありません: {path}")
    inputs = collect_chapter_files(chapters_dir)
    check_extra_bibliography(extra_bibliography.read_text(encoding="utf-8"))
    output.parent.mkdir(parents=True, exist_ok=True)
    generated_bibliography = output.parent / GENERATED_BIBLIOGRAPHY_NAME
    make_thesis_bib.write_bibtex(generated_bibliography)
    command = build_pandoc_command(
        pandoc,
        crossref,
        inputs,
        output,
        metadata_file,
        reference_docx,
        resource_paths,
        (generated_bibliography, extra_bibliography),
        csl_file,
        (latin_symbols_filter,),
    )
    result = subprocess.run(
        command,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=PANDOC_TIMEOUT_SECONDS,
    )
    add_space_after_tables_in_docx(output)
    keep_tables_on_one_page_in_docx(output)
    return result.stderr


def add_space_after_tables(document_xml: str, before_lines: int = SPACE_AFTER_TABLE_LINES) -> str:
    """表の直後の本文段落に、段落前の空きを入れる。

    Word の表スタイルには表の後の空きを指定できないため、表に続く本文の段落の側に
    ``w:spacing w:beforeLines`` を直接書き込む。対象は段落スタイルが
    :data:`BODY_PARAGRAPH_STYLES` の段落に限る（見出し・表題など、スタイルで前の空きを
    持つ段落は変えない）。すでに空きの指定がある段落や、要素の順序を崩すおそれのある
    段落も変えない。

    Args:
        document_xml: docx の ``word/document.xml`` の内容。
        before_lines: 段落前の空き（1/100 行単位）。

    Returns:
        空きを入れた ``word/document.xml`` の内容。

    Raises:
        ValueError: 空きが負のとき。
    """
    if before_lines < 0:
        raise ValueError(f"空きが負です: {before_lines}")

    def _insert(match: re.Match[str]) -> str:
        if match.group(2) not in BODY_PARAGRAPH_STYLES:
            return match.group(0)
        if _PPR_BEFORE_SPACING.match(document_xml, match.end()):
            return match.group(0)
        return match.group(1) + f'<w:spacing w:beforeLines="{before_lines}" />'

    return _PARAGRAPH_AFTER_TABLE.sub(_insert, document_xml)


def add_space_after_tables_in_docx(docx: Path, before_lines: int = SPACE_AFTER_TABLE_LINES) -> int:
    """docx の表の直後の本文段落に空きを入れ、同じパスへ書き戻す。

    ``word/document.xml`` 以外のパーツは、順序と圧縮方式を保ったまま写す。

    Args:
        docx: 対象の docx。
        before_lines: 段落前の空き（1/100 行単位）。

    Returns:
        空きを入れた段落の数。

    Raises:
        FileNotFoundError: docx が無い場合。
        KeyError: docx に ``word/document.xml`` が無い場合。
    """
    document_xml, updated = _rewrite_document_xml(
        docx, lambda xml: add_space_after_tables(xml, before_lines)
    )
    spacing = f'<w:spacing w:beforeLines="{before_lines}" />'
    return updated.count(spacing) - document_xml.count(spacing)


def keep_tables_on_one_page(document_xml: str) -> str:
    """表が途中で改ページしないよう、表の行と段落に改ページの制御を設定する。

    Word には「表全体を 1 ページに置く」設定が無いため、表の各行に ``w:cantSplit``
    （行の途中で改ページしない）を、最後の行以外の行の段落に ``w:keepNext``（次の段落と
    同じページに置く）を設定する。最後の行には ``w:keepNext`` を付けない（表の後の本文まで
    同じページに引き寄せないため）。すでに設定がある行・段落はそのままにする。

    Args:
        document_xml: docx の ``word/document.xml`` の内容。

    Returns:
        設定を加えた ``word/document.xml`` の内容。
    """
    return _TABLE.sub(lambda match: _keep_table_together(match.group(0)), document_xml)


def _keep_table_together(table_xml: str) -> str:
    """1 つの表の行と段落に、改ページの制御を設定する。

    すべての行に cantSplit を、最後の行を除く各行の段落に keepNext を加える。

    Args:
        table_xml: 1 つの表の XML（``<w:tbl>`` から ``</w:tbl>`` まで）。入れ子の表を
            含まないこと（含むと最初の ``</w:tbl>`` で表が終わったとみなされる）。

    Returns:
        行と段落に改ページの制御を加えた表の XML。
    """
    rows = list(_TABLE_ROW.finditer(table_xml))
    parts: list[str] = []
    last = 0
    for index, row in enumerate(rows):
        parts.append(table_xml[last : row.start()])
        row_xml = _set_cant_split(row.group(0))
        if index < len(rows) - 1:
            row_xml = _set_keep_next(row_xml)
        parts.append(row_xml)
        last = row.end()
    parts.append(table_xml[last:])
    return "".join(parts)


def _set_cant_split(row_xml: str) -> str:
    """行の書式（w:trPr）に「行の途中で改ページしない」を加える。

    Args:
        row_xml: 1 つの行の XML（``<w:tr>`` から ``</w:tr>`` まで）。

    Returns:
        行の書式に ``<w:cantSplit />`` を加えた行の XML。すでにある場合はそのまま返す。
    """
    if "<w:cantSplit" in row_xml:
        return row_xml
    head = _ROW_START.match(row_xml).end()
    rest = row_xml[head:]
    # w:trPr の子要素は順不同（CT_TrPrBase は choice）のため、先頭に入れてよい
    opening = re.match(r"\s*<w:trPr>", rest)
    if opening:
        position = head + opening.end()
        return row_xml[:position] + "<w:cantSplit />" + row_xml[position:]
    empty = re.match(r"\s*<w:trPr\s*/>", rest)
    if empty:
        return row_xml[:head] + "<w:trPr><w:cantSplit /></w:trPr>" + rest[empty.end() :]
    return row_xml[:head] + "<w:trPr><w:cantSplit /></w:trPr>" + rest


def _set_keep_next(row_xml: str) -> str:
    """行の中の段落の書式に「次の段落と同じページに置く」を加える。

    Args:
        row_xml: 1 つの行の XML（``<w:tr>`` から ``</w:tr>`` まで）。

    Returns:
        行の中の各段落の書式に ``<w:keepNext />`` を加えた行の XML。すでにある段落は
        そのままにする。
    """

    def _insert(match: re.Match[str]) -> str:
        """1 つの段落の開始部分に keepNext を加える。

        Args:
            match: ``_PARAGRAPH_START`` の一致（段落の開始タグ、段落書式の先頭、
                空の段落書式のグループを持つ）。

        Returns:
            一致した部分を置き換える文字列。
        """
        if match.group(2) is None:
            # 段落書式が無い、または空（<w:pPr />）なら、keepNext だけを持つ書式に置き換える
            return match.group(1) + "<w:pPr><w:keepNext /></w:pPr>"
        if re.match(r"\s*<w:keepNext\b", row_xml[match.end() :]):
            return match.group(0)
        # w:keepNext は段落書式で w:pStyle の直後に置く要素（CT_PPrBase の順序）
        return match.group(0) + "<w:keepNext />"

    return _PARAGRAPH_START.sub(_insert, row_xml)


def keep_tables_on_one_page_in_docx(docx: Path) -> int:
    """docx の表に改ページの制御を設定し、同じパスへ書き戻す。

    Args:
        docx: 対象の docx。

    Returns:
        設定した表の数（行を含む表の数）。

    Raises:
        FileNotFoundError: docx が無い場合。
        KeyError: docx に ``word/document.xml`` が無い場合。
    """
    _, updated = _rewrite_document_xml(docx, keep_tables_on_one_page)
    return sum(1 for table in _TABLE.finditer(updated) if _TABLE_ROW.search(table.group(0)))


def _rewrite_document_xml(docx: Path, transform: Callable[[str], str]) -> tuple[str, str]:
    """docx の ``word/document.xml`` を書き換え、同じパスへ書き戻す。

    ``word/document.xml`` 以外のパーツは、順序と圧縮方式を保ったまま写す。

    Args:
        docx: 対象の docx。
        transform: ``word/document.xml`` の内容を受け取り、書き換えた内容を返す関数。

    Returns:
        書き換え前と書き換え後の ``word/document.xml`` の内容。

    Raises:
        FileNotFoundError: docx が無い場合。
        KeyError: docx に ``word/document.xml`` が無い場合。
    """
    if not docx.is_file():
        raise FileNotFoundError(f"ファイルがありません: {docx}")
    with zipfile.ZipFile(docx) as archive:
        infos = archive.infolist()
        contents = {info.filename: archive.read(info.filename) for info in infos}
    document_xml = contents["word/document.xml"].decode("utf-8")
    updated = transform(document_xml)
    contents["word/document.xml"] = updated.encode("utf-8")
    temporary = docx.with_name(docx.name + ".tmp")
    try:
        with zipfile.ZipFile(temporary, "w") as archive:
            for info in infos:
                archive.writestr(info, contents[info.filename])
        temporary.replace(docx)
    finally:
        # 書き出しや置き換えに失敗した場合に、一時ファイルを残さない
        temporary.unlink(missing_ok=True)
    return document_xml, updated


def export_pdf_with_word(docx: Path, pdf: Path) -> None:
    """Word（COM）で docx の目次・フィールドを更新して保存し、PDF を書き出す。

    Raises:
        RuntimeError: Windows 以外で呼ばれた場合。
        subprocess.CalledProcessError: Word の操作に失敗した場合。
        subprocess.TimeoutExpired: Word の操作が上限秒数を超えた場合（ダイアログ待ち等）。
    """
    if sys.platform != "win32":
        raise RuntimeError("--pdf は Windows（Word がある環境）でのみ使えます")
    env = {**os.environ, "THESIS_DOCX": str(docx.resolve()), "THESIS_PDF": str(pdf.resolve())}
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", WORD_EXPORT_SCRIPT],
        check=True,
        capture_output=True,
        text=True,
        # 出力は WORD_EXPORT_SCRIPT で UTF-8 に固定している。固定する前に失敗した場合の出力は
        # cp932 になりうるため、読めない文字は置き換えて、元のエラーが隠れないようにする
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=WORD_TIMEOUT_SECONDS,
        # スクリプトで変えた出力の文字コードは、同じコンソールを使う呼び出し元にも残る。
        # 呼び出し元を変えないよう、PowerShell は画面に出ない別のコンソールで起動する。
        # この場合、Ctrl+C は PowerShell が終わる（最長で上限秒数）まで効かない
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def parse_arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """コマンドライン引数を解析する。

    Args:
        argv: 引数のリスト。None のときはコマンドラインの引数を使う。
    """
    parser = argparse.ArgumentParser(description="修士論文の md から docx を生成する")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="出力する docx（既定: thesis/build/thesis.docx）",
    )
    parser.add_argument(
        "--pdf",
        action="store_true",
        help="Word で目次を更新して docx を保存し、同名の PDF も書き出す（Windows のみ）",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help=(
            "pandoc・pandoc-crossref が警告（図の欠落・未定義の参照・存在しない引用キー等）を"
            "出したら失敗にする"
        ),
    )
    parser.add_argument("--pandoc", default=None, help="pandoc の実行ファイル")
    parser.add_argument("--pandoc-crossref", default=None, help="pandoc-crossref の実行ファイル")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """論文をビルドする。終了コードを返す（0: 成功、2: 失敗）。"""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    args = parse_arguments(argv)
    try:
        pandoc = find_executable("pandoc", args.pandoc)
        crossref = find_executable("pandoc-crossref", args.pandoc_crossref)
        warnings = build_docx(CHAPTERS_DIR, args.output, pandoc=pandoc, crossref=crossref)
        if warnings:
            # 図の欠落・参照先の無いラベル等の警告。docx は生成されている
            logger.warning("%s", warnings)
            if args.strict:
                logger.error("警告があるため失敗とします（--strict）")
                return EXIT_ERROR
        print(f"docx を生成しました: {args.output}")
        if args.pdf:
            pdf = args.output.with_suffix(".pdf")
            export_pdf_with_word(args.output, pdf)
            print(f"目次を更新し、PDF を書き出しました: {pdf}")
    except (FileNotFoundError, RuntimeError) as exc:
        logger.error("%s", exc)
        return EXIT_ERROR
    except make_thesis_bib.BibliographyError as exc:
        logger.error("参考文献の .bib を用意できません")
        for problem in exc.problems:
            logger.error("  - %s", problem)
        return EXIT_ERROR
    except subprocess.TimeoutExpired as exc:
        if exc.cmd[0] != "powershell":
            logger.error("%s が %g 秒を超えたため打ち切りました", exc.cmd[0], exc.timeout)
            return EXIT_ERROR
        logger.error("Word の操作が %g 秒を超えたため打ち切りました", exc.timeout)
        logger.error(
            "見えない状態の Word が残って docx を開いたままの場合がある。タスクマネージャーで"
            "WINWORD.EXE を終了してから再実行してください"
        )
        return EXIT_ERROR
    except subprocess.CalledProcessError as exc:
        logger.error("%s が失敗しました（終了コード %s）", exc.cmd[0], exc.returncode)
        if exc.stderr:
            logger.error("%s", exc.stderr)
        return EXIT_ERROR
    return EXIT_OK


def _configure_utf8_output() -> None:
    """標準出力・標準エラーを UTF-8 にする（Windows で cp932 になり文字化けするのを防ぐ）。"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


if __name__ == "__main__":
    _configure_utf8_output()
    raise SystemExit(main())
