"""CLI スクリプトを他のモジュールから import していないことのテスト。

CodingRule.md 5.4 は、CLI スクリプト（`if __name__ == "__main__":` を持つモジュール）を
他のモジュールから import しないと定めている。共有する定数・関数は CLI ではないモジュールか
`src/common/` に置く。`src/` と `scripts/` の import を構文解析で確かめる。
テストコードが CLI スクリプトを import することは対象にしない。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from src.common.config import PROJECT_ROOT

SEARCH_ROOTS = ("src", "scripts")

# CLI の入口も持つが、本体はライブラリであるモジュール（どこから import してもよい）
LIBRARIES_WITH_CLI = {
    # 正準グリッドの共通モジュール。CLI は格子の確認用の補助
    "src.analysis.urban_params.canonical_grid",
}
# 個別に認める組（import される側, import する側）と理由
ALLOWED_IMPORTS = {
    ("src.analysis.urban_params.run", "src.analysis.urban_params.__main__"): (
        "パッケージの実行入口が本体の main を呼ぶ"
    ),
    (
        "src.visualization.water_source_disagreement_map",
        "src.visualization.thesis_figure_parts",
    ): "和文フォントの設定は図の共通部品へ移す予定",
    (
        "src.visualization.water_source_disagreement_map",
        "scripts.make_thesis_roads_buildings_map",
    ): "和文フォントの設定は図の共通部品へ移す予定",
}


def _module_name(path: Path) -> str:
    """ファイルパスをドット区切りのモジュール名にする。"""
    parts = path.relative_to(PROJECT_ROOT).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _parse_modules() -> dict[str, ast.Module]:
    """対象ディレクトリの全モジュールを構文解析する。"""
    return {
        _module_name(path): ast.parse(path.read_text(encoding="utf-8"))
        for root in SEARCH_ROOTS
        for path in (PROJECT_ROOT / root).rglob("*.py")
    }


def _is_cli(tree: ast.Module) -> bool:
    """最上位に `if __name__ == "__main__":` を持つかを返す。"""
    return any(
        isinstance(node, ast.If) and "__name__" in ast.unparse(node.test) for node in tree.body
    )


def _imported_modules(tree: ast.Module) -> set[str]:
    """import 文が指すモジュール名の候補を集める（関数内の import も含む）。"""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


@pytest.fixture(scope="module")
def cli_imports() -> set[tuple[str, str]]:
    """CLI スクリプトを import している組（import される側, import する側）を求める。"""
    modules = _parse_modules()
    cli = {name for name, tree in modules.items() if _is_cli(tree)}
    return {
        (target, importer)
        for importer, tree in modules.items()
        for target in _imported_modules(tree) & cli
        if target != importer
    }


def test_cli_scripts_are_not_imported(cli_imports: set[tuple[str, str]]) -> None:
    """認めた組を除き、CLI スクリプトを import しているモジュールが無い。"""
    violations = sorted(
        (target, importer)
        for target, importer in cli_imports
        if target not in LIBRARIES_WITH_CLI and (target, importer) not in ALLOWED_IMPORTS
    )

    assert violations == []


def test_allowed_imports_are_still_used(cli_imports: set[tuple[str, str]]) -> None:
    """使われなくなった例外が一覧に残っていない。"""
    assert sorted(set(ALLOWED_IMPORTS) - cli_imports) == []
    assert LIBRARIES_WITH_CLI <= {target for target, _ in cli_imports}


def test_defaults_are_not_read_from_parse_arguments() -> None:
    """引数の定義を既定値の取得元にしない（`parse_arguments([])` を呼ばない）。"""
    calls = [
        f"{name}:{node.lineno}"
        for name, tree in _parse_modules().items()
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and ast.unparse(node.func).endswith("parse_arguments")
        and node.args
        and isinstance(node.args[0], ast.List)
        and not node.args[0].elts
    ]

    assert calls == []
