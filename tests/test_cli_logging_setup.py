"""ログを出す CLI スクリプトが、ログの出力先を設定していることのテスト。

進捗は `logging` で出す（CodingRule.md 5.3）。設定を呼び忘れた CLI では INFO の記録が
表示されず、エラーも出ないまま進捗が消えるため、構文解析で確かめる。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from src.common.config import PROJECT_ROOT

SEARCH_ROOTS = ("src", "scripts")

# ログの出力先を設定する呼び出し
SETUP_CALLS = {"configure_logging", "basicConfig"}
# ログを出す呼び出し（`logger.xxx(...)`）
LOG_METHODS = {"debug", "info", "warning", "error", "exception", "critical"}


def _module_paths() -> list[Path]:
    """対象ディレクトリの全モジュールのパスを返す。"""
    return sorted(path for root in SEARCH_ROOTS for path in (PROJECT_ROOT / root).rglob("*.py"))


def _is_cli(tree: ast.Module) -> bool:
    """最上位に `if __name__ == "__main__":` を持つかを返す。"""
    return any(
        isinstance(node, ast.If) and "__name__" in ast.unparse(node.test) for node in tree.body
    )


def _emits_log(tree: ast.Module) -> bool:
    """`logger` への記録の呼び出しがあるかを返す。"""
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in LOG_METHODS
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "logger"
        for node in ast.walk(tree)
    )


def _configures_logging(tree: ast.Module) -> bool:
    """ログの出力先を設定する呼び出しがあるかを返す。"""
    names = {
        func.id if isinstance(func, ast.Name) else func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        for func in [node.func]
        if isinstance(func, ast.Name | ast.Attribute)
    }
    return bool(names & SETUP_CALLS)


def _logging_cli_paths() -> list[Path]:
    """自分でログを出す CLI スクリプトを集める。"""
    paths = []
    for path in _module_paths():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if _is_cli(tree) and _emits_log(tree):
            paths.append(path)
    return paths


@pytest.mark.parametrize(
    "path", _logging_cli_paths(), ids=lambda p: p.relative_to(PROJECT_ROOT).as_posix()
)
def test_logging_cli_configures_logging(path: Path) -> None:
    """ログを出す CLI は、ログの出力先を設定している。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))

    assert _configures_logging(tree), "main() の先頭で configure_logging() を呼ぶこと"
