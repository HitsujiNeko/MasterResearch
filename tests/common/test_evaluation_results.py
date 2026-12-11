"""`evaluation_results` のテスト。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.common.evaluation_results import (
    validate_same_evaluation,
)
from tests.helpers_evaluation_results import _write_result


class TestValidateSameEvaluation:
    """validate_same_evaluation のテスト。"""

    def test_rejects_different_random_state(self, tmp_path: Path) -> None:
        """乱数シードが違えば（ランダム分割の train/test が揃わない）停止する。"""
        satellite = json.loads(
            _write_result(tmp_path, "satellite_only", 0.0).read_text(encoding="utf-8")
        )
        limited = json.loads(
            _write_result(tmp_path, "limited", 0.0, random_state=7).read_text(encoding="utf-8")
        )

        with pytest.raises(ValueError, match="random_state"):
            validate_same_evaluation(satellite, limited)

    def test_rejects_different_rf_trees(self, tmp_path: Path) -> None:
        """決定木本数が違えば（モデルの大きさの違いが差に混ざる）停止する。"""
        satellite = json.loads(
            _write_result(tmp_path, "satellite_only", 0.0).read_text(encoding="utf-8")
        )
        limited = json.loads(
            _write_result(tmp_path, "limited", 0.0, rf_trees=100).read_text(encoding="utf-8")
        )

        with pytest.raises(ValueError, match="rf_trees"):
            validate_same_evaluation(satellite, limited)
