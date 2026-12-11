"""`run_comparison` のテスト。"""

from __future__ import annotations

import pytest

from src.common import run_comparison


def test_rank_features_by_abs_and_ties() -> None:
    """標準化係数は絶対値で順位を付け、同値は特徴量名の順にする。"""
    values = {"NDVI": -0.6, "NDBI": 0.5, "ELEV": 0.5}

    assert run_comparison.rank_features(values, by_abs=True) == {"NDVI": 1, "ELEV": 2, "NDBI": 3}
    assert run_comparison.rank_features(values, by_abs=False) == {"ELEV": 1, "NDBI": 2, "NDVI": 3}


def test_compare_importance_reports_rank_changes() -> None:
    """寄与の差・順位の変化・上位の一致を求める。"""
    baseline = {"NDBI": 1.0, "NDVI": 0.5, "ELEV": 0.3, "POP": 0.1}
    variant = {"NDBI": 0.9, "NDVI": 0.2, "ELEV": 0.4, "POP": 0.1}

    table, summary = run_comparison.compare_importance(baseline, variant, by_abs=False, top_k=2)

    ndvi = table.set_index("feature").loc["NDVI"]
    assert ndvi["difference"] == pytest.approx(-0.3)
    assert ndvi["rank_change"] == 1
    assert summary["baseline_top"] == ["NDBI", "NDVI"]
    assert summary["variant_top"] == ["NDBI", "ELEV"]
    assert summary["top_same_set"] is False
    assert summary["spearman_rank_correlation"] == pytest.approx(0.8)


def test_compare_importance_rejects_different_features() -> None:
    """特徴量の集合が違うランどうしは比べない。"""
    with pytest.raises(ValueError, match="特徴量"):
        run_comparison.compare_importance({"NDVI": 1.0}, {"NDBI": 1.0}, by_abs=False)
