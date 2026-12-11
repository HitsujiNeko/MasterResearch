"""src/common/jrc_gsw_bands.py（JRC Global Surface Water のバンド定義）のテスト。"""

from __future__ import annotations

from src.common.jrc_gsw_bands import BAND_DEFINITIONS


def test_band_names_keep_output_order() -> None:
    """出力 GeoTIFF のバンド番号に対応するため、並びを固定する。"""
    names = [band.name for band in BAND_DEFINITIONS]

    assert names == ["occurrence", "yearly_water_class", "monthly_water"]


def test_only_classification_bands_have_class_labels() -> None:
    """連続量の Occurrence はクラス値を持たず、分類バンドは水域のラベルを持つ。"""
    labels = {band.name: band.class_labels for band in BAND_DEFINITIONS}

    assert labels["occurrence"] == {}
    assert labels["yearly_water_class"] == {1: "非水域", 2: "季節水域", 3: "恒常水域"}
    assert labels["monthly_water"] == {1: "非水域", 2: "水域"}
