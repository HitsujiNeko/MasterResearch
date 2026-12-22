"""論文の引用を原典で確かめるための確認表を作り、本文と突き合わせる。

確認表は章ごとの Markdown ファイル（`thesis/citation_checks/{章のディレクトリ名}.md`）で、
1 行が本文中の 1 つの引用（引用キーと、それを付けた文の組）に当たる。原典のページ・
原典の中の場所・確認済みの列は、研究者または原典 PDF のある PC 上の作業で埋める。

このモジュールは次の 2 つを行う。

- 突き合わせ（既定）: 本文から引用を拾い、確認表と比べて、未確認の引用・本文にあって
  表に無い引用（新規）・表にあって本文から消えた引用（削除）を一覧にする。結果は
  標準出力に要確認の一覧として出し、終了コードは 0（確認表を読めないときは 2）
- 下書き（`--draft {章のディレクトリ名}`）: 確認表がまだ無い章について、本文側の列を
  埋めた表の下書きを書き出す。既に表があるときは上書きせずに中止する

引用の同一性は「引用キー」と「本文で引用した文の中の引用の位置」で判定する。確認表の
「本文で引用した文」では、その行が扱う引用記法を `**[@S1]**` のように太字にする。比較では
太字の引用記法を位置の印に置き換え、その他の引用記法と空白を除くため、共引用の追加や
空白の違いは差分にならない。文の言い回しを直したり、引用を文の中の別の句へ動かしたりすると、
旧い行は削除・新しい行は新規として表示される（主張が変わった引用は原典で確かめ直すため）。
本文の場所（節・段落）だけが変わった行は「場所の変更」として表示する。

実行例:
    python -m src.doc_checks.thesis_citation_audit
    python -m src.doc_checks.thesis_citation_audit --draft 01_introduction
"""

from __future__ import annotations

import argparse
import csv
import logging
import re
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path

from src.common.config import PROJECT_ROOT
from src.common.log_setup import configure_logging

logger = logging.getLogger(__name__)

# 原稿・確認表・書誌の置き場所（プロジェクトルートからの相対パス）
CHAPTERS_DIR = "thesis/chapters"
AUDIT_DIR = "thesis/citation_checks"
PAPERS_DB_PATH = "docs/04_archive/01_metadata/papers_database.csv"
PAPERS_BIBLIOGRAPHY_PATH = "docs/04_archive/01_metadata/papers_bibliography.csv"
EXTRA_BIB_PATH = "thesis/references/extra.bib"

# 確認表の列名（列の並びは自由。突き合わせは列名で読む）
COLUMN_NUMBER = "No"
COLUMN_KEY = "引用キー"
COLUMN_LOCATION = "本文の場所"
COLUMN_SENTENCE = "本文で引用した文"
COLUMN_PAGE = "原典のページ"
COLUMN_PLACE = "原典の中の場所（段落・書き出し）"
COLUMN_EXCERPT = "原典の根拠の一節"
COLUMN_CONFIRMED = "確認済み"
COLUMN_NOTE = "印・メモ"
TABLE_COLUMNS = (
    COLUMN_NUMBER,
    COLUMN_KEY,
    COLUMN_LOCATION,
    COLUMN_SENTENCE,
    COLUMN_PAGE,
    COLUMN_PLACE,
    COLUMN_EXCERPT,
    COLUMN_CONFIRMED,
    COLUMN_NOTE,
)

# 「確認済み」の列にこの文字があれば確認済みとみなす
CONFIRMED_MARKS = frozenset({"済", "済み", "✓", "✔", "☑"})

# 見出しより前の本文の場所の表示
NO_HEADING_LABEL = "（見出しの前）"

# HTML コメント（節のメタ情報欄）・コードブロック・コードスパン（引用として扱わない）
_HTML_COMMENT_PATTERN = re.compile(r"<!--.*?-->", re.DOTALL)
_FENCED_CODE_PATTERN = re.compile(r"^(```|~~~).*?^\1[ \t]*$", re.DOTALL | re.MULTILINE)
_INLINE_CODE_PATTERN = re.compile(r"`[^`\n]*`")

