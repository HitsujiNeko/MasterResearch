"""src/common/console.py（標準出力・標準エラーの文字コードの切り替え）のテスト。"""

from __future__ import annotations

import io
import sys
from typing import Any

import pytest

from src.common.console import force_utf8_output


class _RecordingStream:
    """reconfigure に渡された引数を記録するダミーストリーム。"""

    def __init__(self) -> None:
        """記録用のリストを用意する。"""
        self.calls: list[dict[str, Any]] = []

    def reconfigure(self, **kwargs: Any) -> None:
        """渡されたキーワード引数を記録する。"""
        self.calls.append(kwargs)


class _RaisingReconfigure:
    """reconfigure が例外を投げるダミーストリーム。"""

    def reconfigure(self, *args: Any, **kwargs: Any) -> None:
        """切り替えられない状態を模して ValueError を送出する。"""
        raise ValueError("reconfigure unsupported")


def test_force_utf8_output_reconfigures_both_streams(monkeypatch: pytest.MonkeyPatch) -> None:
    """標準出力・標準エラーの両方を UTF-8 に切り替える。"""
    stdout = _RecordingStream()
    stderr = _RecordingStream()
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    force_utf8_output()

    assert stdout.calls == [{"encoding": "utf-8"}]
    assert stderr.calls == [{"encoding": "utf-8"}]


def test_force_utf8_output_swallows_stream_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    """切り替えに失敗するストリームや reconfigure の無いストリームでも例外を送出しない。"""
    monkeypatch.setattr(sys, "stdout", _RaisingReconfigure())
    monkeypatch.setattr(sys, "stderr", io.StringIO())

    force_utf8_output()  # 例外を送出しないこと
