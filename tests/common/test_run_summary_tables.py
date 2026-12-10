"""`run_summary_tables` のテスト。"""

from __future__ import annotations

import pandas as pd
import pytest

from src.common.run_summary_tables import (
    rank_shap,
    to_records,
)


def test_rank_shap_share_and_ties() -> None:
    """割合は合計に対する比で、同値の変数は小さい方の順位にそろう。"""
    ranked = rank_shap({"A": 1.0, "B": 3.0, "C": 1.0, "D": 0.0})
    by_feature = ranked.set_index("feature")
    assert by_feature.loc["B", "shap_rank"] == 1
    assert by_feature.loc["A", "shap_rank"] == 2
    assert by_feature.loc["C", "shap_rank"] == 2
    assert by_feature.loc["D", "shap_rank"] == 4
    assert by_feature["shap_share"].sum() == pytest.approx(1.0)
    assert by_feature.loc["B", "shap_share"] == pytest.approx(0.6)
    assert ranked["feature"].tolist() == ["B", "A", "C", "D"]


@pytest.mark.parametrize("values", [{}, {"A": -1.0, "B": 2.0}, {"A": 0.0}])
def test_rank_shap_rejects_invalid_values(values: dict[str, float]) -> None:
    """変数が無い・負の値・合計0の場合は割合を求められないため例外にする。"""
    with pytest.raises(ValueError):
        rank_shap(values)


def test_to_records_replaces_nan_with_none() -> None:
    """欠損は JSON に書けるよう None に置き換える。"""
    frame = pd.DataFrame({"a": [1.0, float("nan")], "b": ["x", "y"]})
    assert to_records(frame) == [{"a": 1.0, "b": "x"}, {"a": None, "b": "y"}]