# pandoc の引用記法（角括弧の中に @キー を含むもの）と、その中の引用キー
_CITATION_BRACKET_PATTERN = re.compile(r"\[[^\[\]]*@[^\[\]]*\]")
_CITATION_KEY_PATTERN = re.compile(r"(?<![\w@])@([A-Za-z0-9_]+(?:[:.\-/][A-Za-z0-9_]+)*)")
# 確認表の文で、その行が扱う引用記法を示す太字（`**[@S1]**`）
_TARGET_CITATION_PATTERN = re.compile(r"\*\*(\[[^\[\]]*@[^\[\]]*\])\*\*")
# 比較用の文字列で、その行が扱う引用の位置を表す印
_TARGET_MARK = "◆"
# 図表・数式・節の相互参照（pandoc-crossref）は引用ではない
_CROSSREF_PREFIXES = ("fig:", "tbl:", "eq:", "sec:", "lst:")

# 見出し（先頭の番号「1.2.1」「第1章」を場所の表示に使う）
_HEADING_PATTERN = re.compile(r"^(#{1,6})\s+(?P<title>.+?)\s*$")
_TABLE_SEPARATOR_PATTERN = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
# 文の区切り（論文の句点は全角の「．」。執筆規約 4 章）。括弧の中の「．」では区切らない
_SENTENCE_END = "．"
_OPEN_BRACKETS = "（(「『"
_CLOSE_BRACKETS = "）)」』"
_WHITESPACE_PATTERN = re.compile(r"\s+")
# 段落として数えない行（図・数式の行と、表のキャプション「: … {#tbl:…}」）
_NON_PARAGRAPH_PATTERN = re.compile(r"^\s*(!\[|\$\$|:\s)")
# 表のセル区切り（`\|` はセルの中の文字として扱う）
_CELL_SPLIT_PATTERN = re.compile(r"(?<!\\)\|")


@dataclass(frozen=True)
class CitationOccurrence:
    """本文中の 1 つの引用（引用キーと、それを付けた文の中の位置）。

    sentence は、その引用の引用記法を `**[@S1]**` のように太字にした文である。
    """

    key: str
    section_file: str
    line: int
    location: str
    sentence: str

    @property
    def identity(self) -> tuple[str, str]:
        """突き合わせに使う同一性（引用キーと、引用の位置の印を入れて正規化した文）。"""
        return (self.key, normalize_sentence(self.sentence))


@dataclass(frozen=True)
class AuditRow:
    """確認表の 1 行。"""

    number: str
    key: str
    location: str
    sentence: str
    confirmed: bool

    @property
    def identity(self) -> tuple[str, str]:
        """突き合わせに使う同一性（引用キーと、引用の位置の印を入れて正規化した文）。"""
        return (self.key, normalize_sentence(self.sentence))


@dataclass(frozen=True)
class AuditResult:
    """1 章ぶんの突き合わせの結果。

    moved は、本文と対応したが本文の場所（節・段落）が表と変わった (表の行, 本文の引用)。
    """

    chapter: str
    table_file: str | None
    occurrences: list[CitationOccurrence]
    rows: list[AuditRow]
    unconfirmed: list[AuditRow]
    new: list[CitationOccurrence]
    deleted: list[AuditRow]
    moved: list[tuple[AuditRow, CitationOccurrence]]

    @property
    def confirmed_count(self) -> int:
        """本文と対応した行のうち確認済みの数（本文から消えた行は数えない）。"""
        deleted_ids = {id(row) for row in self.deleted}
        return sum(1 for row in self.rows if row.confirmed and id(row) not in deleted_ids)


def normalize_sentence(sentence: str) -> str:
    """文を比較用の文字列にする。

    太字の引用記法（その行が扱う引用）を位置の印に置き換え、その他の引用記法と空白を除く。

    Args:
        sentence: 本文で引用した文
    Returns:
        比較用の文字列
    """
    marked = _TARGET_CITATION_PATTERN.sub(_TARGET_MARK, sentence)
    without_citations = _CITATION_BRACKET_PATTERN.sub("", marked)
    return _WHITESPACE_PATTERN.sub("", without_citations)


