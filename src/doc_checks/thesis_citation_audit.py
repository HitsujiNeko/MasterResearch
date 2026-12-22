"""論文の引用を原典で確かめるための確認表を作り、本文と突き合わせる。

確認表は章ごとの Markdown ファイル（`thesis/citation_checks/{章のディレクトリ名}.md`）で、
1 行が本文中の 1 つの引用（引用キーと、それを付けた文の組）に当たる。原典のページ・
原典の中の場所・確認済みの列は、研究者または原典 PDF のある PC 上の作業で埋める。

このモジュールは次の 2 つを行う。

- 突き合わせ（既定）: 本文から引用を拾い、確認表と比べて、未確認の引用・本文にあって
  表に無い引用（新規）・表にあって本文から消えた引用（削除）を一覧にする。結果は
  警告として表示し、終了コードは 0（確認表を読めないときは 2）
- 下書き（`--draft {章のディレクトリ名}`）: 確認表がまだ無い章について、本文側の列を
  埋めた表の下書きを書き出す。既に表があるときは上書きせずに中止する

引用の同一性は「引用キー」と「本文で引用した文」の組で判定する。文の比較では引用記法
（`[@S1]` など）と空白を除くため、共引用の追加や空白の違いは差分にならない。文の言い回しを
直すと、旧い行は削除・新しい行は新規として表示される（主張が変わった引用は原典で
確かめ直すため）。

実行例:
    python -m src.doc_checks.thesis_citation_audit
    python -m src.doc_checks.thesis_citation_audit --draft 01_introduction
"""

from __future__ import annotations

import argparse
import csv
import logging
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from src.common.config import PROJECT_ROOT
from src.common.log_setup import configure_logging

logger = logging.getLogger(__name__)

# 原稿・確認表・書誌の置き場所（プロジェクトルートからの相対パス）
CHAPTERS_DIR = "thesis/chapters"
AUDIT_DIR = "thesis/citation_checks"
PAPERS_DB_PATH = "docs/04_archive/01_metadata/papers_database.csv"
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
CONFIRMED_MARKS = frozenset({"済", "✓", "☑"})

# HTML コメント（節のメタ情報欄）・コードブロック・コードスパン（引用として扱わない）
_HTML_COMMENT_PATTERN = re.compile(r"<!--.*?-->", re.DOTALL)
_FENCED_CODE_PATTERN = re.compile(r"^(```|~~~).*?^\1[ \t]*$", re.DOTALL | re.MULTILINE)
_INLINE_CODE_PATTERN = re.compile(r"`[^`\n]*`")

# pandoc の引用記法（角括弧の中に @キー を含むもの）と、その中の引用キー
_CITATION_BRACKET_PATTERN = re.compile(r"\[[^\[\]]*@[^\[\]]*\]")
_CITATION_KEY_PATTERN = re.compile(r"(?<![\w@])@([A-Za-z0-9_]+(?:[:.\-/][A-Za-z0-9_]+)*)")
# 図表・数式・節の相互参照（pandoc-crossref）は引用ではない
_CROSSREF_PREFIXES = ("fig:", "tbl:", "eq:", "sec:", "lst:")

# 見出し（先頭の番号「1.2.1」「第1章」を場所の表示に使う）
_HEADING_PATTERN = re.compile(r"^(#{1,6})\s+(?P<title>.+?)\s*$")
_TABLE_SEPARATOR_PATTERN = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
# 文の区切り（論文の句点は全角の「．」。4 章の規約）
_SENTENCE_PATTERN = re.compile(r"[^．]*(?:．|$)")
_WHITESPACE_PATTERN = re.compile(r"\s+")
# 表のセル区切り（`\|` はセルの中の文字として扱う）
_CELL_SPLIT_PATTERN = re.compile(r"(?<!\\)\|")


@dataclass(frozen=True)
class CitationOccurrence:
    """本文中の 1 つの引用（引用キーと、それを付けた文の組）。"""

    key: str
    section_file: str
    line: int
    location: str
    sentence: str

    @property
    def identity(self) -> tuple[str, str]:
        """突き合わせに使う同一性（引用キーと正規化した文）。"""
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
        """突き合わせに使う同一性（引用キーと正規化した文）。"""
        return (self.key, normalize_sentence(self.sentence))


@dataclass(frozen=True)
class AuditResult:
    """1 章ぶんの突き合わせの結果。"""

    chapter: str
    table_file: str | None
    occurrences: list[CitationOccurrence]
    rows: list[AuditRow]
    unconfirmed: list[AuditRow]
    new: list[CitationOccurrence]
    deleted: list[AuditRow]

    @property
    def confirmed_count(self) -> int:
        """確認済みの行の数。"""
        return sum(1 for row in self.rows if row.confirmed)


