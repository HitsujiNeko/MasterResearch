"""危険操作ガードの、ローカルの変更を破棄する git 操作に対する判定のテスト。

``git reset --hard``・``git clean`` と同じく作業ツリーの変更や退避を戻せない形で消す操作
（checkout・restore・switch の破棄、stash clear・drop、worktree remove --force、main の
付け替え）を拒否し、ブランチの切り替えやファイルを名指しした復元などの通常の操作は
許可することを確かめる。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.helpers import load_script_module

SCRIPT_PATH = (
    Path(__file__).resolve().parents[2] / ".claude" / "hooks" / "dangerous_command_guard.py"
)

target = load_script_module(SCRIPT_PATH, "dangerous_command_guard_local_discard")


@pytest.mark.parametrize(
    "command",
    [
        "git checkout -- .",
        "git checkout .",
        "git checkout -f main",
        "git checkout --force",
        "git restore .",
        "git restore --staged --worktree .",
        "git restore -SW :/",
        "git switch -f main",
        "git switch --discard-changes main",
        "git switch -C feature",
        "git checkout -B main origin/main",
        "git checkout -qf",
        "git restore -sHEAD .",
        "git restore -sS1 .",
        "git stash clear",
        "git stash drop",
        "git stash drop stash@{1}",
        "git worktree remove --force ../x",
        "git worktree remove -f x",
        "git branch -f main HEAD~3",
        "git branch -D main",
        "git branch -M main old",
        "git -C repo checkout -- .",
        'bash -c "git restore ."',
    ],
)
def test_blocks_local_discard(command: str) -> None:
    """作業ツリー・退避・main を戻せない形で変える git 操作を拒否する。"""
    assert target.inspect_command(command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "git checkout main",
        "git checkout -b feature/x",
        "git checkout -- src/a.py",
        "git checkout HEAD~1 -- docs/x.md",
        "git restore src/a.py",
        "git restore --staged .",
        "git switch main",
        "git switch -c feature",
        # 値を続けて書く形（ブランチ名の f を -f と取り違えない）
        "git checkout -bfeature/x",
        "git switch -cfix/foo",
        "git branch --merged main",
        "git branch -vv main",
        "git stash",
        "git stash pop",
        "git stash list",
        "git worktree remove .claude/worktrees/x",
        "git worktree add ../x main",
        "git branch -D 123/feature",
        "git branch -d old",
        "git branch --show-current",
        "git branch -a",
    ],
)
def test_allows_normal_local_operations(command: str) -> None:
    """ブランチの切り替え・名指しの復元・作業ブランチの削除などは許可する。"""
    assert target.inspect_command(command) is None