def extract_citation_keys(bracket_text: str) -> list[str]:
    """1 つの引用記法（`[@S12; @S13]` など）から引用キーを出現順に取り出す。

    Args:
        bracket_text: 角括弧を含む引用記法の文字列
    Returns:
        引用キーの一覧（相互参照は除き、重複は 1 つにまとめる）
    """
    keys: list[str] = []
    for match in _CITATION_KEY_PATTERN.finditer(bracket_text):
        key = match.group(1)
        if key.startswith(_CROSSREF_PREFIXES) or key in keys:
            continue
        keys.append(key)
    return keys


def find_bare_citation_keys(masked_line: str) -> list[str]:
    """角括弧の外にある引用キー（`@S7 によれば` の形）を返す（相互参照は除く）。

    確認表は角括弧の引用記法だけを拾うため、この形の引用は警告して知らせる。

    Args:
        masked_line: HTML コメント・コードを空白にした本文の 1 行
    Returns:
        角括弧の外にある引用キーの一覧
    """
    outside = _CITATION_BRACKET_PATTERN.sub(" ", masked_line)
    return [
        match.group(1)
        for match in _CITATION_KEY_PATTERN.finditer(outside)
        if not match.group(1).startswith(_CROSSREF_PREFIXES)
    ]


def _blank_keep_newlines(match: re.Match[str]) -> str:
    """一致範囲を改行だけ残して空白にする（行番号と文字位置を保つため）。"""
    return re.sub(r"[^\n]", " ", match.group(0))


def _mask_non_text(text: str) -> str:
    """HTML コメント・コードブロック・コードスパンを空白に置き換える。"""
    masked = _HTML_COMMENT_PATTERN.sub(_blank_keep_newlines, text)
    masked = _FENCED_CODE_PATTERN.sub(_blank_keep_newlines, masked)
    return _INLINE_CODE_PATTERN.sub(_blank_keep_newlines, masked)


def _heading_label(title: str) -> str:
    """見出しの文字列から場所の表示に使う番号（「1.2.1」「第1章」）を取り出す。"""
    return re.split(r"[\s　]", title, maxsplit=1)[0]


def _split_cells(line: str) -> list[str]:
    """表の行をセルに分ける（前後の `|` を除き、`\\|` はセルの中の文字として残す）。"""
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|") and not stripped.endswith("\\|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in _CELL_SPLIT_PATTERN.split(stripped)]


def _sentence_spans(line: str) -> list[tuple[int, int]]:
    """本文の 1 行を文に分け、(開始位置, 終了位置) の一覧を返す。

    括弧の中の「．」（「（平均は 2.9 °C．2.2 項）」など）では区切らない。句点の後に
    置かれた引用記法だけの断片（「．[@S1]」）は、直前の文に含める。
    """
    spans: list[tuple[int, int]] = []
    start = 0
    depth = 0
    for index, char in enumerate(line):
        if char in _OPEN_BRACKETS:
            depth += 1
        elif char in _CLOSE_BRACKETS:
            depth = max(depth - 1, 0)
        elif char == _SENTENCE_END and depth == 0:
            spans.append((start, index + 1))
            start = index + 1
    if line[start:].strip():
        spans.append((start, len(line)))

    merged: list[tuple[int, int]] = []
    for span_start, span_end in spans:
        fragment = _CITATION_BRACKET_PATTERN.sub("", line[span_start:span_end])
        if merged and not fragment.strip(" \t．"):
            merged[-1] = (merged[-1][0], span_end)
        elif line[span_start:span_end].strip():
            merged.append((span_start, span_end))
    return merged


def _table_clause_span(line: str, position: int) -> tuple[int, int]:
    """表の行で、位置 position の引用を含む句の (開始位置, 終了位置) を返す。

    表のセルは「ハノイ市[@S9]，ダナン[@S2; @S10]」のように項目を「，」で並べるため、
    引用の直前の「，」（無ければセルの先頭）から引用記法の終わりまでを句とする。
    """
    cell_start = line.rfind("|", 0, position) + 1
    clause_start = max(cell_start, line.rfind("，", cell_start, position) + 1)
    bracket_end = line.find("]", position) + 1
    return (clause_start, bracket_end)


def _marked_text(line: str, span: tuple[int, int], bracket: re.Match[str]) -> str:
    """span の範囲の文で、bracket の引用記法を太字にした文字列を返す。"""
    start, end = span
    text = line[start : bracket.start()] + f"**{bracket.group(0)}**" + line[bracket.end() : end]
    return text.strip()


