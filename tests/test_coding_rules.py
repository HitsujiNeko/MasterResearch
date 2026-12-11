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
