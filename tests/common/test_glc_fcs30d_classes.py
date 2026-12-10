"""`glc_fcs30d_classes` のテスト。"""

from __future__ import annotations

import numpy as np
import pytest

from src.common import glc_fcs30d_classes
from src.common.raster_classes import build_class_distribution


class TestClassScheme:
    """GLC_FCS30D のクラス体系の定数（CLASS_LABELS・FILLED_VALUES）のテスト。

    集計ロジック自体は `tests/common/test_raster_classes.py` で検証する。
    """

    def test_treats_filled_values_as_invalid(self) -> None:
        """Filled value（0・250）を有効画素から除外して集計する。"""
        array = np.array([[190, 190, 210], [10, 0, 250]], dtype=np.uint8)

        result = build_class_distribution(
            array, glc_fcs30d_classes.CLASS_LABELS, filled_values=glc_fcs30d_classes.FILLED_VALUES
        )

        assert result["filled_pixels"] == 2
        assert result["valid_pixels"] == 4
        assert result["valid_pixel_ratio"] == pytest.approx(4 / 6)

    def test_labels_impervious_surfaces(self) -> None:
        """不透水面（190）のラベルが分類体系どおりである。"""
        assert glc_fcs30d_classes.CLASS_LABELS[190] == "Impervious surfaces"

    def test_reports_unknown_class_values(self) -> None:
        """分類体系にないクラス値は unknown_class_values に記録する。"""
        array = np.array([[190, 99]], dtype=np.uint8)

        result = build_class_distribution(
            array, glc_fcs30d_classes.CLASS_LABELS, filled_values=glc_fcs30d_classes.FILLED_VALUES
        )

        assert result["unknown_class_values"] == [99]
        assert any(entry["label"] == "Unknown" for entry in result["classes"])
