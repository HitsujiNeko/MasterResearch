"""`thesis_source_rules` のテスト。"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.doc_checks.thesis_source_rules import (
    KIND_MALFORMED,
    KIND_MISSING,
    KIND_NO_HASH,
    KIND_NO_SOURCES,
    KIND_UPDATED,
    check_thesis_source_tracking,
    parse_section_sources,
)
from tests.helpers_thesis_source_rules import (
    _SECTION,
    _blob_hash,
    _commit_all,
    _git,
    _init_repo,
    _isolate_from_parent_repo,
    _section,
    _setup_repo_with_source,
    _write,
)


def test_parse_reads_path_and_hash() -> None:
    """`- パス @ ハッシュ` の行からパスとハッシュを読む。"""
    parsed = parse_section_sources(_section(["docs/a.md @ 0123456789"]), _SECTION)

    assert len(parsed.references) == 1
    ref = parsed.references[0]
    assert ref.path == "docs/a.md"
    assert ref.recorded_hash == "0123456789"
    assert ref.line == 5
    assert parsed.malformed == []


def test_parse_ignores_placeholder() -> None:
    """未着手の節のプレースホルダ `（執筆時に記入）` は検査対象にしない。"""
    parsed = parse_section_sources(_section(["（執筆時に記入）"]), _SECTION)

    assert parsed.references == []
    assert parsed.malformed == []


def test_parse_entry_without_hash() -> None:
    """ハッシュの無い行はパスのみを読み、ハッシュは None とする。"""
    parsed = parse_section_sources(_section(["docs/a.md"]), _SECTION)

    assert parsed.references[0].recorded_hash is None


def test_parse_reports_malformed_entry() -> None:
    """書式に合わない行（ハッシュが16進数でない等）は書式不正とする。"""
    parsed = parse_section_sources(_section(["docs/a.md @ 未記入"]), _SECTION)

    assert parsed.references == []
    assert len(parsed.malformed) == 1
    assert parsed.malformed[0].kind == KIND_MALFORMED
    assert parsed.malformed[0].line == 5


def test_parse_stops_at_next_key() -> None:
    """「依拠する正本」の後に別の項目が来たら、それ以降は正本として読まない。"""
    text = (
        "<!--\n"
        "依拠する正本:\n"
        "  - docs/a.md @ 0123456789\n"
        "目安: 10 ページ\n"
        "  - docs/b.md @ 0123456789\n"
        "-->\n"
    )

    parsed = parse_section_sources(text, _SECTION)

    assert [ref.path for ref in parsed.references] == ["docs/a.md"]


def test_parse_ignores_body_outside_metadata_comment() -> None:
    """冒頭の HTML コメントの外（本文）は解析しない。"""
    text = "## 1.1　研究背景\n\n依拠する正本:\n  - docs/a.md @ 0123456789\n"

    parsed = parse_section_sources(text, _SECTION)

    assert parsed.references == []


def test_parse_handles_crlf() -> None:
    """改行コードが CRLF でも同じ結果になる。"""
    text = _section(["docs/a.md @ 0123456789"]).replace("\n", "\r\n")

    parsed = parse_section_sources(text, _SECTION)

    assert parsed.references[0].recorded_hash == "0123456789"


def test_no_finding_when_source_unchanged(tmp_path: Path) -> None:
    """正本が記録時点から変わっていなければ何も検出しない。"""
    blob = _setup_repo_with_source(tmp_path)
    _write(tmp_path, _SECTION, _section([f"docs/a.md @ {blob[:10]}"]))
    _commit_all(tmp_path)

    assert check_thesis_source_tracking(project_root=tmp_path) == []


def test_detects_updated_source(tmp_path: Path) -> None:
    """正本を更新すると、それに依拠する節が要見直しとして検出される。"""
    old_blob = _setup_repo_with_source(tmp_path)
    _write(tmp_path, _SECTION, _section([f"docs/a.md @ {old_blob[:10]}"]))
    _commit_all(tmp_path)
    _write(tmp_path, "docs/a.md", "# A\n\n改訂版\n")
    _commit_all(tmp_path)
    new_blob = _blob_hash(tmp_path, "docs/a.md")

    findings = check_thesis_source_tracking(project_root=tmp_path)

    assert len(findings) == 1
    finding = findings[0]
    assert finding.kind == KIND_UPDATED
    assert finding.section_file == _SECTION
    assert finding.source_path == "docs/a.md"
    assert finding.recorded_hash == old_blob[:10]
    assert finding.current_hash == new_blob[:10]
    assert finding.diff_command == f"git diff {old_blob[:10]} {new_blob[:10]}"


def test_uncommitted_source_change_is_not_detected(tmp_path: Path) -> None:
    """未コミットの正本の変更は検出しない（HEAD 時点の版と比較するため）。"""
    blob = _setup_repo_with_source(tmp_path)
    _write(tmp_path, _SECTION, _section([f"docs/a.md @ {blob[:10]}"]))
    _commit_all(tmp_path)
    _write(tmp_path, "docs/a.md", "# A\n\n未コミットの変更\n")

    assert check_thesis_source_tracking(project_root=tmp_path) == []


def test_detects_missing_source(tmp_path: Path) -> None:
    """正本が移動・削除されて見つからない場合は検出する。"""
    _setup_repo_with_source(tmp_path)
    _write(tmp_path, _SECTION, _section(["docs/moved.md @ 0123456789"]))
    _commit_all(tmp_path)

    findings = check_thesis_source_tracking(project_root=tmp_path)

    assert [finding.kind for finding in findings] == [KIND_MISSING]


def test_detects_missing_hash(tmp_path: Path) -> None:
    """パスのみでハッシュが記録されていない正本は未記録として検出する。"""
    _setup_repo_with_source(tmp_path)
    _write(tmp_path, _SECTION, _section(["docs/a.md"]))
    _commit_all(tmp_path)

    findings = check_thesis_source_tracking(project_root=tmp_path)

    assert [finding.kind for finding in findings] == [KIND_NO_HASH]


def test_directory_source_detects_change_of_child(tmp_path: Path) -> None:
    """ディレクトリを正本にした場合、配下のファイルの更新で要見直しになる。"""
    _setup_repo_with_source(tmp_path)
    tree = _git(["rev-parse", "HEAD:docs"], tmp_path)
    _write(tmp_path, _SECTION, _section([f"docs/ @ {tree[:10]}"]))
    _commit_all(tmp_path)
    assert check_thesis_source_tracking(project_root=tmp_path) == []

    _write(tmp_path, "docs/b.md", "# B\n")
    _commit_all(tmp_path)

    findings = check_thesis_source_tracking(project_root=tmp_path)

    assert [(finding.kind, finding.source_path) for finding in findings] == [
        (KIND_UPDATED, "docs/")
    ]


def test_japanese_path_source(tmp_path: Path) -> None:
    """日本語を含むパスの正本も比較できる。"""
    _init_repo(tmp_path)
    _write(tmp_path, "docs/結果.md", "# 結果\n")
    _commit_all(tmp_path)
    blob = _blob_hash(tmp_path, "docs/結果.md")
    _write(tmp_path, _SECTION, _section([f"docs/結果.md @ {blob[:10]}"]))
    _commit_all(tmp_path)

    assert check_thesis_source_tracking(project_root=tmp_path) == []


def test_unstarted_section_is_skipped(tmp_path: Path) -> None:
    """状態が「未着手」の節は、ハッシュ未記録や正本の更新があっても検査しない。"""
    _setup_repo_with_source(tmp_path)
    _write(tmp_path, _SECTION, _section(["docs/a.md", "docs/moved.md @ 0123456789"], "未着手"))
    _commit_all(tmp_path)

    assert check_thesis_source_tracking(project_root=tmp_path) == []


def test_parse_reads_state() -> None:
    """メタ情報欄の「状態:」を読む。"""
    parsed = parse_section_sources(_section(["docs/a.md"], "初稿"), _SECTION)

    assert parsed.state == "初稿"
    assert [ref.path for ref in parsed.references] == ["docs/a.md"]


def test_git_failure_raises_runtime_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """git リポジトリでない場所では「正本が見つからない」ではなく例外にする。"""
    _isolate_from_parent_repo(monkeypatch, tmp_path)
    _write(tmp_path, _SECTION, _section(["docs/a.md @ 0123456789"]))

    with pytest.raises(RuntimeError, match="正本のハッシュを取得できませんでした"):
        check_thesis_source_tracking(project_root=tmp_path)


def test_no_thesis_directory(tmp_path: Path) -> None:
    """`thesis/chapters/` が無ければ何も検出しない。"""
    _setup_repo_with_source(tmp_path)

    assert check_thesis_source_tracking(project_root=tmp_path) == []


def test_placeholder_in_started_section_is_reported(tmp_path: Path) -> None:
    """未着手以外の節でプレースホルダのままなら「正本未記入」として検出する。"""
    _setup_repo_with_source(tmp_path)
    _write(tmp_path, _SECTION, _section(["（執筆時に記入）"], "確定"))
    _commit_all(tmp_path)

    findings = check_thesis_source_tracking(project_root=tmp_path)

    assert [(finding.kind, finding.line) for finding in findings] == [(KIND_NO_SOURCES, 5)]


def test_empty_sources_without_placeholder_is_not_reported(tmp_path: Path) -> None:
    """プレースホルダを消して正本を空にした節は、依拠する正本が無いものとして扱う。"""
    _setup_repo_with_source(tmp_path)
    _write(tmp_path, _SECTION, _section([], "確定"))
    _commit_all(tmp_path)

    assert check_thesis_source_tracking(project_root=tmp_path) == []


def test_dot_slash_path_is_resolved(tmp_path: Path) -> None:
    """`./docs/a.md` のような書き方でも正本を照合できる。"""
    blob = _setup_repo_with_source(tmp_path)
    _write(tmp_path, _SECTION, _section([f"./docs/a.md @ {blob[:10]}"]))
    _commit_all(tmp_path)

    assert check_thesis_source_tracking(project_root=tmp_path) == []


@pytest.mark.parametrize("bad_path", [":(exclude)docs", "C:/x.md", "../outside.md", "/abs.md"])
def test_unusual_path_is_missing_without_stopping_others(tmp_path: Path, bad_path: str) -> None:
    """特殊記法・絶対パス・リポジトリ外のパスは「正本が見つからない」とし、他の節の検査は続ける。"""
    old_blob = _setup_repo_with_source(tmp_path)
    other = "thesis/chapters/01_introduction/02_positioning.md"
    _write(tmp_path, _SECTION, _section([f"{bad_path} @ 0123456789"]))
    _write(tmp_path, other, _section([f"docs/a.md @ {old_blob[:10]}"]))
    _commit_all(tmp_path)
    _write(tmp_path, "docs/a.md", "# A\n\n改訂版\n")
    _commit_all(tmp_path)

    findings = check_thesis_source_tracking(project_root=tmp_path)

    assert [(finding.section_file, finding.kind) for finding in findings] == [
        (_SECTION, KIND_MISSING),
        (other, KIND_UPDATED),
    ]


def test_backslash_path_is_resolved(tmp_path: Path) -> None:
    """`docs\\a.md` のような `\\` 区切りのパスでも正本を照合できる。"""
    blob = _setup_repo_with_source(tmp_path)
    _write(tmp_path, _SECTION, _section(["docs" + chr(92) + f"a.md @ {blob[:10]}"]))
    _commit_all(tmp_path)

    assert check_thesis_source_tracking(project_root=tmp_path) == []


@pytest.mark.parametrize(
    "bad_line", ["docs/a.md @ 0123456789", "* docs/a.md", "-docs/a.md", "・docs/a.md"]
)
def test_parse_line_without_dash_is_malformed(bad_line: str) -> None:
    """欄の中の `- ` で始まらない行（次の項目の行を除く）は書式不正とする。"""
    text = f"<!--\n状態: 執筆中\n依拠する正本:\n  {bad_line}\n-->\n"

    parsed = parse_section_sources(text, _SECTION)

    assert parsed.references == []
    assert [(finding.kind, finding.line) for finding in parsed.malformed] == [(KIND_MALFORMED, 4)]


def test_parse_entry_without_indent() -> None:
    """字下げの無い `- パス @ ハッシュ` も正本として読む。"""
    text = "<!--\n状態: 執筆中\n依拠する正本:\n- docs/a.md @ 0123456789\n-->\n"

    parsed = parse_section_sources(text, _SECTION)

    assert [ref.path for ref in parsed.references] == ["docs/a.md"]


def test_parse_skips_blank_line_after_key() -> None:
    """「依拠する正本:」の直後の空行は読み飛ばす。"""
    text = "<!--\n依拠する正本:\n\n  - docs/a.md @ 0123456789\n-->\n"

    parsed = parse_section_sources(text, _SECTION)

    assert [ref.path for ref in parsed.references] == ["docs/a.md"]


def test_parse_one_line_key_is_malformed() -> None:
    """「依拠する正本: docs/a.md」のような1行書きは書式不正とする。"""
    text = "<!--\n依拠する正本: docs/a.md\n-->\n"

    parsed = parse_section_sources(text, _SECTION)

    assert parsed.references == []
    assert [(finding.kind, finding.line) for finding in parsed.malformed] == [(KIND_MALFORMED, 2)]


def test_parse_comment_closed_at_end_of_entry_line() -> None:
    """行末で `-->` が閉じる場合も、その行までを読み、本文は読まない。"""
    text = (
        "<!--\n依拠する正本:\n  - docs/a.md @ 0123456789 -->\n"
        "\n依拠する正本:\n  - docs/b.md @ 0123456789\n"
    )

    parsed = parse_section_sources(text, _SECTION)

    assert [ref.path for ref in parsed.references] == ["docs/a.md"]
    assert parsed.malformed == []


def test_parse_single_line_comment_has_no_sources() -> None:
    """1行で閉じたコメントの後の本文は解析しない。"""
    text = "<!-- 状態: 執筆中 -->\n\n依拠する正本:\n  - docs/a.md @ 0123456789\n"

    parsed = parse_section_sources(text, _SECTION)

    assert parsed.references == []


def test_parse_with_bom() -> None:
    """BOM 付きのファイルでもメタ情報欄を読む。"""
    text = chr(0xFEFF) + _section(["docs/a.md @ 0123456789"])

    parsed = parse_section_sources(text, _SECTION)

    assert [ref.path for ref in parsed.references] == ["docs/a.md"]
