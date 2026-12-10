"""`gee_indices` のテスト。"""

from __future__ import annotations

from src.common import gee_indices


def test_definitions_fix_band_pairs() -> None:
    """各指標のバンドの組（A, B）が定義式どおりである。"""
    assert gee_indices.NORMALIZED_DIFFERENCE_DEFINITIONS == {
        "NDVI": ("SR_B5", "SR_B4"),
        "NDBI": ("SR_B6", "SR_B5"),
        "NDWI": ("SR_B3", "SR_B5"),
        "MNDWI": ("SR_B3", "SR_B6"),
    }


def test_definitions_use_only_scaled_optical_bands() -> None:
    """定義表のバンドはすべてスケーリング対象の光学バンド（SR_B3〜SR_B6）に含まれる。"""
    scaled_bands = {"SR_B3", "SR_B4", "SR_B5", "SR_B6"}
    used_bands = {
        band for pair in gee_indices.NORMALIZED_DIFFERENCE_DEFINITIONS.values() for band in pair
    }

    assert used_bands <= scaled_bands


def test_target_band_names_keep_existing_order_and_append_mndwi() -> None:
    """既存3指標の順序を保ったまま、MNDWI が末尾に加わる。"""
    assert gee_indices.get_target_band_names() == ["NDVI", "NDBI", "NDWI", "MNDWI"]


def test_target_band_names_returns_copy() -> None:
    """戻り値を変更しても定数側に影響しない。"""
    band_names = gee_indices.get_target_band_names()
    band_names.append("DUMMY")

    assert gee_indices.BASE_INDEX_BANDS == ["NDVI", "NDBI", "NDWI", "MNDWI"]