def normalize_sentence(sentence: str) -> str:
    """文から引用記法と空白を除き、比較用の文字列にする。

    Args:
        sentence: 本文で引用した文
    Returns:
        引用記法（`[@S1]` など）と空白を除いた文字列
    """
    without_citations = _CITATION_BRACKET_PATTERN.sub("", sentence)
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


def _sentence_units(line: str) -> list[tuple[int, int, str]]:
    """本文の 1 行を文に分け、(開始位置, 終了位置, 文) の一覧を返す。"""
    units: list[tuple[int, int, str]] = []
    for match in _SENTENCE_PATTERN.finditer(line):
        if match.group(0).strip():
            units.append((match.start(), match.end(), match.group(0).strip()))
    return units


def _table_clause_unit(line: str, position: int) -> tuple[int, int, str]:
    """表の行で、位置 position の引用を含む句を (開始位置, 終了位置, 「行の見出し: 句」) で返す。

    表のセルは「ハノイ市[@S9]，ダナン[@S2; @S10]」のように項目を「，」で並べるため、
    引用の直前の「，」（無ければセルの先頭）から引用記法の終わりまでを句とする。句だけでは
    何を述べたかが分からないため、行の先頭のセル（行の見出し）を前に付ける。
    """
    cell_start = line.rfind("|", 0, position) + 1
    clause_start = max(cell_start, line.rfind("，", cell_start, position) + 1)
    bracket_end = line.find("]", position) + 1
    clause = line[clause_start:bracket_end].strip()
    row_header = _split_cells(line)[0]
    return (clause_start, bracket_end, f"{row_header}: {clause}")


