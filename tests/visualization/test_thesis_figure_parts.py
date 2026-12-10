"""`thesis_figure_parts` のテスト。"""

from __future__ import annotations

import json

import pytest

from src.common.config import PROJECT_ROOT
from src.visualization.thesis_figure_parts import (
    FEATURE_LABELS,
    feature_label,
)

pytestmark = pytest.mark.filterwarnings("ignore:Glyph .* missing from font")


REPRODUCIBILITY_TARGETS = PROJECT_ROOT / "scripts" / "reproducibility_targets.json"


class TestFeatureLabel:
    """変数名の対応表を検証する。"""

    def test_returns_japanese_label(self) -> None:
        """列名を論文での呼び方に変える。"""
        assert feature_label("LULC_BUILT_COV") == "市街地の面積率"

    def test_rejects_unknown_column(self) -> None:
        """対応表に無い列名は例外にする（列名のまま図に残さないため）。"""
        with pytest.raises(KeyError, match="対応表に無い"):
            feature_label("UNKNOWN_COLUMN")

    def test_covers_all_adopted_features(self) -> None:
        """採用構成の保存済み結果に投入した全変数が対応表にある。"""
        targets = json.loads(REPRODUCIBILITY_TARGETS.read_text(encoding="utf-8"))["targets"]
        paths = [PROJECT_ROOT / target["reference_results"] for target in targets]
        existing = [path for path in paths if path.is_file()]
        if not existing:
            pytest.skip("採用構成の保存済み結果が無い環境のため確かめられない")
        features = {
            feature
            for path in existing
            for feature in json.loads(path.read_text(encoding="utf-8"))["features"]
        }
        assert features <= set(FEATURE_LABELS)