def extract_occurrences(
    section_path: Path, project_root: Path = PROJECT_ROOT
) -> list[CitationOccurrence]:
    """節ファイルから引用を拾う。

    本文の場所は、直前の見出しの番号と、その見出しの下で数えた段落の番号で表す。段落は
    空行でない本文の行を 1 つずつ数える（箇条書きの 1 項目も 1 段落と数え、表・図・数式の
    行と表のキャプションは数えない）。表の中の
    引用は「表『行の見出し』の行」と表し、文の代わりに「行の見出し: 引用を含む句」を使う。
    角括弧の外の引用キー（`@S7 によれば`）は拾わず、警告する。

    Args:
        section_path: 節ファイルのパス
        project_root: プロジェクトルート（表示用の相対パスの基準）
    Returns:
        本文中の出現順の引用の一覧
    """
    text = section_path.read_text(encoding="utf-8")
    # 改行以外の文字の置き換えで行が増減しないよう、"\n" だけで行に分ける
    masked_lines = _mask_non_text(text).split("\n")
    original_lines = text.split("\n")
    relative = section_path.resolve().relative_to(project_root.resolve()).as_posix()

    occurrences: list[CitationOccurrence] = []
    heading = NO_HEADING_LABEL
    paragraph = 0
    for line_number, (masked, original) in enumerate(
        zip(masked_lines, original_lines, strict=True), start=1
    ):
        if not masked.strip():
            continue
        heading_match = _HEADING_PATTERN.match(masked)
        if heading_match:
            heading = _heading_label(heading_match.group("title"))
            paragraph = 0
            continue
        for key in find_bare_citation_keys(masked):
            logger.warning(
                "角括弧の無い引用は確認表に拾われません: %s:%d @%s", relative, line_number, key
            )
        is_table = masked.lstrip().startswith("|")
        if is_table and _TABLE_SEPARATOR_PATTERN.match(masked.strip()):
            continue
        if not is_table and not _NON_PARAGRAPH_PATTERN.match(masked):
            paragraph += 1

        spans = [] if is_table else _sentence_spans(original)
        for bracket in _CITATION_BRACKET_PATTERN.finditer(masked):
            if is_table:
                row_header = _split_cells(original)[0]
                location = f"{heading} 表「{row_header}」の行"
                clause = _marked_text(
                    original, _table_clause_span(original, bracket.start()), bracket
                )
                sentence = f"{row_header}: {clause}"
            else:
                location = f"{heading} 第{paragraph}段落"
                span = next(
                    (s for s in spans if s[0] <= bracket.start() < s[1]), (0, len(original))
                )
                sentence = _marked_text(original, span, bracket)
            for key in extract_citation_keys(bracket.group(0)):
                occurrences.append(
                    CitationOccurrence(
                        key=key,
                        section_file=relative,
                        line=line_number,
                        location=location,
                        sentence=sentence,
                    )
                )
    return occurrences


def collect_chapter_occurrences(
    chapter: str, project_root: Path = PROJECT_ROOT
) -> list[CitationOccurrence]:
    """1 章（章のディレクトリ）の全節から引用を拾う。

    Args:
        chapter: 章のディレクトリ名（例: `01_introduction`）
        project_root: プロジェクトルート
    Returns:
        節ファイル名の昇順・本文中の出現順の引用の一覧
    Raises:
        FileNotFoundError: 章のディレクトリが無いとき
    """
    chapter_dir = project_root / CHAPTERS_DIR / chapter
    if not chapter_dir.is_dir():
        raise FileNotFoundError(f"章のディレクトリがありません: {chapter_dir}")
    occurrences: list[CitationOccurrence] = []
    for section_path in sorted(chapter_dir.glob("*.md")):
        occurrences.extend(extract_occurrences(section_path, project_root))
    return occurrences


def list_chapters(project_root: Path = PROJECT_ROOT) -> list[str]:
    """原稿の章のディレクトリ名を昇順で返す。"""
    chapters_dir = project_root / CHAPTERS_DIR
    if not chapters_dir.is_dir():
        return []
    return sorted(path.name for path in chapters_dir.iterdir() if path.is_dir())


