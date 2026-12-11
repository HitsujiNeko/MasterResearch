"""`esri_lulc_classes` のテスト。"""

from __future__ import annotations

import numpy as np

from src.common import esri_lulc_classes
from src.common.raster_classes import build_class_distribution


class TestClassScheme:
    """Esri 9クラス体系の定数（CLASS_LABELS・FILLED_VALUES）のテスト。

    集計ロジック自体は `tests/common/test_raster_classes.py` で検証する。
    """

    def test_treats_nodata_and_clouds_as_filled(self) -> None:
        """No Data(0)・Clouds(10) は無効値として扱う。"""
        array = np.array([[1, 0], [10, 7]], dtype=np.uint8)

        result = build_class_distribution(
            array, esri_lulc_classes.CLASS_LABELS, filled_values=esri_lulc_classes.FILLED_VALUES
        )

        assert result["filled_pixels"] == 2
        assert result["valid_pixels"] == 2
        assert {entry["value"] for entry in result["classes"]} == {1, 7}

    def test_labels_cover_the_nine_class_scheme(self) -> None:
        """9クラス（1〜11、3・6 は欠番）に No Data(0) を加えたラベルを持つ。"""
        assert set(esri_lulc_classes.CLASS_LABELS) == {0, 1, 2, 4, 5, 7, 8, 9, 10, 11}
        assert esri_lulc_classes.CLASS_LABELS[7] == "Built area"

    def test_reports_values_outside_class_scheme(self) -> None:
        """9クラス体系に無い値は unknown_class_values として報告する。"""
        array = np.array([[7, 200]], dtype=np.uint8)

        result = build_class_distribution(
            array, esri_lulc_classes.CLASS_LABELS, filled_values=esri_lulc_classes.FILLED_VALUES
        )

        assert result["unknown_class_values"] == [200]
