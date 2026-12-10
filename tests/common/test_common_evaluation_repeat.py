"""src/common/common_evaluation_repeat.py のテスト。"""

from __future__ import annotations

import pandas as pd
import pytest

from src.common import rq3_limited
from src.common.common_evaluation_repeat import (
    prepare_limited_sample,
    resolve_limited_feature_columns,
    resolve_output_suffix,
    summarize_seed_differences,
)
from tests.analysis.test_build_common_evaluation_set import (
    _limited_dataframe,
    _satellite_only_dataframe,
)
from tests.helpers_common_evaluation_repeat import _fold_frame


class TestHelpers:
    """補助関数のテスト。"""

    def test_limited_features_follow_adopted_configuration(self) -> None:
        """Limited の投入列は分析スクリプトの既定（採用構成）と同じ。"""
        from src.analysis import analysis_rq3_limited as limited

        defaults = limited.parse_arguments([])
        assert resolve_limited_feature_columns() == rq3_limited.resolve_feature_columns(
            defaults.variable_set,
            defaults.population_source,
            defaults.building_height,
            defaults.water_index,
        )

    def test_prepare_limited_sample_drops_constant_columns(self) -> None:
        """分散0の列は Limited の関数で除外し、除外した列を返す。"""
        sample = _limited_dataframe(_satellite_only_dataframe())
        sample["LULC_BARE_COV"] = 0.0
        columns = resolve_limited_feature_columns()

        _, kept, dropped = prepare_limited_sample(sample, columns)

        if "LULC_BARE_COV" in columns:
            assert "LULC_BARE_COV" in dropped
        assert set(kept) | set(dropped) == set(columns)

    def test_output_suffix_is_based_on_value_not_default(self) -> None:
        """接尾辞は `none` という値のときだけ付けず、他の構成には付ける。対応外は拒否する。"""
        assert resolve_output_suffix("none") == ""
        assert resolve_output_suffix("ndwi") == "_wi_ndwi"
        assert resolve_output_suffix("pc1") == "_wi_pc1"
        with pytest.raises(ValueError, match="対応していない水指数"):
            resolve_output_suffix("ndmi")

    def test_limited_features_follow_selected_water_index(self) -> None:
        """水指数の構成を指定すると、分析スクリプトの同じ構成と同じ投入列になる。"""
        from src.analysis import analysis_rq3_limited as limited

        defaults = limited.parse_arguments([])
        for mode in rq3_limited.WATER_INDEX_MODES:
            assert resolve_limited_feature_columns(mode) == rq3_limited.resolve_feature_columns(
                defaults.variable_set,
                defaults.population_source,
                defaults.building_height,
                mode,
            )
        assert "NDWI" in resolve_limited_feature_columns("ndwi")
        assert "NDWI" not in resolve_limited_feature_columns("none")

    def test_prepare_limited_sample_adds_pc1_for_pc1_water_index(self) -> None:
        """水指数が `pc1` のときは、分析スクリプトと同じく合成列を作って投入する。"""
        sample = _limited_dataframe(_satellite_only_dataframe())
        columns = resolve_limited_feature_columns("pc1")

        prepared, kept, _ = prepare_limited_sample(sample, columns, "pc1")

        assert "VEG_WATER_PC1" in prepared.columns
        assert "VEG_WATER_PC1" in kept


class TestSummaries:
    """シード間の集計のテスト。"""

    def test_seed_differences_report_percentiles(self) -> None:
        """シードごとの差（fold 平均）の平均・sd・2.5/97.5 パーセンタイルを出す。"""
        differences = pd.concat(
            [_fold_frame(offset).assign(seed=seed) for seed, offset in ((1, 0.0), (2, 0.1))],
            ignore_index=True,
        )

        summary = summarize_seed_differences(differences)

        assert set(summary["rf_r2"]) == {"mean", "sd", "p2.5", "p97.5"}
        assert summary["rf_r2"]["mean"] == pytest.approx(0.6)