def audit_table_path(chapter: str, project_root: Path = PROJECT_ROOT) -> Path:
    """章の確認表のパスを返す。"""
    return project_root / AUDIT_DIR / f"{chapter}.md"


def parse_audit_table(table_path: Path) -> list[AuditRow]:
    """確認表のファイルから行を読む。

    列名 `引用キー` と `本文で引用した文` を含む見出し行を持つ表を確認表とみなし、
    列名で値を読む（列の並びは問わない）。

    Args:
        table_path: 確認表のファイルのパス
    Returns:
        確認表の行の一覧（ファイル内の順）
    Raises:
        ValueError: 確認表の見出し行が見つからないとき
    """
    lines = table_path.read_text(encoding="utf-8").splitlines()
    header_index = next(
        (
            index
            for index, line in enumerate(lines)
            if line.lstrip().startswith("|")
            and COLUMN_KEY in _split_cells(line)
            and COLUMN_SENTENCE in _split_cells(line)
        ),
        None,
    )
    if header_index is None:
        raise ValueError(
            f"確認表の見出し行（{COLUMN_KEY}・{COLUMN_SENTENCE} の列）がありません: {table_path}"
        )
    header = _split_cells(lines[header_index])

    rows: list[AuditRow] = []
    for line in lines[header_index + 1 :]:
        if not line.lstrip().startswith("|"):
            break
        if _TABLE_SEPARATOR_PATTERN.match(line.strip()):
            continue
        values = _split_cells(line)
        if len(values) != len(header):
            logger.warning(
                "確認表の列の数が見出しと違います（セルの中の | は \\| と書く）: %s: %s",
                table_path,
                line.strip()[:60],
            )
        cells = dict(zip(header, values, strict=False))
        rows.append(
            AuditRow(
                number=cells.get(COLUMN_NUMBER, ""),
                key=cells.get(COLUMN_KEY, "").strip("`"),
                location=cells.get(COLUMN_LOCATION, ""),
                sentence=cells.get(COLUMN_SENTENCE, "").replace("\\|", "|"),
                confirmed=cells.get(COLUMN_CONFIRMED, "").strip() in CONFIRMED_MARKS,
            )
        )
    return rows


def compare_occurrences(
    chapter: str,
    occurrences: list[CitationOccurrence],
    rows: list[AuditRow],
    table_file: str | None,
) -> AuditResult:
    """本文の引用と確認表の行を突き合わせる。

    同一性（引用キーと引用の位置）が同じ行と引用を、表・本文それぞれの順に対応させる。
    対応しない本文の引用は新規、対応しない表の行は削除とする。

    Args:
        chapter: 章のディレクトリ名
        occurrences: 本文から拾った引用
        rows: 確認表の行
        table_file: 確認表のファイル（表示用。表が無いときは None）
    Returns:
        突き合わせの結果
    """
    pending: dict[tuple[str, str], deque[int]] = defaultdict(deque)
    for index, occurrence in enumerate(occurrences):
        pending[occurrence.identity].append(index)

    matched: set[int] = set()
    deleted: list[AuditRow] = []
    unconfirmed: list[AuditRow] = []
    moved: list[tuple[AuditRow, CitationOccurrence]] = []
    for row in rows:
        if not pending[row.identity]:
            deleted.append(row)
            continue
        index = pending[row.identity].popleft()
        matched.add(index)
        if not row.confirmed:
            unconfirmed.append(row)
        if row.location != occurrences[index].location:
            moved.append((row, occurrences[index]))
    new = [occurrence for index, occurrence in enumerate(occurrences) if index not in matched]

    return AuditResult(
        chapter=chapter,
        table_file=table_file,
        occurrences=occurrences,
        rows=rows,
        unconfirmed=unconfirmed,
        new=new,
        deleted=deleted,
        moved=moved,
    )


def audit_chapter(chapter: str, project_root: Path = PROJECT_ROOT) -> AuditResult:
    """1 章の本文と確認表を突き合わせる（確認表が無い章は行 0 件として扱う）。

    Args:
        chapter: 章のディレクトリ名
        project_root: プロジェクトルート
    Returns:
        突き合わせの結果
    """
    occurrences = collect_chapter_occurrences(chapter, project_root)
    table_path = audit_table_path(chapter, project_root)
    if not table_path.exists():
        return compare_occurrences(chapter, occurrences, [], None)
    rows = parse_audit_table(table_path)
    table_file = table_path.relative_to(project_root).as_posix()
    return compare_occurrences(chapter, occurrences, rows, table_file)


