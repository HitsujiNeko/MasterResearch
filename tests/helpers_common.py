"""標準ライブラリと pytest だけで動く、テスト共通のヘルパー。

`tests/helpers.py` は geopandas・rasterio 等の研究の依存を import するため、それらが
入っていない環境ではヘルパーを 1 つ使うだけのテストも収集できない。標準ライブラリだけで
動く検査（危険操作ガード・変更区分の判定・文書チェック）のテストが軽い環境でも動くよう、
依存のないヘルパーをここに分けて置く。`tests/helpers.py` からも同じ名前で使える。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest


def load_script_module(path: Path, name: str) -> ModuleType:
    """パッケージに属さないスクリプトをモジュールとして読み込む。

    `scripts/` や `.claude/hooks/` のスクリプトは `src` パッケージの外にあり、通常の
    `import` では読めないため、ファイルパスから読み込む。`sys.modules` に登録するのは、
    スクリプト内の `dataclass` などが自身のモジュールを名前で引けるようにするため。

    Args:
        path: スクリプトのパス。
        name: 登録するモジュール名。

    Returns:
        読み込んだモジュール。
    """
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def log_messages(caplog: pytest.LogCaptureFixture, level: int) -> str:
    """取り込んだログのうち、指定したレベルの本文を改行でつないで返す。

    文面だけを調べると、警告・エラーが INFO に下がっても気付けないために使う。
    """
    return "\n".join(r.getMessage() for r in caplog.records if r.levelno == level)
