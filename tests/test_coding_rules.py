"""コーディング規約のうち、ruff で確かめられないものの検査。

CodingRule.md 7章は、テキストを読み書きするときに `encoding` を指定すると定めている。
指定しないと Windows では cp932 が使われる呼び出しがある。ruff にはこれを確かめるルールが
無いため、`src/`・`scripts/`・`.claude/hooks/`・`.claude/skills/` の Python ファイルを
構文解析して確かめる。

次の呼び出しを対象にする。

- pandas の `read_csv`・`to_csv`・`read_json`（`to_json` は `encoding` の引数を持たない）
- `subprocess` の `run`・`check_output`・`Popen` で、出力を文字列として受け取るもの。
  差し替え用の引数経由の呼び出し（`runner(...)` など）は、`text=True`・
  `universal_newlines=True` を指定したもの
- テキストモードの `open`・`Path.open` と、`Path.read_text`・`write_text`

これ以外（`logging.FileHandler`・`tempfile.NamedTemporaryFile`・`gzip.open`・
`io.TextIOWrapper`、モードを変数で渡す `Path.open` など）の指定漏れは検出しない。

あわせて、CodingRule.md 5.4 の CLI の雛形（`main(argv)`・`parse_arguments(argv)`）を、
`src/`・`scripts/` の `if __name__ == "__main__":` を持つモジュールについて確かめる。
hook（`.claude/hooks/`）は標準入力の JSON を読み、コマンドライン引数を持たないため対象にしない。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from src.common.config import PROJECT_ROOT

# `.claude/` は worktree を置く場所でもあるため、コードを置くフォルダだけを指定する
SEARCH_ROOTS = ("src", "scripts", ".claude/hooks", ".claude/skills")

PANDAS_TEXT_FUNCTIONS = {"read_csv", "to_csv", "read_json"}
SUBPROCESS_FUNCTIONS = {"run", "check_output", "Popen"}
# どれか 1 つでも指定すると、出力がバイト列ではなく文字列になる
SUBPROCESS_TEXT_KEYWORDS = ("text", "universal_newlines", "errors")
# そのうち、他の関数にも同名の引数がありにくいもの
SUBPROCESS_TEXT_SWITCHES = ("text", "universal_newlines")
# `Path.open` の第 1 引数（モード）の形。`fiona.open(path)` などの第 1 引数と区別する
MODE_PATTERN = re.compile(r"[rwaxbt+]+")


def _keywords(call: ast.Call) -> dict[str, ast.expr]:
    """キーワード引数を名前で引けるようにする（`**kwargs` は含めない）。"""
    return {keyword.arg: keyword.value for keyword in call.keywords if keyword.arg}


def _argument(call: ast.Call, name: str, position: int) -> ast.expr | None:
    """キーワードか位置で指定された引数を返す。指定が無ければ None。"""
    keywords = _keywords(call)
    if name in keywords:
        return keywords[name]
    return call.args[position] if len(call.args) > position else None


def _is_text_mode(call: ast.Call, position: int) -> bool:
    """`mode` の指定がテキストモードかを返す（指定が無い・定数でない場合はテキストとみなす）。"""
    mode = _argument(call, "mode", position)
    return not (isinstance(mode, ast.Constant) and "b" in str(mode.value))


def _looks_like_path_open(call: ast.Call) -> bool:
    """`.open(...)` の呼び出しが `Path.open` の形（第 1 引数が無いか、モード）かを返す。"""
    if not call.args:
        return True
    first = call.args[0]
    return isinstance(first, ast.Constant) and bool(MODE_PATTERN.fullmatch(str(first.value)))


def _reads_command_output_as_text(
    call: ast.Call, name: str, owner: str, subprocess_names: set[str]
) -> bool:
    """呼び出しが、外部コマンドの出力を文字列として受け取る指定を持つかを返す。"""
    keywords = _keywords(call)
    # `runner=subprocess.run` のように差し替えた呼び出しは関数名で見分けられないため、
    # `text=True`・`universal_newlines=True` は関数名に関係なく対象にする
    if any(
        isinstance(keywords.get(key), ast.Constant) and keywords[key].value is True
        for key in SUBPROCESS_TEXT_SWITCHES
    ):
        return True
    if name not in SUBPROCESS_FUNCTIONS:
        return False
    if owner != "subprocess" and name not in subprocess_names:
        return False
    # subprocess を直接呼ぶ場合は、定数でない指定（`text=flag`）と `errors` だけの指定も対象にする
    return any(
        key in keywords
        and not (isinstance(keywords[key], ast.Constant) and not keywords[key].value)
        for key in SUBPROCESS_TEXT_KEYWORDS
    )


def _lacks_encoding(call: ast.Call, subprocess_names: set[str]) -> bool:
    """呼び出しが、`encoding` の指定が必要なのに指定していないかを返す。

    Args:
        call: 調べる呼び出し。
        subprocess_names: `from subprocess import ...` で読み込んだ名前。
    """
    function = call.func
    if isinstance(function, ast.Attribute):
        name, owner = function.attr, ast.unparse(function.value)
    elif isinstance(function, ast.Name):
        name, owner = function.id, ""
    else:
        return False

    if name in PANDAS_TEXT_FUNCTIONS:
        return "encoding" not in _keywords(call)
    if _reads_command_output_as_text(call, name, owner, subprocess_names):
        return "encoding" not in _keywords(call)
    if name == "open" and owner in ("", "io"):
        return _is_text_mode(call, 1) and _argument(call, "encoding", 3) is None
    if name == "open" and _looks_like_path_open(call):
        return _is_text_mode(call, 0) and _argument(call, "encoding", 2) is None
    if name == "read_text" and owner:
        return _argument(call, "encoding", 0) is None
    if name == "write_text" and owner:
        return _argument(call, "encoding", 1) is None
    return False


def find_missing_encoding(source: str) -> list[tuple[int, str]]:
    """ソースコードから `encoding` の指定漏れを探し、行番号と呼び出し式を返す。"""
    tree = ast.parse(source)
    subprocess_names = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "subprocess"
        for alias in node.names
    }
    return sorted(
        (node.lineno, ast.unparse(node))
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and _lacks_encoding(node, subprocess_names)
    )


def _python_files(root: str) -> list[Path]:
    """検査対象のディレクトリにある Python ファイルを返す。"""
    return sorted((PROJECT_ROOT / root).rglob("*.py"))


def test_text_io_specifies_encoding() -> None:
    """テキストの入出力に `encoding` の指定漏れが無い。"""
    violations = [
        f"{path.relative_to(PROJECT_ROOT).as_posix()}:{line}: {call}"
        for root in SEARCH_ROOTS
        for path in _python_files(root)
        for line, call in find_missing_encoding(path.read_text(encoding="utf-8-sig"))
    ]

    assert not violations, "encoding の指定がありません:\n" + "\n".join(violations)


@pytest.mark.parametrize("root", ["src", "scripts", ".claude/hooks"])
def test_search_roots_have_python_files(root: str) -> None:
    """検査対象が空になって、何も調べないまま合格しないことを確かめる。"""
    assert _python_files(root)


@pytest.mark.parametrize(
    "source",
    [
        "pd.read_csv(path)",
        "frame.to_csv(path, index=False)",
        "pd.read_json(path)",
        "subprocess.run(command, text=True)",
        "subprocess.check_output(command, universal_newlines=True)",
        "subprocess.Popen(command, errors='replace')",
        "from subprocess import run\nrun(command, text=True)",
        "runner(command, text=True)",
        "self.runner(command, universal_newlines=True)",
        "open(path)",
        "open(path, 'w')",
        "open(path, mode=mode)",
        "io.open(path)",
        "path.open()",
        "path.open('a', newline='')",
        "path.open(mode='w')",
        "path.read_text()",
        "path.write_text(content)",
    ],
)
def test_missing_encoding_is_detected(source: str) -> None:
    """`encoding` の指定が無いテキストの入出力を検出する。"""
    assert len(find_missing_encoding(source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        "pd.read_csv(path, encoding='utf-8')",
        "frame.to_csv(path, encoding='utf-8')",
        "subprocess.run(command)",
        "subprocess.run(command, text=False)",
        "subprocess.run(command, text=True, encoding='utf-8')",
        "runner(command, text=True, encoding='utf-8')",
        "axes.annotate(text='見出し', xy=point)",
        "open(path, encoding='utf-8')",
        "open(path, 'r', -1, 'utf-8')",
        "open(path, 'rb')",
        "open(path, mode='wb')",
        "path.open(encoding='utf-8')",
        "path.open('rb')",
        "fiona.open(path)",
        "rasterio.open(path, 'w', **profile)",
        "zip_file.open(member_name)",
        "path.read_text(encoding='utf-8')",
        "path.read_text('utf-8')",
        "path.write_text(content, 'utf-8')",
        "path.write_bytes(content)",
        "frame.to_json(path)",
        "crs.to_string()",
    ],
)
def test_valid_calls_are_accepted(source: str) -> None:
    """指定がある呼び出しと、指定が不要な呼び出しを漏れとしない。"""
    assert find_missing_encoding(source) == []


# CLI の形（CodingRule.md 5.4）を確かめる対象。
# hook は標準入力の JSON を読み、コマンドライン引数を持たないため含めない
CLI_ROOTS = ("src", "scripts")
PARSER_FUNCTIONS = ("parse_arguments", "build_argument_parser")


def _is_main_guard(node: ast.stmt) -> bool:
    """文が `if __name__ == "__main__":` かを返す。"""
    if not (isinstance(node, ast.If) and isinstance(node.test, ast.Compare)):
        return False
    test = node.test
    return (
        isinstance(test.left, ast.Name)
        and test.left.id == "__name__"
        and len(test.ops) == 1
        and isinstance(test.ops[0], ast.Eq)
        and isinstance(test.comparators[0], ast.Constant)
        and test.comparators[0].value == "__main__"
    )


def _takes_optional_argv(function: ast.FunctionDef) -> bool:
    """関数の最初の引数が、既定値 None の `argv` かを返す。"""
    arguments = function.args
    positional = arguments.posonlyargs + arguments.args
    if not positional or positional[0].arg != "argv":
        return False
    default_index = len(arguments.defaults) - len(positional)
    if default_index < 0:
        return False
    default = arguments.defaults[default_index]
    return isinstance(default, ast.Constant) and default.value is None


def _creates_parser(statement: ast.stmt) -> bool:
    """文（関数定義など）の中に `ArgumentParser(...)` の呼び出しがあるかを返す。"""
    return any(
        isinstance(node, ast.Call) and ast.unparse(node.func).split(".")[-1] == "ArgumentParser"
        for node in ast.walk(statement)
    )


def _passes_argv(main: ast.FunctionDef, functions: dict[str, ast.FunctionDef]) -> bool:
    """`main` が `argv` を `parse_arguments` か、`argv` を受け取る関数に渡すかを返す。"""
    receivers = {name for name, function in functions.items() if _takes_optional_argv(function)} | {
        "parse_arguments"
    }
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in receivers
        and any(
            isinstance(value, ast.Name) and value.id == "argv"
            for value in [*node.args, *(keyword.value for keyword in node.keywords)]
        )
        for node in ast.walk(main)
    )


def _raises_system_exit_of_main(guard: ast.If) -> bool:
    """`__main__` の分岐の本体（`else` は除く）が `raise SystemExit(main(...))` を含むか。"""
    for node in (child for statement in guard.body for child in ast.walk(statement)):
        if not (isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call)):
            continue
        call = node.exc
        if ast.unparse(call.func) != "SystemExit" or not call.args:
            continue
        inner = call.args[0]
        if isinstance(inner, ast.Call) and ast.unparse(inner.func) == "main":
            return True
    return False


def find_cli_shape_violations(source: str) -> list[str]:
    """CLI スクリプトが雛形（CodingRule.md 5.4）の形から外れている点を返す。

    `if __name__ == "__main__":` を持つモジュールを CLI とみなし、次を確かめる。

    - `main` があり、最初の引数が既定値 None の `argv`
    - `ArgumentParser` を作るのは `parse_arguments` か `build_argument_parser` だけ
    - `ArgumentParser` を使うなら `parse_arguments` があり、最初の引数が既定値 None の `argv`で、
      `main` が `argv` を `parse_arguments`（か、`argv` を受け取る同じモジュールの関数）に渡している
    - `main` の戻り値が `int` なら、`raise SystemExit(main())` で呼んでいる

    CLI でないモジュールは確かめない。
    """
    tree = ast.parse(source)
    guards = [node for node in tree.body if _is_main_guard(node)]
    if not guards:
        return []

    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    violations: list[str] = []

    main = functions.get("main")
    if main is None:
        return ["main がありません"]
    if not _takes_optional_argv(main):
        violations.append("main の最初の引数が、既定値 None の argv ではありません")

    # 関数の外（モジュール直下・クラス）で作る parser も漏らさないよう、最上位の文をすべて調べる
    parser_owners = [
        statement.name if isinstance(statement, ast.FunctionDef) else "関数の外の文"
        for statement in tree.body
        if _creates_parser(statement)
    ]
    violations.extend(
        f"{owner} が ArgumentParser を作っています（{' か '.join(PARSER_FUNCTIONS)} に置く）"
        for owner in parser_owners
        if owner not in PARSER_FUNCTIONS
    )
    if parser_owners:
        parse_arguments = functions.get("parse_arguments")
        if parse_arguments is None:
            violations.append("parse_arguments がありません")
        elif not _takes_optional_argv(parse_arguments):
            violations.append("parse_arguments の最初の引数が、既定値 None の argv ではありません")
        if not _passes_argv(main, functions):
            violations.append("main が argv を parse_arguments に渡していません")

    if main.returns is not None and ast.unparse(main.returns) == "int":
        if not _raises_system_exit_of_main(guards[0]):
            violations.append("main が int を返すのに、raise SystemExit(main()) で呼んでいません")
    return violations


def test_cli_scripts_follow_template() -> None:
    """`src/`・`scripts/` の CLI スクリプトが、雛形の形（main(argv)・parse_arguments）である。"""
    violations = [
        f"{path.relative_to(PROJECT_ROOT).as_posix()}: {message}"
        for root in CLI_ROOTS
        for path in _python_files(root)
        for message in find_cli_shape_violations(path.read_text(encoding="utf-8-sig"))
    ]

    assert not violations, "CLI の形が雛形と違います:\n" + "\n".join(violations)


_TEMPLATE_CLI = """
import argparse


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_arguments(argv)