def escape_cell(text: str) -> str:
    """表のセルに入れる文字列の `|` をエスケープする。"""
    return text.replace("|", "\\|")


def format_table_row(number: int | str, occurrence: CitationOccurrence) -> str:
    """引用 1 件を、原典側の列を空欄にした確認表の 1 行にする。

    Args:
        number: 行の番号
        occurrence: 本文の引用
    Returns:
        Markdown の表の 1 行
    """
    cells = [str(number), f"`{occurrence.key}`", occurrence.location]
    cells.append(escape_cell(occurrence.sentence))
    cells.extend([""] * (len(TABLE_COLUMNS) - len(cells)))
    return "| " + " | ".join(cells) + " |"


def format_authors(authors: str) -> str:
    """BibTeX 形式の著者（`姓, 名 and 姓, 名`）を表示用に短くする。

    1 名は姓のみ、2 名は「姓 & 姓」、3 名以上は「姓 et al.」とする。機関名など
    「,」の無い著者は、その文字列のまま使う。

    Args:
        authors: BibTeX 形式の著者
    Returns:
        表示用の著者
    """
    names = [name.strip() for name in authors.split(" and ") if name.strip()]
    families = [name.split(",", 1)[0].strip() for name in names]
    if len(families) >= 3:
        return f"{families[0]} et al."
    return " & ".join(families)


def load_reference_labels(project_root: Path = PROJECT_ROOT) -> dict[str, tuple[str, str, str]]:
    """引用キーごとの (著者・年, 題名, 書誌の置き場所) を読む。

    S 番号は引用用書誌（papers_bibliography.csv。原典 PDF と照合済みの書誌）から読み、
    原典 PDF の有無を文献 DB（papers_database.csv）から添える。その他のキーは extra.bib
    から読む。読めない書誌は警告して空として扱う（確認表の文献一覧が空欄になるだけのため）。

    Args:
        project_root: プロジェクトルート
    Returns:
        引用キーから (著者・年, 題名, 書誌の置き場所) への辞書
    """
    has_pdf = {
        paper_id: bool((row.get("PDF有無") or "").strip())
        for paper_id, row in _read_csv_by_id(project_root / PAPERS_DB_PATH).items()
    }
    labels: dict[str, tuple[str, str, str]] = {}
    for paper_id, row in _read_csv_by_id(project_root / PAPERS_BIBLIOGRAPHY_PATH).items():
        author_year = f"{format_authors(row.get('著者') or '')} ({(row.get('年') or '').strip()})"
        source = "文献 DB（PDF あり）" if has_pdf.get(paper_id) else "文献 DB"
        labels[paper_id] = (author_year, (row.get("題名") or "").strip(), source)

    extra_bib = project_root / EXTRA_BIB_PATH
    if extra_bib.exists():
        labels.update(parse_extra_bib(extra_bib.read_text(encoding="utf-8")))
    else:
        logger.warning("手書きの書誌が見つかりません: %s", extra_bib)
    return labels


def _read_csv_by_id(csv_path: Path) -> dict[str, dict[str, str]]:
    """ID 列を持つ CSV を ID ごとの行の辞書として読む（無いときは警告して空を返す）。"""
    if not csv_path.exists():
        logger.warning("書誌の CSV が見つかりません: %s", csv_path)
        return {}
    with csv_path.open(encoding="utf-8-sig", newline="") as file:
        return {
            (row.get("ID") or "").strip(): row
            for row in csv.DictReader(file)
            if (row.get("ID") or "").strip()
        }