def extract_occurrences(
    section_path: Path, project_root: Path = PROJECT_ROOT
) -> list[CitationOccurrence]:
    """節ファイルから引用を拾う。

    本文の場所は、直前の見出しの番号と、その見出しの下で数えた段落の番号で表す
    （段落は空行で区切った本文の 1 行。表の中の引用は「表『行の見出し』の行」と表す）。
    1 つの文に同じ引用キーが 2 回あるとき（別々の句の根拠として引いたとき）は 2 件とし、
    2 件目以降の場所に「文中の N か所目」を添える。

    Args:
        section_path: 節ファイルのパス
        project_root: プロジェクトルート（表示用の相対パスの基準）
    Returns:
        本文中の出現順の引用の一覧
    """
    text = section_path.read_text(encoding="utf-8")
    masked_lines = _mask_non_text(text).splitlines()
    original_lines = text.splitlines()
    relative = section_path.resolve().relative_to(project_root.resolve()).as_posix()

    occurrences: list[CitationOccurrence] = []
    heading = ""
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
        is_table = masked.lstrip().startswith("|")
        if is_table and _TABLE_SEPARATOR_PATTERN.match(masked.strip()):
            continue
        if not is_table:
            paragraph += 1

        units = [] if is_table else _sentence_units(original)
        seen: Counter[tuple[str, int]] = Counter()
        for bracket in _CITATION_BRACKET_PATTERN.finditer(masked):
            if is_table:
                unit = _table_clause_unit(original, bracket.start())
            else:
                unit = next(
                    (u for u in units if u[0] <= bracket.start() < u[1]),
                    (0, len(original), original.strip()),
                )
            if is_table:
                row_header = _split_cells(original)[0]
                location = f"{heading} 表「{row_header}」の行"
            else:
                location = f"{heading} 第{paragraph}段落"
            for key in extract_citation_keys(bracket.group(0)):
                seen[(key, unit[0])] += 1
                count = seen[(key, unit[0])]
                occurrences.append(
                    CitationOccurrence(
                        key=key,
                        section_file=relative,
                        line=line_number,
                        location=location if count == 1 else f"{location}・文中の{count}か所目",
                        sentence=unit[2],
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
        cells = dict(zip(header, _split_cells(line), strict=False))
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

    同じ引用キーと文の組が本文・表に複数あるときは、件数の差を新規・削除として数える。

    Args:
        chapter: 章のディレクトリ名
        occurrences: 本文から拾った引用
        rows: 確認表の行
        table_file: 確認表のファイル（表示用。表が無いときは None）
    Returns:
        突き合わせの結果
    """
    remaining_rows = Counter(row.identity for row in rows)
    new: list[CitationOccurrence] = []
    for occurrence in occurrences:
        if remaining_rows[occurrence.identity] > 0:
            remaining_rows[occurrence.identity] -= 1
        else:
            new.append(occurrence)

    remaining_occurrences = Counter(occurrence.identity for occurrence in occurrences)
    deleted: list[AuditRow] = []
    unconfirmed: list[AuditRow] = []
    for row in rows:
        if remaining_occurrences[row.identity] > 0:
            remaining_occurrences[row.identity] -= 1
            if not row.confirmed:
                unconfirmed.append(row)
        else:
            deleted.append(row)

    return AuditResult(
        chapter=chapter,
        table_file=table_file,
        occurrences=occurrences,
        rows=rows,
        unconfirmed=unconfirmed,
        new=new,
        deleted=deleted,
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


def load_reference_labels(project_root: Path = PROJECT_ROOT) -> dict[str, tuple[str, str, str]]:
    """引用キーごとの (著者・年, 題名, 書誌の置き場所) を読む。

    S 番号は文献 DB（papers_database.csv）から、その他のキーは extra.bib から読む。
    読めない書誌は空の辞書として扱う（確認表の文献一覧が空欄になるだけのため）。

    Args:
        project_root: プロジェクトルート
    Returns:
        引用キーから (著者・年, 題名, 書誌の置き場所) への辞書
    """
    labels: dict[str, tuple[str, str, str]] = {}
    papers_db = project_root / PAPERS_DB_PATH
    if papers_db.exists():
        with papers_db.open(encoding="utf-8-sig", newline="") as file:
            for row in csv.DictReader(file):
                paper_id = (row.get("ID") or "").strip()
                if not paper_id:
                    continue
                author_year = f"{(row.get('著者') or '').strip()} ({(row.get('年') or '').strip()})"
                pdf = "文献 DB（PDF あり）" if (row.get("PDF有無") or "").strip() else "文献 DB"
                labels[paper_id] = (author_year, (row.get("タイトル") or "").strip(), pdf)
    else:
        logger.warning("文献 DB が見つかりません: %s", papers_db)

    extra_bib = project_root / EXTRA_BIB_PATH
    if extra_bib.exists():
        labels.update(_parse_extra_bib(extra_bib.read_text(encoding="utf-8")))
    else:
        logger.warning("手書きの書誌が見つかりません: %s", extra_bib)
    return labels


def _parse_extra_bib(text: str) -> dict[str, tuple[str, str, str]]:
    """extra.bib から引用キーごとの (著者・年, 題名, 書誌の置き場所) を読む（コメント行は除く）。"""
    body = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("%"))
    labels: dict[str, tuple[str, str, str]] = {}
    entries = re.split(r"(?m)^@", body)
    for entry in entries[1:]:
        key_match = re.match(r"\w+\{([^,\s]+),", entry)
        if not key_match:
            continue
        fields = {
            name.lower(): value.replace("{", "").replace("}", "").strip()
            for name, value in re.findall(r"(?m)^\s*(\w+)\s*=\s*\{(.*)\},?\s*$", entry)
        }
        year = fields.get("year") or fields.get("urldate", "")[:4]
        authors = [name.strip() for name in fields.get("author", "").split(" and ")]
        author = authors[0] if len(authors) <= 2 else f"{authors[0]} et al."
        if len(authors) == 2:
            author = f"{authors[0]} & {authors[1]}"
        author_year = f"{author} ({year})"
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
        "1 行が本文中の 1 つの引用（引用キーと，それを付けた文の組）に当たる．",
        "",
        "- 本文側の列（引用キー・本文の場所・本文で引用した文）は "
        "`python -m src.doc_checks.thesis_citation_audit --draft` で本文から作った．"
        "本文の場所の段落は，見出しの下で空行で区切った本文の行を数えている",
        "- 原典側の列（原典のページ・原典の中の場所・原典の根拠の一節）は原典 PDF を見て埋める．"
        "場所は行番号ではなく「段落と書き出しの数語」で示す．根拠の一節は短く引き，長い抜粋は書かない",
        f"- 確認済みは研究者が原本で確かめたら「{'」「'.join(sorted(CONFIRMED_MARKS))}」"
        "のいずれかを書く．根拠が見つからない・本文と食い違う引用は「印・メモ」に書く",
        "- 本文を直したら `python -m src.doc_checks.thesis_citation_audit` で"
        "未確認・新規・削除の引用を出し，表に反映する（新規の行は貼り付けられる形で表示される）",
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
        f"新規 {len(result.new)}・削除 {len(result.deleted)}）［{result.table_file}］"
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
