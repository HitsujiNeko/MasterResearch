"""危険操作ガードの、gh api・gh alias・git エイリアス経由の迂回に対する判定のテスト。

gh pr merge / gh repo delete / git push --force と同じ操作を、REST・GraphQL の直接呼び出しや
別名（エイリアス）で行う形を拒否し、読み取りやコメント投稿などの通常の使い方は許可することを
確かめる。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.helpers import load_script_module

SCRIPT_PATH = (
    Path(__file__).resolve().parents[2] / ".claude" / "hooks" / "dangerous_command_guard.py"
)

target = load_script_module(SCRIPT_PATH, "dangerous_command_guard_gh_api")


@pytest.mark.parametrize(
    "command",
    [
        "gh api -X PUT repos/o/r/pulls/1/merge",
        "gh api --method PUT repos/o/r/pulls/1/merge -f merge_method=squash",
        "gh api --method=PUT /repos/o/r/pulls/1/merge",
        "gh api -XPUT repos/o/r/pulls/1/merge",
        "gh api repos/o/r/merges -f base=main -f head=feature",
        "gh api graphql -f query='mutation{mergePullRequest(input:{pullRequestId:\"x\"}){x}}'",
        "gh api graphql -f query='mutation{enablePullRequestAutoMerge(input:{}){x}}'",
        "gh api graphql -F query='mutation{deleteRef(input:{refId:\"x\"}){x}}'",
        "gh api -X DELETE repos/o/r",
        "gh api -X DELETE repos/o/r/git/refs/heads/main",
        "gh api -X PATCH repos/o/r/git/refs/heads/main -F sha=abc -F force=true",
        'bash -c "gh api -X PUT repos/o/r/pulls/1/merge"',
        "(cd /tmp && gh api -X PUT repos/o/r/pulls/1/merge)",
        # 短縮オプションに値を続けて書く形・ほかの短縮オプションと結合した形
        "gh api -X=PUT repos/o/r/pulls/1/merge",
        "gh api -iX PUT repos/o/r/pulls/1/merge",
        "gh api repos/o/r/merges -fbase=main -fhead=x",
        "gh api graphql -fquery='mutation{mergePullRequest(input:{}){x}}'",
        # メソッドの指定がなくても --input があれば POST になる
        "gh api repos/o/r/merges --input body.json",
        "gh api /graphql -f query='mutation{mergePullRequest(input:{}){x}}'",
        # 番号・リポジトリ名・メソッド・終点・本文を変数で渡す形
        "N=5; gh api -X PUT repos/o/r/pulls/$N/merge",
        'gh api -X PUT "repos/$R/pulls/5/merge"',
        "gh api -X DELETE repos/o/r/git/refs/heads/$B",
        "gh api -X DELETE repos/$R",
        "gh api -X $M repos/o/r/pulls/5/merge",
        "P=repos/o/r/pulls/5/merge; gh api -X PUT $P",
        "Q='mutation{mergePullRequest(input:{}){x}}'; gh api graphql -f query=\"$Q\"",
    ],
)
def test_blocks_gh_api_merge_and_delete(command: str) -> None:
    """gh api によるマージ・リポジトリ削除・リモートブランチの削除や書き換えを拒否する。"""
    assert target.inspect_command(command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "gh api repos/o/r/issues?per_page=1",
        'gh api --paginate "repos/o/r/issues?state=open&per_page=100"',
        "gh api repos/o/r/issues/5/comments -F body=@comment.md",
        "gh api -X POST repos/o/r/pulls --input request.json",
        "gh api -X PATCH repos/o/r/pulls/3 -f draft=false",
        "gh api -X DELETE repos/o/r/issues/comments/5",
        "gh api repos/o/r/pulls/1/merge",
        "gh api graphql -f query='query{viewer{login}}'",
        "gh api repos/o/r/issues/$N",
        "gh api repos/o/r/pulls/$N/merge",
        "gh api -X POST repos/o/r/pulls/$N/comments/1/replies -F body=@x.md",
        "gh api -X DELETE repos/$R/issues/comments/5",
        'gh api graphql -f query="$QUERY" -F cursor="$CURSOR"',
        "gh api repos/o/r/issues -q '.[].title' -X GET",
    ],
)
def test_allows_normal_gh_api_usage(command: str) -> None:
    """読み取り・コメント・PR の作成や更新など、ワークフローで使う gh api は許可する。"""
    assert target.inspect_command(command) is None


@pytest.mark.parametrize(
    "command",
    ["gh alias set pm 'pr merge'", "gh alias import aliases.yml"],
)
def test_blocks_gh_alias_registration(command: str) -> None:
    """gh の別名の登録は、別名経由の迂回を防ぐため拒否する。"""
    assert target.inspect_command(command) is not None


def test_allows_gh_alias_list() -> None:
    """別名の一覧表示は許可する。"""
    assert target.inspect_command("gh alias list") is None


@pytest.mark.parametrize(
    "command",
    [
        "git -c alias.p='!git push -f' p",
        "git -c alias.p='push --force' p",
        "git -c alias.r='reset --hard' r",
        "git --config-env=alias.p=MY_ALIAS p",
        "git --config-env alias.p=MY_ALIAS p",
        "git config alias.p '!git push -f'",
        "git config --global alias.fp 'push --force'",
        "git config set alias.c 'clean -fdx'",
    ],
)
def test_blocks_dangerous_git_alias(command: str) -> None:
    """危険操作を中身に持つ git エイリアスの定義を拒否する。"""
    assert target.inspect_command(command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "git -c core.quotepath=false log",
        "git -c alias.st=status st",
        "git config alias.st status",
        "git config user.name someone",
    ],
)
def test_allows_harmless_git_config(command: str) -> None:
    """危険操作を含まない設定・エイリアスは許可する。"""
    assert target.inspect_command(command) is None