def parse_extra_bib(text: str) -> dict[str, tuple[str, str, str]]:
    """extra.bib から引用キーごとの (著者・年, 題名, 書誌の置き場所) を読む。

    `%` で始まるコメント行は読まない。発行年（year）の無い Web ページは、年の代わりに
    参照日（urldate）を「参照 YYYY-MM-DD」として示す。

    Args:
        text: extra.bib の内容
    Returns:
        引用キーから (著者・年, 題名, "extra.bib") への辞書
    """
    body = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("%"))
    labels: dict[str, tuple[str, str, str]] = {}
    for entry in re.split(r"(?m)^@", body)[1:]:
        key_match = re.match(r"\w+\{([^,\s]+),", entry)
        if not key_match:
            continue
        fields = {
            name.lower(): value.replace("{", "").replace("}", "").strip()
            for name, value in re.findall(r"(?m)^\s*(\w+)\s*=\s*\{(.*)\},?\s*$", entry)
        }
        when = fields.get("year") or (
            f"参照 {fields['urldate']}" if fields.get("urldate") else "年不明"
        )
        author_year = f"{format_authors(fields.get('author', ''))} ({when})"
        labels[key_match.group(1)] = (author_year, fields.get("title", ""), "extra.bib")
    return labels


def render_draft_table(
    chapter: str,
    occurrences: list[CitationOccurrence],
    labels: dict[str, tuple[str, str, str]],
) -> str:
    """章の確認表の下書き（Markdown）を作る。

    Args:
        chapter: 章のディレクトリ名
        occurrences: 本文から拾った引用
        labels: 引用キーごとの (著者・年, 題名, 書誌の置き場所)
    Returns:
        確認表のファイルの内容
    """
    numbers_by_key: dict[str, list[int]] = {}
    for number, occurrence in enumerate(occurrences, start=1):
        numbers_by_key.setdefault(occurrence.key, []).append(number)

    lines = [
        f"# 引用の原典確認表（{chapter}）",
        "",
        "本文の引用ごとに，原典のどこに根拠があるかを記録し，"
        "研究者が原本で確かめた引用に「確認済み」を付ける表．"
        "1 行が本文中の 1 つの引用に当たり，その行が扱う引用記法を"
        "「本文で引用した文」の中で太字（`**[@S1]**`）にしている．",
        "",
        "- 本文側の列（引用キー・本文の場所・本文で引用した文）は "
        "`python -m src.doc_checks.thesis_citation_audit --draft` で本文から作った．"
        "本文の場所の段落は，見出しの下で空行でない本文の行を数えている"
        "（箇条書きの 1 項目も 1 段落と数え，表・図・数式の行と表のキャプションは数えない）．"
        "太字の印は突き合わせに使うため消さない",
        "- 原典側の列（原典のページ・原典の中の場所・原典の根拠の一節）は原典 PDF を見て埋める．"
        "場所は行番号ではなく「段落と書き出しの数語」で示す．根拠の一節は短く引き，長い抜粋は書かない",
        f"- 確認済みは研究者が原本で確かめたら「{'」「'.join(sorted(CONFIRMED_MARKS))}」"
        "のいずれかを書く．根拠が見つからない・本文と食い違う引用は「印・メモ」に書く",
        "- 本文を直したら `python -m src.doc_checks.thesis_citation_audit` で"
        "未確認・新規・削除の引用を出し，表に反映する（新規の行は表の 1 行の形で表示されるので，"
        "先頭の空白と末尾の「← ファイル:行」を除いて貼る）",
        "",
        "## 文献一覧",
        "",
        "| 引用キー | 著者（年） | 題名 | 書誌の置き場所 | 確認表の No |",
        "|---|---|---|---|---|",
    ]
    for key, numbers in numbers_by_key.items():
        author_year, title, source = labels.get(key, ("", "", "書誌なし"))
        number_text = ", ".join(str(number) for number in numbers)
        lines.append(
            f"| `{key}` | {escape_cell(author_year)} | {escape_cell(title)} "
            f"| {source} | {number_text} |"
        )

    lines.extend(
        [
            "",
            "## 確認表",
            "",
            "| " + " | ".join(TABLE_COLUMNS) + " |",
            "|" + "---|" * len(TABLE_COLUMNS),
        ]
    )
    for number, occurrence in enumerate(occurrences, start=1):
        lines.append(format_table_row(number, occurrence))
    return "\n".join(lines) + "\n"