if __name__ == "__main__":
    main()
"""


_RUN_FUNCTION = """def run(argv: list[str] | None = None) -> argparse.Namespace:
    return parse_arguments(argv)


"""


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        # 雛形どおり
        (_TEMPLATE_CLI, []),
        # CLI でないモジュールは対象外
        ("def main():\n    pass\n", []),
        ('if __name__ != "__main__":\n    pass\n', []),
        # 引数を持たない CLI は、argv を受け取るだけでよい
        ('def main(argv=None):\n    pass\n\nif __name__ == "__main__":\n    main()\n', []),
        # argv を受け取る同じモジュールの関数を経由して渡してもよい
        (
            _TEMPLATE_CLI.replace("def main(", _RUN_FUNCTION + "def main(").replace(
                "args = parse_arguments(argv)", "args = run(argv)"
            ),
            [],
        ),
        # 解釈と別に parser を組み立てる関数があってもよい
        (
            _TEMPLATE_CLI.replace(
                "parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:",
                "build_argument_parser() -> argparse.ArgumentParser:",
            ).replace(
                "    return parser.parse_args(argv)\n",
                "    return parser\n\n\ndef parse_arguments(argv: list[str] | None = None):\n"
                "    return build_argument_parser().parse_args(argv)\n",
            ),
            [],
        ),
        # 終了コードを返す main を SystemExit で呼ぶ
        (
            _TEMPLATE_CLI.replace("-> None:\n    args", "-> int:\n    args").replace(
                "    main()\n", "    raise SystemExit(main())\n"
            ),
            [],
        ),
    ],
)
def test_template_shaped_cli_is_accepted(source: str, expected: list[str]) -> None:
    """雛形の形の CLI と、CLI でないモジュールを違反としない。"""
    assert find_cli_shape_violations(source) == expected


@pytest.mark.parametrize(
    ("source", "keyword"),
    [
        # main が argv を受け取らない
        (
            _TEMPLATE_CLI.replace("def main(argv: list[str] | None = None)", "def main()"),
            "main の最初",
        ),
        # argv の既定値が None でない
        (
            _TEMPLATE_CLI.replace("main(argv: list[str] | None = None)", "main(argv: list[str])"),
            "main の最初",
        ),
        # 引数が argv という名前でない
        (
            _TEMPLATE_CLI.replace(
                "main(argv: list[str] | None = None)", "main(args: list[str] | None = None)"
            ),
            "main の最初",
        ),
        # main がない
        ('def run():\n    pass\n\nif __name__ == "__main__":\n    run()\n', "main がありません"),
        # main の中で parser を作る
        (
            _TEMPLATE_CLI.replace(
                "    args = parse_arguments(argv)\n",
                "    parser = argparse.ArgumentParser()\n    args = parser.parse_args(argv)\n",
            ),
            "main が ArgumentParser",
        ),
        # parse_arguments が argv を受け取らない
        (
            _TEMPLATE_CLI.replace(
                "def parse_arguments(argv: list[str] | None = None)", "def parse_arguments()"
            ),
            "parse_arguments の最初",
        ),
        # 解釈の関数の名前が違う
        (_TEMPLATE_CLI.replace("parse_arguments", "parse_args"), "parse_args が ArgumentParser"),
        # main が argv を渡していない
        (
            _TEMPLATE_CLI.replace("parse_arguments(argv)\n\n", "parse_arguments()\n\n", 1),
            "argv を parse_arguments に渡していません",
        ),
        # argv を parse_arguments ではなく、無関係な呼び出しに渡している
        (
            _TEMPLATE_CLI.replace(
                "args = parse_arguments(argv)", "args = parse_arguments()\n    print(argv)"
            ),
            "argv を parse_arguments",
        ),
        # argv を受け取らない同じモジュールの関数に渡している
        (
            _TEMPLATE_CLI.replace(
                "def main(", "def run(values):\n    return parse_arguments()\n\n\ndef main("
            ).replace("args = parse_arguments(argv)", "args = run(argv)"),
            "argv を parse_arguments",
        ),
        # int を返す main を SystemExit で呼んでいない
        (_TEMPLATE_CLI.replace("-> None:\n    args", "-> int:\n    args"), "SystemExit"),
        # SystemExit が else 側にしかない
        (
            _TEMPLATE_CLI.replace("-> None:\n    args", "-> int:\n    args").replace(
                "    main()\n", "    main()\nelse:\n    raise SystemExit(main())\n"
            ),
            "SystemExit",
        ),
        # parser をモジュール直下で作る
        (
            _TEMPLATE_CLI.replace("    parser = argparse.ArgumentParser()\n", "").replace(
                "def parse_arguments(",
                "parser = argparse.ArgumentParser()\n\n\ndef parse_arguments(",
            ),
            "関数の外の文 が ArgumentParser",
        ),
    ],
)
def test_cli_shape_violation_is_detected(source: str, keyword: str) -> None:
    """雛形から外れた CLI を検出する。"""
    messages = find_cli_shape_violations(source)
    assert any(keyword in message for message in messages), messages
