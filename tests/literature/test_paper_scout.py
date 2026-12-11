"""paper_scout.py（文献候補探索の CLI）のテスト。

探索本体（``scout``）は monkeypatch で差し替え、ネットワークにアクセスしない。
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from src.literature import paper_scout
from tests.helpers import log_messages


def test_main_warns_unresolved_seeds(
    monkeypatch: pytest.MonkeyPatch,
    csv_path: Path,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """解決できなかった起点は、見出しと起点を警告ログに出し、標準出力の結果に混ぜない。"""
    monkeypatch.setattr(paper_scout, "force_utf8_output", lambda: None)
    monkeypatch.setattr(paper_scout, "scout", lambda **kwargs: ([], ["S2: DOI がありません"]))

    assert paper_scout.main(["--csv", str(csv_path)]) == 0

    warnings = log_messages(caplog, logging.WARNING)
    assert "【解決できなかった起点】" in warnings
    assert "S2: DOI がありません" in warnings
    assert "S2: DOI がありません" not in capsys.readouterr().out
