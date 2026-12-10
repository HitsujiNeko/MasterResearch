"""thesis_source_tracking.py（論文の節が依拠する正本の更新検出）のテスト。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from src.doc_checks.thesis_source_rules import (
    KIND_UPDATED,
    check_thesis_source_tracking,
)
from src.doc_checks.thesis_source_tracking import (
    main,
    stamp_section_sources,
)
from tests.helpers_thesis_source_rules import (
    _SECTION,
    _blob_hash,
    _commit_all,
    _isolate_from_parent_repo,
    _section,
    _setup_repo_with_source,
    _write,
)

# --- 解析 ---


# --- 検出 ---


def test_directory_and_child_file_at_same_time(tmp_path: Path) -> None:
    """ディレクトリとその配下のファイルを同時に正本にしても、両方を照合できる。"""
    _setup_repo_with_source(tmp_path)
    tree = _blob_hash(tmp_path, "docs")
    blob = _blob_hash(tmp_path, "docs/a.md")
    _write(tmp_path, _SECTION, _section([f"docs/ @ {tree[:10]}", f"docs/a.md @ {blob[:10]}"]))
    _commit_all(tmp_path)

    assert check_thesis_source_tracking(project_root=tmp_path) == []
    _write(tmp_path, _SECTION, _section(["docs/", "docs/a.md"]))
    assert stamp_section_sources(Path(_SECTION), project_root=tmp_path).stamped == 2


# --- 記録（--stamp） ---


def test_stamp_records_current_hash(tmp_path: Path) -> None:
    """stamp でハッシュ未記録・古いハッシュを現在の値に書き換え、検出が解消する。"""
    old_blob = _setup_repo_with_source(tmp_path)
    _write(tmp_path, "docs/b.md", "# B\n")
    _write(tmp_path, _SECTION, _section([f"docs/a.md @ {old_blob[:10]}", "docs/b.md"]))
    _commit_all(tmp_path)
    _write(tmp_path, "docs/a.md", "# A\n\n改訂版\n")
    _commit_all(tmp_path)
    assert len(check_thesis_source_tracking(project_root=tmp_path)) == 2

    result = stamp_section_sources(Path(_SECTION), project_root=tmp_path)

    assert result.is_ok
    assert result.stamped == 2
    text = (tmp_path / _SECTION).read_text(encoding="utf-8")
    assert f"  - docs/a.md @ {_blob_hash(tmp_path, 'docs/a.md')[:10]}\n" in text
    assert f"  - docs/b.md @ {_blob_hash(tmp_path, 'docs/b.md')[:10]}\n" in text
    assert check_thesis_source_tracking(project_root=tmp_path) == []


def test_stamp_preserves_other_lines_and_crlf(tmp_path: Path) -> None:
    """stamp は該当行以外を変えず、CRLF の改行コードも保持する。"""
    blob = _setup_repo_with_source(tmp_path)
    original = _section(["docs/a.md", "（執筆時に記入）"]).replace("\n", "\r\n")
    _write(tmp_path, _SECTION, original)

    stamp_section_sources(Path(_SECTION), project_root=tmp_path)

    expected = original.replace("  - docs/a.md\r\n", f"  - docs/a.md @ {blob[:10]}\r\n")
    assert (tmp_path / _SECTION).read_bytes().decode("utf-8") == expected


def test_stamp_reports_missing_source(tmp_path: Path) -> None:
    """HEAD に無い正本の行は書き換えず、そのパスを返す。"""
    _setup_repo_with_source(tmp_path)
    original = _section(["docs/moved.md @ 0123456789"])
    _write(tmp_path, _SECTION, original)

    result = stamp_section_sources(Path(_SECTION), project_root=tmp_path)

    assert result.not_found == ["docs/moved.md"]
    assert not result.is_ok
    assert (tmp_path / _SECTION).read_text(encoding="utf-8") == original


def test_stamp_absolute_path_and_bom(tmp_path: Path) -> None:
    """絶対パスで指定でき、BOM 付きのファイルでも BOM を保持して記録する。"""
    blob = _setup_repo_with_source(tmp_path)
    bom = chr(0xFEFF)
    _write(tmp_path, _SECTION, bom + _section(["docs/a.md"]))

    result = stamp_section_sources(tmp_path / _SECTION, project_root=tmp_path)

    assert result.is_ok
    text = (tmp_path / _SECTION).read_bytes().decode("utf-8")
    assert text.startswith(bom + "<!--")
    assert f"  - docs/a.md @ {blob[:10]}\n" in text


def test_stamp_directory_source_then_detects_change(tmp_path: Path) -> None:
    """末尾 `/` 付きのディレクトリを stamp し、配下の変更で要見直しになる。"""
    _setup_repo_with_source(tmp_path)
    _write(tmp_path, _SECTION, _section(["docs/"]))
    _commit_all(tmp_path)

    assert stamp_section_sources(Path(_SECTION), project_root=tmp_path).is_ok
    _commit_all(tmp_path)
    assert check_thesis_source_tracking(project_root=tmp_path) == []

    _write(tmp_path, "docs/a.md", "# A\n\n改訂版\n")
    _commit_all(tmp_path)

    findings = check_thesis_source_tracking(project_root=tmp_path)
    assert [(finding.kind, finding.source_path) for finding in findings] == [
        (KIND_UPDATED, "docs/")
    ]


def test_stamp_does_not_rewrite_unchanged_file(tmp_path: Path) -> None:
    """記録済みのハッシュが現在の値と同じなら、ファイルを書き直さない。"""
    blob = _setup_repo_with_source(tmp_path)
    _write(tmp_path, _SECTION, _section([f"docs/a.md @ {blob[:10]}"]))
    target = tmp_path / _SECTION
    os.utime(target, ns=(1_000_000_000, 1_000_000_000))

    result = stamp_section_sources(Path(_SECTION), project_root=tmp_path)

    assert result.is_ok
    assert target.stat().st_mtime_ns == 1_000_000_000


def test_stamp_reports_malformed_and_empty(tmp_path: Path) -> None:
    """書式不正の行は記録せず返す。正本が1件も無い節は成功としない。"""
    _setup_repo_with_source(tmp_path)
    _write(tmp_path, _SECTION, _section(["docs/a.md @ 未記入"]))

    malformed_result = stamp_section_sources(Path(_SECTION), project_root=tmp_path)

    assert [finding.line for finding in malformed_result.malformed] == [5]
    assert not malformed_result.is_ok

    _write(tmp_path, _SECTION, _section(["（執筆時に記入）"]))

    empty_result = stamp_section_sources(Path(_SECTION), project_root=tmp_path)

    assert empty_result.stamped == 0
    assert not empty_result.is_ok


def test_stamp_keeps_comment_end_on_same_line(tmp_path: Path) -> None:
    """行末で `-->` が閉じる行を stamp しても `-->` を残し、本文がコメントに入らない。"""
    blob = _setup_repo_with_source(tmp_path)
    original = "<!--\n状態: 執筆中\n依拠する正本:\n  - docs/a.md -->\n\n本文\n"
    _write(tmp_path, _SECTION, original)

    result = stamp_section_sources(Path(_SECTION), project_root=tmp_path)

    assert result.is_ok
    text = (tmp_path / _SECTION).read_text(encoding="utf-8")
    assert text == original.replace("  - docs/a.md -->", f"  - docs/a.md @ {blob[:10]} -->")
    _commit_all(tmp_path)
    assert check_thesis_source_tracking(project_root=tmp_path) == []


def test_stamp_partial_success(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """一部の正本が見つからない場合も、見つかった正本は記録し、その件数を表示する。"""
    blob = _setup_repo_with_source(tmp_path)
    _write(tmp_path, _SECTION, _section(["docs/a.md", "docs/moved.md"]))

    exit_code = main(["--stamp", _SECTION], project_root=tmp_path)

    assert exit_code == 1
    text = (tmp_path / _SECTION).read_text(encoding="utf-8")
    assert f"  - docs/a.md @ {blob[:10]}\n" in text
    assert "  - docs/moved.md\n" in text
    output = capsys.readouterr().out
    assert "正本が HEAD に見つからない: docs/moved.md" in output
    assert "上記以外の 1 件はハッシュを記録しました" in output


def test_stamp_missing_file_raises(tmp_path: Path) -> None:
    """節ファイルが無い場合は日本語のメッセージで例外にする。"""
    _setup_repo_with_source(tmp_path)

    with pytest.raises(FileNotFoundError, match="節ファイルが見つかりません"):
        stamp_section_sources(Path(_SECTION), project_root=tmp_path)


# --- コマンドライン ---


def test_main_reports_findings_with_exit_zero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """検出結果を表示し、要見直しがあっても終了コードは0とする。"""
    _setup_repo_with_source(tmp_path)
    _write(tmp_path, _SECTION, _section(["docs/a.md @ 0123456789"]))
    _commit_all(tmp_path)

    exit_code = main([], project_root=tmp_path)

    assert exit_code == 0
    output = capsys.readouterr().out
    assert f"{_SECTION}:5 [{KIND_UPDATED}] docs/a.md" in output
    assert "git diff 0123456789" in output


def test_main_stamp_returns_one_when_source_missing(tmp_path: Path) -> None:
    """--stamp で正本が見つからない行があれば終了コード1を返す。"""
    _setup_repo_with_source(tmp_path)
    _write(tmp_path, _SECTION, _section(["docs/moved.md"]))

    assert main(["--stamp", _SECTION], project_root=tmp_path) == 1


def test_main_stamp_multiple_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """--stamp に複数の節ファイルを渡すと、それぞれを記録する。"""
    _setup_repo_with_source(tmp_path)
    other = "thesis/chapters/01_introduction/02_positioning.md"
    _write(tmp_path, _SECTION, _section(["docs/a.md"]))
    _write(tmp_path, other, _section(["docs/a.md"]))

    exit_code = main(["--stamp", _SECTION, other], project_root=tmp_path)

    assert exit_code == 0
    assert capsys.readouterr().out.count("[OK]") == 2


def test_main_stamp_empty_section_returns_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """記録する正本が無い節に --stamp すると [NG] で終了コード1を返す。"""
    _setup_repo_with_source(tmp_path)
    _write(tmp_path, _SECTION, _section(["（執筆時に記入）"]))

    exit_code = main(["--stamp", _SECTION], project_root=tmp_path)

    assert exit_code == 1
    assert "記録する正本がありません" in capsys.readouterr().out


def test_main_stamp_missing_file_returns_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """存在しない節ファイルに --stamp すると [NG] で終了コード1を返す。"""
    _setup_repo_with_source(tmp_path)

    exit_code = main(["--stamp", _SECTION], project_root=tmp_path)

    assert exit_code == 1
    assert "[NG] 節ファイルが見つかりません" in capsys.readouterr().out


def test_main_stamp_git_failure_returns_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """--stamp で git の実行に失敗した場合は、例外ではなく [NG] で終了コード1を返す。"""
    _isolate_from_parent_repo(monkeypatch, tmp_path)
    _write(tmp_path, _SECTION, _section(["docs/a.md"]))

    exit_code = main(["--stamp", _SECTION], project_root=tmp_path)

    assert exit_code == 1
    assert "[NG] 正本のハッシュを取得できませんでした" in capsys.readouterr().out
