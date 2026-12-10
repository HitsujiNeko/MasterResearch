"""`thesis_source_rules` と元のスクリプトのテストで共有する補助。"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

_SECTION = "thesis/chapters/01_introduction/01_background.md"


def _git(args: list[str], cwd: Path) -> str:
    """git を実行し、標準出力を返す。"""
    result = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)
    return result.stdout.decode("utf-8").strip()


def _init_repo(repo_dir: Path) -> None:
    """テスト用の git リポジトリを作る（改行コードの自動変換は無効にする）。"""
    _git(["init", "-q"], repo_dir)
    _git(["config", "user.email", "test@example.com"], repo_dir)
    _git(["config", "user.name", "Test"], repo_dir)
    _git(["config", "commit.gpgsign", "false"], repo_dir)
    _git(["config", "core.autocrlf", "false"], repo_dir)


def _write(repo_dir: Path, relative_path: str, content: str) -> None:
    """改行コードを変換せずに UTF-8 でファイルを書く。"""
    path = repo_dir / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode("utf-8"))


def _commit_all(repo_dir: Path) -> None:
    """作業ツリーの変更をすべてコミットする。"""
    _git(["add", "-A"], repo_dir)
    _git(["commit", "-q", "-m", "test commit"], repo_dir)


def _blob_hash(repo_dir: Path, relative_path: str) -> str:
    """HEAD 時点のパスのオブジェクトハッシュを返す。"""
    return _git(["rev-parse", f"HEAD:{relative_path}"], repo_dir)


def _section(sources: list[str], state: str = "執筆中") -> str:
    """指定した正本の行を持つ節ファイルの本文を作る。"""
    entries = "".join(f"  - {source}\n" for source in sources)
    return (
        "<!--\n"
        "見出し: 1.1　研究背景\n"
        f"状態: {state}\n"
        "依拠する正本:\n"
        f"{entries}"
        "-->\n"
        "\n"
        "## 1.1　研究背景\n"
        "\n"
        "本文．\n"
    )


def _setup_repo_with_source(repo_dir: Path) -> str:
    """正本 docs/a.md をコミットし、その blob ハッシュを返す。"""
    _init_repo(repo_dir)
    _write(repo_dir, "docs/a.md", "# A\n\n初版\n")
    _commit_all(repo_dir)
    return _blob_hash(repo_dir, "docs/a.md")


def _isolate_from_parent_repo(monkeypatch: pytest.MonkeyPatch, repo_dir: Path) -> None:
    """repo_dir の親にある git リポジトリや GIT_DIR を git に探させない（git 失敗の前提を固定）。"""
    monkeypatch.delenv("GIT_DIR", raising=False)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(repo_dir.parent))