def write_draft(chapter: str, project_root: Path = PROJECT_ROOT) -> Path:
    """章の確認表の下書きを書き出す。

    Args:
        chapter: 章のディレクトリ名
        project_root: プロジェクトルート
    Returns:
        書き出したファイルのパス
    Raises:
        FileExistsError: 既に確認表があるとき（埋めた内容を消さないため上書きしない）
    """
    table_path = audit_table_path(chapter, project_root)
    if table_path.exists():
        raise FileExistsError(f"確認表が既にあります（上書きしません）: {table_path}")
    occurrences = collect_chapter_occurrences(chapter, project_root)
    content = render_draft_table(chapter, occurrences, load_reference_labels(project_root))
    table_path.parent.mkdir(parents=True, exist_ok=True)
    table_path.write_text(content, encoding="utf-8")
    logger.info("引用 %d 件の確認表の下書きを作りました", len(occurrences))
    return table_path


def format_result(result: AuditResult) -> list[str]:
    """1 章ぶんの突き合わせの結果を表示用の行にする。

    Args:
        result: 突き合わせの結果
    Returns:
        表示する行の一覧
    """
    if result.table_file is None:
        return [f"{result.chapter}: 確認表なし（本文の引用 {len(result.occurrences)} 件）"]

    lines = [
        f"{result.chapter}: 本文の引用 {len(result.occurrences)} 件・表 {len(result.rows)} 行"
        f"（確認済み {result.confirmed_count}・未確認 {len(result.unconfirmed)}・"
        f"新規 {len(result.new)}・削除 {len(result.deleted)}・場所の変更 {len(result.moved)}）"
        f"［{result.table_file}］"
    ]
    if result.unconfirmed:
        lines.append("  未確認:")
        lines.extend(
            f"    - No.{row.number} {row.key}（{row.location}）" for row in result.unconfirmed
        )
    if result.new:
        lines.append("  新規（本文にあって表に無い。次の行を表に足す）:")
        lines.extend(
            f"    {format_table_row('新', occurrence)}"
            f"  ← {occurrence.section_file}:{occurrence.line}"
            for occurrence in result.new
        )
    if result.deleted:
        lines.append("  削除（表にあって本文から消えた。行を消すか本文に合わせて直す）:")
        lines.extend(
            f"    - No.{row.number} {row.key}（{row.location}）: {row.sentence}"
            for row in result.deleted
        )
    if result.moved:
        lines.append("  場所の変更（本文の場所の列を直す）:")
        lines.extend(
            f"    - No.{row.number} {row.key}: {row.location} → {occurrence.location}"
            for row, occurrence in result.moved
        )
    return lines


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    """コマンドライン引数を解釈する。

    Args:
        argv: 引数のリスト。None のときはコマンドラインの引数を使う
    Returns:
        解析済み引数
    """
    parser = argparse.ArgumentParser(description="論文の引用を確認表と突き合わせる")
    parser.add_argument(
        "--draft",
        metavar="CHAPTER",
        help="確認表の下書きを作る章のディレクトリ名（例: 01_introduction）。"
        "既存の表は上書きしない",
    )
    parser.add_argument(
        "chapters",
        nargs="*",
        help="突き合わせる章のディレクトリ名（省略時は全章）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, project_root: Path = PROJECT_ROOT) -> int:
    """確認表の下書きを作るか、本文と確認表を突き合わせて結果を表示する。

    Args:
        argv: コマンドライン引数のリスト（parse_arguments に渡す）
        project_root: プロジェクトルート
    Returns:
        終了コード（指摘があっても 0。章・確認表を読めない、または下書きを作れないときは 2）
    """
    configure_logging()
    args = parse_arguments(argv)

    if args.draft:
        try:
            table_path = write_draft(args.draft, project_root)
        except (FileNotFoundError, FileExistsError) as error:
            logger.error("確認表の下書きを作れません: %s", error)
            return 2
        print(f"書き出しました: {table_path}")
        return 0

    chapters = args.chapters or list_chapters(project_root)
    print("[INFO] 引用の原典確認（要確認。fail 対象外）:")
    for chapter in chapters:
        try:
            result = audit_chapter(chapter, project_root)
        except (FileNotFoundError, ValueError) as error:
            logger.error("章を突き合わせられません: %s（%s）", chapter, error)
            return 2
        for line in format_result(result):
            print(f"  {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
