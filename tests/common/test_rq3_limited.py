"""`rq3_limited` のテスト。"""

from __future__ import annotations

import json
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sklearn.decomposition import PCA
from sklearn.preprocessing import StandardScaler

from src.analysis.analysis_rq3_limited import (
    VEGETATION_COVERAGE_COLUMNS,
    resolve_filter_dropout_column_groups,
)
from src.common.analysis_dataset import (
    ANALYSIS_AREA_ROI,
    ANALYSIS_AREA_SURVEY,
    DEFAULT_REQUIRED_MASK_COLUMNS,
    IN_ANALYSIS_AREA_SURVEY_COLUMN,
)
from src.common.regression_models import fit_linear_regression
from src.common.rq3_limited import (
    ALL_CANDIDATE_FEATURE_COLUMNS,
    BASE_FEATURE_COLUMNS,
    BUILD_COVERAGE_COLUMN,
    BUILD_DENSITY_COLUMN,
    BUILD_EXISTS_COLUMN,
    BUILDING_EXISTENCE_MODES,
    BUILDING_FOOTPRINT_FEATURE_COLUMNS,
    BUILDING_HEIGHT_COLUMNS,
    BUILDING_HEIGHT_FILLED_COLUMN,
    BUILDING_HEIGHT_MAX_COLUMN,
    BUILDING_HEIGHT_MEAN_COLUMN,
    BUILDING_HEIGHT_MODES,
    BUILDING_HEIGHT_PC1_COLUMN,
    BUILT_UP_INDEX_COLUMN,
    DEFAULT_BUILDING_HEIGHT_MODE,
    DEFAULT_POPULATION_SOURCES,
    DEFAULT_WATER_INDEX_MODE,
    LULC_FEATURE_COLUMNS,
    LULC_REFERENCE_COLUMN,
    MNDWI_COLUMN,
    NDWI_COLUMN,
    NIGHTLIGHT_FEATURE_COLUMNS,
    OTHER_BASE_FEATURE_COLUMNS,
    POPULATION_SOURCE_MASK_COLUMNS,
    POPULATION_SOURCE_NONE,
    SPECTRAL_FEATURE_COLUMNS,
    SPECTRAL_FILTER_COLUMNS,
    VALID_GIS_MASK_COLUMN,
    VALID_NTL_MASK_COLUMN,
    VEGETATION_INDEX_COLUMN,
    VEGETATION_WATER_PC1_COLUMN,
    WATER_INDEX_MODES,
    add_building_height_pc1,
    add_standardized_pc1,
    add_vegetation_water_pc1,
    build_valid_population,
    compute_building_existence,
    drop_constant_features,
    fill_missing_building_heights,
    load_scenario_dataset,
    resolve_auxiliary_mask_columns,
    resolve_building_height_columns,
    resolve_feature_columns,
    resolve_filter_columns,
    resolve_output_stem,
    resolve_required_mask_columns,
    resolve_spectral_columns,
    select_building_existence_stratum,
    summarize_building_existence,
    validate_building_existence_matches_fill,
)
from tests.helpers_rq3_limited import DEFAULT_FILTER_COLUMNS, _quality_dataframe


class TestResolveOutputStem:
    """resolve_output_stem のテスト。

    水指数の付与規則は `TestResolveOutputStemWaterIndex` で検証する。ここでは他の軸の
    規則を見るため、水指数は付与されない値（ndwi）に固定する。
    """

    _DATASET_PATH = Path("data/output/datasets/dataset_limited_20230707_032329_hanoi_30m.gpkg")

    def test_appends_variable_set(self) -> None:
        """変数セットは常に接頭辞へ付与し、構成の異なるランの出力を分ける。"""
        assert (
            resolve_output_stem(
                self._DATASET_PATH,
                "both",
                DEFAULT_POPULATION_SOURCES,
                require_valid_gis_mask=False,
                building_height_mode="both",
                water_index_mode="ndwi",
            )
            == "dataset_limited_20230707_032329_hanoi_30m_both"
        )
        assert (
            resolve_output_stem(
                self._DATASET_PATH,
                "coverage",
                DEFAULT_POPULATION_SOURCES,
                require_valid_gis_mask=False,
                building_height_mode="both",
                water_index_mode="ndwi",
            )
            == "dataset_limited_20230707_032329_hanoi_30m_coverage"
        )

    def test_omits_population_part_for_default_sources(self) -> None:
        """人口ソースが既定のままなら接頭辞に現れない
        （既存の出力名との差分を変数セットの追加だけに抑えるため）。
        """
        stem = resolve_output_stem(
            self._DATASET_PATH,
            "both",
            DEFAULT_POPULATION_SOURCES,
            require_valid_gis_mask=False,
        )

        assert "pop_" not in stem

    def test_appends_population_sources_when_changed(self) -> None:
        """既定から変えた人口ソースは指定順に接頭辞へ現れる。"""
        assert (
            resolve_output_stem(
                self._DATASET_PATH,
                "both",
                ["landscan2020", "landscan2023"],
                require_valid_gis_mask=False,
                building_height_mode="both",
                water_index_mode="ndwi",
            )
            == "dataset_limited_20230707_032329_hanoi_30m_both_pop_landscan2020_pop_landscan2023"
        )

    def test_sensitivity_analysis_appends_gismask_suffix_last(self) -> None:
        """感度分析（--require-valid-gis-mask）の印は末尾に付ける
        （感度分析の印を末尾に置く既存の規約を保つ）。
        """
        stem = resolve_output_stem(
            self._DATASET_PATH,
            "coverage",
            ["none"],
            require_valid_gis_mask=True,
            building_height_mode="both",
            water_index_mode="ndwi",
        )

        assert stem == "dataset_limited_20230707_032329_hanoi_30m_coverage_pop_none_gismask"
        assert stem.endswith("_gismask")

    def test_omits_building_height_part_for_both(self) -> None:
        """建物高さが both のランは接頭辞に現れない（既存の出力名を動かさないため）。"""
        stem = resolve_output_stem(
            self._DATASET_PATH,
            "both",
            DEFAULT_POPULATION_SOURCES,
            require_valid_gis_mask=False,
            building_height_mode="both",
            water_index_mode="ndwi",
        )

        assert stem == "dataset_limited_20230707_032329_hanoi_30m_both"
        assert "_bh_" not in stem

    def test_appends_building_height_part_between_variable_set_and_population(self) -> None:
        """建物高さパートは変数セットの後・人口の前に入る。"""
        stem = resolve_output_stem(
            self._DATASET_PATH,
            "both",
            ["landscan2020"],
            require_valid_gis_mask=True,
            building_height_mode="pc1",
            water_index_mode="ndwi",
        )

        assert stem == (
            "dataset_limited_20230707_032329_hanoi_30m_both_bh_pc1_pop_landscan2020_gismask"
        )
        assert stem.index("_bh_pc1") < stem.index("_pop_")
        assert stem.endswith("_gismask")

    @pytest.mark.parametrize("building_height_mode", ["mean", "max", "pc1"])
    def test_appends_building_height_part_for_non_both_modes(
        self, building_height_mode: str
    ) -> None:
        """both 以外の構成はいずれも接頭辞に現れ、構成ごとに別の出力名になる。"""
        stem = resolve_output_stem(
            self._DATASET_PATH,
            "both",
            DEFAULT_POPULATION_SOURCES,
            require_valid_gis_mask=False,
            building_height_mode=building_height_mode,
            water_index_mode="ndwi",
        )

        assert stem == (f"dataset_limited_20230707_032329_hanoi_30m_both_bh_{building_height_mode}")

    def test_building_height_part_is_decided_by_value_not_by_default(self) -> None:
        """省略の基準は既定値ではなく `both` という値である。

        既定基準で省略すると、既定を変えた瞬間に新しい既定の出力名が `_bh_` 無しの
        形へ移り、`both` で実行済みの既存ランの出力ファイルを上書きする。

        構成を明示指定した2ケースの比較で固定する。既定が `both` 以外である限り
        （`test_default_mode_is_not_the_omission_criterion` が固定）、省略基準を
        既定値へ書き換える実装ミスは `both` 側のアサーションで検出できる。
        """
        both_stem = resolve_output_stem(
            self._DATASET_PATH,
            "both",
            DEFAULT_POPULATION_SOURCES,
            require_valid_gis_mask=False,
            building_height_mode="both",
            water_index_mode="ndwi",
        )
        mean_stem = resolve_output_stem(
            self._DATASET_PATH,
            "both",
            DEFAULT_POPULATION_SOURCES,
            require_valid_gis_mask=False,
            building_height_mode="mean",
            water_index_mode="ndwi",
        )

        assert both_stem == "dataset_limited_20230707_032329_hanoi_30m_both"
        assert mean_stem == "dataset_limited_20230707_032329_hanoi_30m_both_bh_mean"
        assert both_stem != mean_stem

    def test_default_mode_is_not_the_omission_criterion(self) -> None:
        """既定値は省略基準（`both`）と一致しない。

        一致すると、既定で実行したランの出力名から `_bh_` が落ちて `both` の
        既存ランと衝突する。同時に、上のテストが「省略基準を既定値へ書き換える
        実装ミス」を検出できる前提でもある（既定と `both` が同じ値になると、
        誤った実装でも同じ出力名を返してしまい検出できない）。
        """
        assert DEFAULT_BUILDING_HEIGHT_MODE != "both"


class TestFillMissingBuildingHeights:
    """fill_missing_building_heights のテスト。"""

    def _dataframe(self) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "cell_id": [0, 1, 2, 3],
                BUILD_COVERAGE_COLUMN: [0.0, 0.0, 0.3, 0.5],
                BUILD_DENSITY_COLUMN: [0.0, 0.0, 5.0, 3.0],
                "BUILD_H_MEAN": [np.nan, np.nan, np.nan, 12.0],
                "BUILD_H_MAX": [np.nan, np.nan, np.nan, 18.0],
            }
        )

    def test_fills_zero_only_when_no_building_coverage_and_no_building_density(self) -> None:
        """BUILD_COV == 0 かつ BUILD_DEN == 0（建物が無い）かつ高さNULLの行のみ0で補完する。"""
        dataframe = self._dataframe()

        filled, fill_count = fill_missing_building_heights(dataframe)

        assert fill_count == 2  # cell_id 0, 1
        assert filled.loc[0, "BUILD_H_MEAN"] == 0.0
        assert filled.loc[0, "BUILD_H_MAX"] == 0.0
        assert filled.loc[1, "BUILD_H_MEAN"] == 0.0
        assert filled.loc[1, "BUILD_H_MAX"] == 0.0

    def test_does_not_fill_true_missing_values(self) -> None:
        """BUILD_COV > 0 なのに高さNULL（真の欠落）は補完せず残す。"""
        dataframe = self._dataframe()

        filled, _ = fill_missing_building_heights(dataframe)

        assert pd.isna(filled.loc[2, "BUILD_H_MEAN"])
        assert pd.isna(filled.loc[2, "BUILD_H_MAX"])

    def test_does_not_fill_when_coverage_is_zero_but_density_is_positive(self) -> None:
        """BUILD_COV == 0 でも BUILD_DEN > 0（建物の重心はある）なら補完しない
        （ローカルレビューで検出した回帰テスト。30mではBUILD_DEN>0のセルの14.0%が
        BUILD_COV==0になることが docs/01_planning/gis_data/gis_data_buildings.md
        「小さい建物の取りこぼし」で実測されており、BUILD_COV単独では小規模建物を
        「建物が無い」と誤判定する）。
        """
        dataframe = pd.DataFrame(
            {
                "cell_id": [0],
                BUILD_COVERAGE_COLUMN: [0.0],
                BUILD_DENSITY_COLUMN: [3.0],
                "BUILD_H_MEAN": [np.nan],
                "BUILD_H_MAX": [np.nan],
            }
        )

        filled, fill_count = fill_missing_building_heights(dataframe)

        assert fill_count == 0
        assert pd.isna(filled.loc[0, "BUILD_H_MEAN"])
        assert pd.isna(filled.loc[0, "BUILD_H_MAX"])

    def test_leaves_non_missing_values_untouched(self) -> None:
        """既に値がある行はそのまま維持される。"""
        dataframe = self._dataframe()

        filled, _ = fill_missing_building_heights(dataframe)

        assert filled.loc[3, "BUILD_H_MEAN"] == 12.0
        assert filled.loc[3, "BUILD_H_MAX"] == 18.0

    def test_raises_when_required_column_missing(self) -> None:
        """必要な列が欠けている場合はValueErrorになる。"""
        dataframe = self._dataframe().drop(columns=[BUILD_COVERAGE_COLUMN])

        with pytest.raises(ValueError, match=BUILD_COVERAGE_COLUMN):
            fill_missing_building_heights(dataframe)

    def test_does_not_fill_when_coverage_is_a_tiny_nonzero_value(self) -> None:
        """BUILD_COVがごく僅かでも非ゼロなら補完対象にしない（==0の完全一致比較を固定する境界テスト）。

        BUILD_COVはfine grid（0/1マスク）の平均であり、建物が1つも無いセルは
        演算を経ずに厳密な0.0になる（fill_missing_building_heightsのコメント参照）。
        そのため0近傍の非ゼロ値は「建物が1画素以上ある」ことを意味し、高さが
        NULLなら「真の欠落」として補完せず残すのが正しい。
        """
        dataframe = pd.DataFrame(
            {
                "cell_id": [0],
                BUILD_COVERAGE_COLUMN: [1e-6],
                BUILD_DENSITY_COLUMN: [0.0],
                "BUILD_H_MEAN": [np.nan],
                "BUILD_H_MAX": [np.nan],
            }
        )

        filled, fill_count = fill_missing_building_heights(dataframe)

        assert fill_count == 0
        assert pd.isna(filled.loc[0, "BUILD_H_MEAN"])
        assert pd.isna(filled.loc[0, "BUILD_H_MAX"])


class TestResolveBuildingHeightColumns:
    """resolve_building_height_columns のテスト。"""

    def test_both_returns_the_two_source_columns(self) -> None:
        """both は BUILD_H_MEAN・BUILD_H_MAX を順序どおり2列とも返す。"""
        assert resolve_building_height_columns("both") == [
            BUILDING_HEIGHT_MEAN_COLUMN,
            BUILDING_HEIGHT_MAX_COLUMN,
        ]

    def test_mean_and_max_return_a_single_column(self) -> None:
        """mean / max はそれぞれ1列だけを返す（高さブロックの共線性を断つ構成）。"""
        assert resolve_building_height_columns("mean") == [BUILDING_HEIGHT_MEAN_COLUMN]
        assert resolve_building_height_columns("max") == [BUILDING_HEIGHT_MAX_COLUMN]

    def test_pc1_returns_the_synthesized_column(self) -> None:
        """pc1 は入力データセットに無い合成列を返す（add_building_height_pc1 が作る）。"""
        assert resolve_building_height_columns("pc1") == [BUILDING_HEIGHT_PC1_COLUMN]
        assert BUILDING_HEIGHT_PC1_COLUMN not in ALL_CANDIDATE_FEATURE_COLUMNS

    def test_every_mode_is_supported(self) -> None:
        """BUILDING_HEIGHT_MODES のすべてが解決でき、構成ごとに列が異なる。

        構成を増やしたときに、解決漏れ（例外）と列の重複（実質同じ構成が2つある
        状態）の両方を検出する。
        """
        resolved = {mode: resolve_building_height_columns(mode) for mode in BUILDING_HEIGHT_MODES}

        assert all(columns for columns in resolved.values())
        assert len({tuple(columns) for columns in resolved.values()}) == len(BUILDING_HEIGHT_MODES)

    def test_raises_for_unsupported_mode(self) -> None:
        """対応外の建物高さ構成は原因の分かる例外にする。"""
        with pytest.raises(ValueError, match="対応していない建物高さ構成"):
            resolve_building_height_columns("median")


class TestDropConstantFeatures:
    """drop_constant_features のテスト。"""

    def test_drops_only_zero_variance_columns(self) -> None:
        """分散0の列だけを除外し、他の列は順序を保って残す。"""
        dataframe = pd.DataFrame(
            {
                "varying": [1.0, 2.0, 3.0],
                "constant": [0.0, 0.0, 0.0],
                "also_varying": [5.0, 4.0, 3.0],
            }
        )

        kept, dropped = drop_constant_features(dataframe, ["varying", "constant", "also_varying"])

        assert kept == ["varying", "also_varying"]
        assert dropped == ["constant"]

    def test_drops_all_zero_coverage_column(self) -> None:
        """ROIに1画素も存在しないクラスの被覆率（全セル0.0）を除外する。

        主ソースGLCのハノイROIでは裸地クラスの画素が0であり、LULC_BARE_COV が
        定数列になる。残すとVIFが inf になり、実体のある共線性と区別できなくなる。
        """
        dataframe = _quality_dataframe()
        dataframe["LULC_BARE_COV"] = 0.0

        kept, dropped = drop_constant_features(
            dataframe, resolve_feature_columns("coverage", DEFAULT_POPULATION_SOURCES)
        )

        assert dropped == ["LULC_BARE_COV"]
        assert "LULC_BARE_COV" not in kept


class TestResolveFilterColumns:
    """resolve_filter_columns のテスト。

    フィルタ列を投入列と一致させると、変数セットごとにフィルタ後の母数が変わり、
    「分光指数 vs 被覆率型のどちらが LST をよりよく説明するか」の比較が母数差の
    影響と混ざる。ここではその分離を固定する。
    """

    def test_excludes_population_and_nightlight(self) -> None:
        """人口・夜間光の列を含まない。

        両者は非NULL要求ではなく有効域品質列（`resolve_auxiliary_mask_columns`）で
        判定する方針にしたため（`resolve_filter_columns` のdocstring参照）、
        引数も取らず、どの人口ソースの列もフィルタ列に現れない。
        """
        filter_columns = set(resolve_filter_columns())

        population_density_columns = {
            "POP_DEN_WORLDPOP2020",
            "POP_DEN_LANDSCAN2020",
            "POP_DEN_LANDSCAN2023",
        }

        assert not filter_columns & set(POPULATION_SOURCE_MASK_COLUMNS.values())
        assert not filter_columns & population_density_columns
        assert not filter_columns & set(NIGHTLIGHT_FEATURE_COLUMNS)

    def test_is_a_superset_of_every_variable_set_excluding_auxiliary_columns(self) -> None:
        """フィルタ列は、人口・夜間光を除く各変数セットの投入列を包含する。

        人口・夜間光自体は `resolve_auxiliary_mask_columns` の対象であり、
        `resolve_feature_columns` の戻り値には含まれるがフィルタ列には現れない
        （`test_excludes_population_and_nightlight` 参照）ため、比較から除く。
        """
        filter_columns = set(resolve_filter_columns())
        auxiliary_columns = {"POP_DEN_WORLDPOP2020", *NIGHTLIGHT_FEATURE_COLUMNS}

        for variable_set in ("spectral", "coverage", "both"):
            feature_columns = set(resolve_feature_columns(variable_set, DEFAULT_POPULATION_SOURCES))
            assert (feature_columns - auxiliary_columns).issubset(filter_columns)

    def test_always_requires_spectral_columns(self) -> None:
        """分光指数は coverage 構成でも非NULLを要求する。

        `filter_valid_rows` は VALID_SATELLITE_MASK を独立の条件として課さず、
        分光指数の非NULL要求が包含することを前提にしている。投入列でフィルタすると
        coverage のときだけこの前提が崩れ、分光指数がすべてNULLのセル（雲マスク
        由来の欠測）が母集団へ混入する。
        """
        filter_columns = resolve_filter_columns()

        assert set(SPECTRAL_FEATURE_COLUMNS).issubset(set(filter_columns))

    def test_always_requires_both_building_height_columns(self) -> None:
        """投入する高さ列が1本でも、非NULL要求は2列とも課す。

        片方だけを要求すると、もう片方だけが欠測のセルが構成によって出入りし、
        建物高さ3構成の比較が母数差の影響と混ざる。
        """
        filter_columns = resolve_filter_columns()

        assert set(BUILDING_HEIGHT_COLUMNS).issubset(set(filter_columns))

    def test_is_a_superset_of_every_building_height_mode_excluding_auxiliary_columns(self) -> None:
        """フィルタ列は、人口・夜間光を除くどの建物高さ構成の投入列も包含する（合成列を除く）。"""
        filter_columns = set(resolve_filter_columns())
        auxiliary_columns = {"POP_DEN_WORLDPOP2020", *NIGHTLIGHT_FEATURE_COLUMNS}

        for mode in ("both", "mean", "max"):
            feature_columns = set(resolve_feature_columns("both", DEFAULT_POPULATION_SOURCES, mode))
            assert (feature_columns - auxiliary_columns).issubset(filter_columns)

    def test_never_requires_the_synthesized_pc1_column(self) -> None:
        """合成列 BUILD_H_PC1 は入力データセットに無いため、フィルタ列に含めない。

        含めると main() の「フィルタに必要な列がデータセットに存在しません」検証に
        必ず引っかかり、pc1 構成が実行不能になる。
        """
        filter_columns = resolve_filter_columns()

        assert BUILDING_HEIGHT_PC1_COLUMN not in filter_columns


class TestResolveAuxiliaryMaskColumns:
    """resolve_auxiliary_mask_columns のテスト。"""

    def test_requires_only_the_selected_population_versions(self) -> None:
        """人口は選択した版のみ要求する（投入しない版の欠測で母数を減らさない）。"""
        mask_columns = resolve_auxiliary_mask_columns(["worldpop2020"])

        assert POPULATION_SOURCE_MASK_COLUMNS["worldpop2020"] in mask_columns
        assert POPULATION_SOURCE_MASK_COLUMNS["landscan2020"] not in mask_columns
        assert POPULATION_SOURCE_MASK_COLUMNS["landscan2023"] not in mask_columns

    def test_always_requires_the_nightlight_mask(self) -> None:
        """夜間光の有効域品質列は人口ソースの選択に関わらず常に要求する。"""
        assert VALID_NTL_MASK_COLUMN in resolve_auxiliary_mask_columns(["worldpop2020"])
        assert VALID_NTL_MASK_COLUMN in resolve_auxiliary_mask_columns([POPULATION_SOURCE_NONE])

    def test_population_source_none_omits_every_population_mask(self) -> None:
        """--population-source noneのとき、人口の有効域品質列は1つも含めない。"""
        mask_columns = resolve_auxiliary_mask_columns([POPULATION_SOURCE_NONE])

        assert mask_columns == [VALID_NTL_MASK_COLUMN]

    def test_requires_multiple_selected_population_versions(self) -> None:
        """複数ソースを選択した場合、選んだ版すべての品質列を要求する。"""
        mask_columns = resolve_auxiliary_mask_columns(["worldpop2020", "landscan2020"])

        assert POPULATION_SOURCE_MASK_COLUMNS["worldpop2020"] in mask_columns
        assert POPULATION_SOURCE_MASK_COLUMNS["landscan2020"] in mask_columns
        assert POPULATION_SOURCE_MASK_COLUMNS["landscan2023"] not in mask_columns

    def test_rejects_unknown_population_source(self) -> None:
        """未知のデータソース識別子は resolve_population_columns と同じ例外になる。"""
        with pytest.raises(ValueError, match="未知の人口密度データソース"):
            resolve_auxiliary_mask_columns(["mystery"])


def _building_height_frame(n: int = 20_000, seed: int = 20230707) -> pd.DataFrame:
    """建物高さ2列と目的変数を持つ合成サンプル（主成分化のテスト用）。

    実データの分布に寄せて8割のセルを高さ0（建物が無いセル）にし、残りに
    ガンマ分布の高さを与える。BUILD_H_MAX には独立な上振れを足して相関を
    r ≈ 0.98 に落としてある。実データのラン5は r = +0.986 であり、r が低いほど
    固有値の差（1 - r）が小さく主成分の向きが不安定になるため、**実データより
    保守側**の設定になる。

    LST は他の2変数が主で、建物高さの寄与を小さく（係数0.02）してある。
    実データのRF重要度でも建物高さ2変数の合計は1%未満であり、高さブロックへの
    依存度を実データより高く設定すると fold 内 fit との差を過大に見積もるため。

    Args:
        n: 生成する行数。
        seed: 乱数シード。
    Returns:
        BUILD_H_MEAN / BUILD_H_MAX / OTHER_A / OTHER_B / LST を持つデータフレーム。
    """
    rng = np.random.default_rng(seed)
    has_building = rng.random(n) > 0.8
    base_height = rng.gamma(2.0, 3.0, size=n)
    mean_height = np.where(has_building, base_height, 0.0)
    max_height = np.where(
        has_building, base_height * 1.5 + np.abs(rng.normal(0.0, 3.5, size=n)), 0.0
    )
    other_a = rng.normal(0.0, 1.0, size=n)
    other_b = rng.normal(0.0, 1.0, size=n)
    return pd.DataFrame(
        {
            "BUILD_H_MEAN": mean_height,
            "BUILD_H_MAX": max_height,
            "OTHER_A": other_a,
            "OTHER_B": other_b,
            "LST": (
                30.0
                + 0.8 * other_a
                + 0.5 * other_b
                + 0.02 * mean_height
                + rng.normal(0.0, 1.0, size=n)
            ),
        }
    )


class TestAddBuildingHeightPc1:
    """add_building_height_pc1 のテスト。

    許容誤差つきで検証する。z空間の loadings は代数的には 1/√2 に決まるが、
    sklearn の PCA は SVD による数値計算であり厳密な等価にはならないため、
    厳密比較にすると必ず失敗する。
    """

    def test_loadings_are_equal_weights_for_positively_correlated_columns(self) -> None:
        """正相関の2変数では loadings が (1/√2, 1/√2) になる。

        標準化した2変数の相関行列 [[1, r], [r, 1]] の固有ベクトルは
        r > 0 のとき (1/√2, 1/√2)（固有値 1 + r）である。
        """
        frame = _building_height_frame()

        _, diagnostics = add_building_height_pc1(frame)

        assert diagnostics["source_correlation_pearson"] > 0
        expected = 1.0 / np.sqrt(2.0)
        assert diagnostics["loadings"][BUILDING_HEIGHT_MEAN_COLUMN] == pytest.approx(expected)
        assert diagnostics["loadings"][BUILDING_HEIGHT_MAX_COLUMN] == pytest.approx(expected)

    def test_explained_variance_ratio_matches_the_algebraic_value(self) -> None:
        """寄与率は (1 + r) / 2 になる（2変数の相関行列の固有値 1 + r を 2 で割った値）。"""
        frame = _building_height_frame()

        _, diagnostics = add_building_height_pc1(frame)

        correlation = diagnostics["source_correlation_pearson"]
        assert diagnostics["explained_variance_ratio"] == pytest.approx((1.0 + correlation) / 2.0)

    def test_sign_is_normalized_towards_the_mean_column(self) -> None:
        """符号は BUILD_H_MEAN への寄与が正になる向きへ揃える。

        揃えないと「PC1が大きいほど建物が低い」向きが偶発的に生じ、標準化係数・
        SHAP値の符号解釈が反転する。負相関のケースでも向きは MEAN 基準で決まる。
        """
        frame = _building_height_frame()
        negative = frame.copy()
        negative[BUILDING_HEIGHT_MAX_COLUMN] = -negative[BUILDING_HEIGHT_MAX_COLUMN]

        for target in (frame, negative):
            with_pc1, diagnostics = add_building_height_pc1(target)

            assert diagnostics["loadings"][BUILDING_HEIGHT_MEAN_COLUMN] > 0
            correlation = with_pc1[BUILDING_HEIGHT_PC1_COLUMN].corr(
                with_pc1[BUILDING_HEIGHT_MEAN_COLUMN]
            )
            assert correlation > 0

    def test_negative_correlation_flips_the_max_loading(self) -> None:
        """負相関では第1主成分が (1/√2, -1/√2) へ入れ替わる（無条件の恒等式ではない）。"""
        frame = _building_height_frame()
        frame[BUILDING_HEIGHT_MAX_COLUMN] = -frame[BUILDING_HEIGHT_MAX_COLUMN]

        _, diagnostics = add_building_height_pc1(frame)

        expected = 1.0 / np.sqrt(2.0)
        assert diagnostics["source_correlation_pearson"] < 0
        assert diagnostics["loadings"][BUILDING_HEIGHT_MEAN_COLUMN] == pytest.approx(expected)
        assert diagnostics["loadings"][BUILDING_HEIGHT_MAX_COLUMN] == pytest.approx(-expected)

    def test_does_not_modify_the_input_dataframe(self) -> None:
        """入力データフレームは変更せず、合成列を足した複製を返す。"""
        frame = _building_height_frame(n=100)
        original_columns = list(frame.columns)

        with_pc1, _ = add_building_height_pc1(frame)

        assert list(frame.columns) == original_columns
        assert BUILDING_HEIGHT_PC1_COLUMN not in frame.columns
        assert list(with_pc1.columns) == [*original_columns, BUILDING_HEIGHT_PC1_COLUMN]

    def test_records_the_fit_sample_size_and_standardization(self) -> None:
        """fit対象の行数・標準化統計を記録する（母集団ではなく分析サンプル上の値）。"""
        frame = _building_height_frame(n=500)

        _, diagnostics = add_building_height_pc1(frame)

        assert diagnostics["fit_row_count"] == 500
        assert diagnostics["column"] == BUILDING_HEIGHT_PC1_COLUMN
        assert diagnostics["source_columns"] == list(BUILDING_HEIGHT_COLUMNS)
        means = diagnostics["standardization"]["means"]
        scales = diagnostics["standardization"]["scales"]
        assert means[BUILDING_HEIGHT_MEAN_COLUMN] == pytest.approx(
            float(frame[BUILDING_HEIGHT_MEAN_COLUMN].mean())
        )
        assert scales[BUILDING_HEIGHT_MEAN_COLUMN] == pytest.approx(
            float(frame[BUILDING_HEIGHT_MEAN_COLUMN].std(ddof=0))
        )

    def test_degenerate_input_is_recorded_instead_of_breaking_the_json(self) -> None:
        """高さ2列が定数の場合、非有限値をNoneへ落として該当項目名を残す。

        標準化後が全て0になり寄与率・元2列の相関がNaNになる。そのまま残すと
        `save_summary`（allow_nan=False）がフル実行の**最終保存時**に落ち、
        モデル学習・SHAPをすべて終えた後で、どの値が原因かも分からない状態になる。
        """
        frame = pd.DataFrame(
            {
                BUILDING_HEIGHT_MEAN_COLUMN: [3.0] * 50,
                BUILDING_HEIGHT_MAX_COLUMN: [7.0] * 50,
            }
        )

        with warnings.catch_warnings():
            # 定数列どうしの相関は0除算になる（NaNとして受け取るのが意図した挙動）。
            warnings.simplefilter("ignore", RuntimeWarning)
            _, diagnostics = add_building_height_pc1(frame)

        assert diagnostics["non_finite_items"] == [
            "explained_variance_ratio",
            "source_correlation_pearson",
        ]
        assert diagnostics["explained_variance_ratio"] is None
        assert diagnostics["source_correlation_pearson"] is None
        # save_summary と同じ条件でJSONへ書き出せる（最終保存時に落ちない）。
        json.dumps(diagnostics, allow_nan=False, ensure_ascii=False)

    def test_finite_input_records_no_non_finite_items(self) -> None:
        """通常の入力では非有限の項目は記録されない。"""
        _, diagnostics = add_building_height_pc1(_building_height_frame(n=500))

        assert diagnostics["non_finite_items"] == []

    def test_raises_for_missing_columns(self) -> None:
        """建物高さ列が無い場合は原因の分かる例外にする。"""
        frame = _building_height_frame(n=10).drop(columns=[BUILDING_HEIGHT_MAX_COLUMN])

        with pytest.raises(ValueError, match=BUILDING_HEIGHT_MAX_COLUMN):
            add_building_height_pc1(frame)

    def test_raises_when_nulls_remain(self) -> None:
        """欠測が残った状態で呼ばれた場合は原因の分かる例外にする。

        補完・フィルタの前に呼ぶと欠測が残り、PCAが黙って例外を投げるか
        誤った統計量でfitされるため、呼び出し順の誤りをここで検出する。
        """
        frame = _building_height_frame(n=10)
        frame.loc[0, BUILDING_HEIGHT_MEAN_COLUMN] = np.nan

        with pytest.raises(ValueError, match="欠測が残っている"):
            add_building_height_pc1(frame)

    def test_whole_sample_fit_agrees_with_fold_internal_fit(self) -> None:
        """全体fitのPC1は、fold内fitのPC1と実質同じ結果を与える。

        全体fitが持ち込むfold依存は「高さ2列の標準偏差の比」だけであり、
        平均・尺度に由来するリークは fit_linear_regression の fold 内標準化が
        既に除いている。fold内fitを実装しない判断（共通モジュールへfold内変換の
        仕組みを持ち込むコストに見合わない）の根拠を、許容誤差つきで固定する。

        ランダムフォレストは対象にしない。RF自身の乱数シードによる決定係数の
        振れ幅（1e-03オーダー）の方が大きく、判定材料にならないため。
        """
        frame = _building_height_frame()
        rng = np.random.default_rng(seed=20230707)
        # 建物のあるセルを学習側へ多く寄せ、fold と全体で高さ分布をずらす
        # （標準偏差の比が変わる状況を作るため）。
        has_building = frame[BUILDING_HEIGHT_MEAN_COLUMN].to_numpy() > 0
        in_train = np.where(
            has_building, rng.random(len(frame)) < 0.9, rng.random(len(frame)) < 0.7
        )

        whole_fit, _ = add_building_height_pc1(frame)
        scaler = StandardScaler().fit(frame.loc[in_train, BUILDING_HEIGHT_COLUMNS])
        pca = PCA(n_components=1).fit(
            scaler.transform(frame.loc[in_train, BUILDING_HEIGHT_COLUMNS])
        )
        fold_scores = pca.transform(scaler.transform(frame[BUILDING_HEIGHT_COLUMNS]))[:, 0]
        if pca.components_[0][0] < 0:
            fold_scores = -fold_scores

        correlation = float(
            np.corrcoef(whole_fit[BUILDING_HEIGHT_PC1_COLUMN].to_numpy(), fold_scores)[0, 1]
        )
        assert correlation > 1.0 - 1e-6

        features = [BUILDING_HEIGHT_PC1_COLUMN, "OTHER_A", "OTHER_B"]

        def _r2(pc1_scores: np.ndarray) -> float:
            """指定したPC1列で線形回帰を学習し、テスト側の決定係数を返す。"""
            data = frame.copy()
            data[BUILDING_HEIGHT_PC1_COLUMN] = pc1_scores
            result, _, _ = fit_linear_regression(
                data.loc[in_train, features],
                data.loc[~in_train, features],
                data.loc[in_train, "LST"],
                data.loc[~in_train, "LST"],
            )
            return float(result["metrics"]["r2"])

        r2_difference = abs(
            _r2(whole_fit[BUILDING_HEIGHT_PC1_COLUMN].to_numpy()) - _r2(fold_scores)
        )

        assert r2_difference < 1e-4


class TestResolveSpectralColumns:
    """resolve_spectral_columns（水指数ブロックの構成）のテスト。"""

    def test_ndwi_reproduces_the_existing_spectral_block(self) -> None:
        """ndwi は従来の分光指数ブロック（NDVI・NDBI・NDWI）をそのまま返す。"""
        assert resolve_spectral_columns("ndwi") == list(SPECTRAL_FEATURE_COLUMNS)
        assert SPECTRAL_FEATURE_COLUMNS == ["NDVI", "NDBI", "NDWI"]

    @pytest.mark.parametrize(
        ("water_index_mode", "expected"),
        [
            ("ndwi", ["NDVI", "NDBI", "NDWI"]),
            ("none", ["NDVI", "NDBI"]),
            ("pc1", ["NDBI", VEGETATION_WATER_PC1_COLUMN]),
            ("mndwi", ["NDVI", "NDBI", "MNDWI"]),
        ],
    )
    def test_each_mode_returns_its_columns(
        self, water_index_mode: str, expected: list[str]
    ) -> None:
        """4構成それぞれの投入列（計画した対応表どおり）。"""
        assert resolve_spectral_columns(water_index_mode) == expected

    def test_ndbi_is_kept_in_every_mode(self) -> None:
        """NDBI はどの構成でも投入する（水指数ブロックの差し替えは NDBI に及ばない）。"""
        for water_index_mode in WATER_INDEX_MODES:
            assert BUILT_UP_INDEX_COLUMN in resolve_spectral_columns(water_index_mode)

    def test_never_combines_ndvi_and_ndwi_except_the_baseline(self) -> None:
        """NDVI と NDWI を同時に投入するのはベースライン（ndwi）だけである。"""
        for water_index_mode in WATER_INDEX_MODES:
            columns = set(resolve_spectral_columns(water_index_mode))
            both_present = {VEGETATION_INDEX_COLUMN, NDWI_COLUMN} <= columns
            assert both_present == (water_index_mode == "ndwi")

    def test_raises_for_unsupported_mode(self) -> None:
        """対応外の構成は原因の分かる例外にする。"""
        with pytest.raises(ValueError, match="対応していない水指数の構成"):
            resolve_spectral_columns("awei")

    def test_raises_for_none(self) -> None:
        """分光指数ブロックを組み立てる場面で None（構成なし）は受け付けない。"""
        with pytest.raises(ValueError, match="対応していない水指数の構成"):
            resolve_spectral_columns(None)  # type: ignore[arg-type]


class TestResolveFeatureColumnsWaterIndex:
    """resolve_feature_columns の水指数ブロックの差し替えのテスト。"""

    def test_omitting_the_water_index_mode_uses_the_default(self) -> None:
        """水指数を省略した呼び出しは既定（採用構成 none）と同じ列を返す。

        4構成の比較の結果、NDWI を除外する構成を採用した。既定を固定しておくことで、
        以後のランが既定のまま NDVI・NDWI の共線性を持ち込まないようにする。
        """
        assert DEFAULT_WATER_INDEX_MODE == "none"
        columns = resolve_feature_columns("both", DEFAULT_POPULATION_SOURCES)

        assert columns == resolve_feature_columns(
            "both", DEFAULT_POPULATION_SOURCES, water_index_mode="none"
        )
        assert NDWI_COLUMN not in columns
        assert VEGETATION_INDEX_COLUMN in columns

    @pytest.mark.parametrize("water_index_mode", ["none", "pc1", "mndwi"])
    def test_swaps_only_the_spectral_block(self, water_index_mode: str) -> None:
        """水指数の構成を変えても、分光指数ブロック以外の列と並びは動かない。"""
        baseline = resolve_feature_columns("both", DEFAULT_POPULATION_SOURCES)
        swapped = resolve_feature_columns(
            "both", DEFAULT_POPULATION_SOURCES, water_index_mode=water_index_mode
        )
        spectral_candidates = {*SPECTRAL_FILTER_COLUMNS, VEGETATION_WATER_PC1_COLUMN}

        assert [c for c in baseline if c not in spectral_candidates] == [
            c for c in swapped if c not in spectral_candidates
        ]
        assert [c for c in swapped if c in spectral_candidates] == resolve_spectral_columns(
            water_index_mode
        )

    def test_coverage_ignores_the_water_index(self) -> None:
        """coverage は分光指数を投入しないため、水指数の構成（None を含む）を参照しない。"""
        expected = resolve_feature_columns("coverage", DEFAULT_POPULATION_SOURCES)

        for water_index_mode in (None, *WATER_INDEX_MODES):
            assert (
                resolve_feature_columns(
                    "coverage", DEFAULT_POPULATION_SOURCES, water_index_mode=water_index_mode
                )
                == expected
            )

    def test_raises_for_unsupported_water_index_mode(self) -> None:
        """分光指数を投入する変数セットでは、対応外の構成を例外にする。"""
        with pytest.raises(ValueError, match="対応していない水指数の構成"):
            resolve_feature_columns("spectral", DEFAULT_POPULATION_SOURCES, water_index_mode="x")


def _vegetation_water_frame(n: int = 5_000, seed: int = 20230707) -> pd.DataFrame:
    """NDVI と NDWI が強く負相関する合成サンプル（植生・水指数の主成分化のテスト用）。

    実データ（032305）の r = −0.972 に寄せ、NDWI を NDVI の負の一次式にノイズを
    足して作る。

    Args:
        n: 生成する行数。
        seed: 乱数シード。
    Returns:
        NDVI / NDWI を持つデータフレーム。
    """
    rng = np.random.default_rng(seed)
    ndvi = rng.uniform(-0.2, 0.9, size=n)
    ndwi = -0.9 * ndvi + 0.05 + rng.normal(0.0, 0.06, size=n)
    return pd.DataFrame({VEGETATION_INDEX_COLUMN: ndvi, NDWI_COLUMN: ndwi})


class TestAddVegetationWaterPc1:
    """add_vegetation_water_pc1 のテスト（許容誤差つき。理由は TestAddBuildingHeightPc1 参照）。"""

    def test_loadings_point_to_opposite_signs_for_negatively_correlated_columns(self) -> None:
        """負相関の NDVI・NDWI では loadings が (1/√2, -1/√2) になる。"""
        _, diagnostics = add_vegetation_water_pc1(_vegetation_water_frame())

        expected = 1.0 / np.sqrt(2.0)
        assert diagnostics["source_correlation_pearson"] < -0.9
        assert diagnostics["loadings"][VEGETATION_INDEX_COLUMN] == pytest.approx(expected)
        assert diagnostics["loadings"][NDWI_COLUMN] == pytest.approx(-expected)

    def test_explained_variance_ratio_matches_the_algebraic_value(self) -> None:
        """寄与率は (1 + |r|) / 2 になる。"""
        _, diagnostics = add_vegetation_water_pc1(_vegetation_water_frame())

        correlation = diagnostics["source_correlation_pearson"]
        assert diagnostics["explained_variance_ratio"] == pytest.approx(
            (1.0 + abs(correlation)) / 2.0
        )

    def test_sign_is_normalized_towards_ndvi(self) -> None:
        """PC1 が大きいほど植生が多い向き（NDVI と正、NDWI と負の相関）に揃える。"""
        with_pc1, diagnostics = add_vegetation_water_pc1(_vegetation_water_frame())

        pc1 = with_pc1[VEGETATION_WATER_PC1_COLUMN]
        assert diagnostics["loadings"][VEGETATION_INDEX_COLUMN] > 0
        assert pc1.corr(with_pc1[VEGETATION_INDEX_COLUMN]) > 0
        assert pc1.corr(with_pc1[NDWI_COLUMN]) < 0
        assert f"符号は{VEGETATION_INDEX_COLUMN}への寄与が正になる向き" in diagnostics["note"]

    def test_sign_does_not_depend_on_the_input_orientation(self) -> None:
        """NDVI の符号を反転した入力でも、合成列は NDVI と正に相関する向きへ揃う。"""
        frame = _vegetation_water_frame()
        frame[VEGETATION_INDEX_COLUMN] = -frame[VEGETATION_INDEX_COLUMN]

        with_pc1, diagnostics = add_vegetation_water_pc1(frame)

        assert diagnostics["loadings"][VEGETATION_INDEX_COLUMN] > 0
        assert with_pc1[VEGETATION_WATER_PC1_COLUMN].corr(with_pc1[VEGETATION_INDEX_COLUMN]) > 0

    def test_records_the_source_columns_and_does_not_modify_the_input(self) -> None:
        """合成対象の列・合成列名を記録し、入力は変更しない。"""
        frame = _vegetation_water_frame(n=100)
        original_columns = list(frame.columns)

        with_pc1, diagnostics = add_vegetation_water_pc1(frame)

        assert diagnostics["column"] == VEGETATION_WATER_PC1_COLUMN
        assert diagnostics["source_columns"] == [VEGETATION_INDEX_COLUMN, NDWI_COLUMN]
        assert list(frame.columns) == original_columns
        assert list(with_pc1.columns) == [*original_columns, VEGETATION_WATER_PC1_COLUMN]

    def test_raises_when_nulls_remain(self) -> None:
        """欠測が残った状態で呼ばれた場合は原因の分かる例外にする。"""
        frame = _vegetation_water_frame(n=10)
        frame.loc[0, NDWI_COLUMN] = np.nan

        with pytest.raises(ValueError, match="NDVI・NDWI列に欠測が残っている"):
            add_vegetation_water_pc1(frame)

    def test_whole_sample_fit_agrees_with_fold_internal_fit(self) -> None:
        """全体fitのPC1は、fold内fitのPC1と実質同じ結果を与える。

        建物高さでの判断（fold内fitを実装しない）を植生・水指数にも踏襲する根拠を、
        同じ許容誤差で固定する（`TestAddBuildingHeightPc1` の同名テスト参照）。
        全体fitが持ち込むfold依存は「2列の標準偏差の比」だけであるため、植生の多い
        セルを学習側へ強く寄せて fold と全体で分布をずらし、その比が変わる状況で比べる
        （この設定で比は全体 1.092・学習側 1.085 になる）。
        LST は NDVI・NDWI の双方に依存させ、合成列の差が決定係数に現れうる設定にする。
        """
        rng = np.random.default_rng(seed=20230707)
        frame = _vegetation_water_frame()
        frame["OTHER_A"] = rng.normal(0.0, 1.0, size=len(frame))
        frame["LST"] = (
            35.0
            - 4.0 * frame[VEGETATION_INDEX_COLUMN]
            + 1.0 * frame[NDWI_COLUMN]
            + 0.8 * frame["OTHER_A"]
            + rng.normal(0.0, 1.0, size=len(frame))
        )
        vegetated = frame[VEGETATION_INDEX_COLUMN].to_numpy() > 0.4
        in_train = np.where(vegetated, rng.random(len(frame)) < 0.95, rng.random(len(frame)) < 0.2)
        source_columns = [VEGETATION_INDEX_COLUMN, NDWI_COLUMN]

        whole_fit, _ = add_vegetation_water_pc1(frame)
        scaler = StandardScaler().fit(frame.loc[in_train, source_columns])
        pca = PCA(n_components=1).fit(scaler.transform(frame.loc[in_train, source_columns]))
        fold_scores = pca.transform(scaler.transform(frame[source_columns]))[:, 0]
        if pca.components_[0][0] < 0:
            fold_scores = -fold_scores

        correlation = float(
            np.corrcoef(whole_fit[VEGETATION_WATER_PC1_COLUMN].to_numpy(), fold_scores)[0, 1]
        )
        assert correlation > 1.0 - 1e-6

        features = [VEGETATION_WATER_PC1_COLUMN, "OTHER_A"]

        def _r2(pc1_scores: np.ndarray) -> float:
            """指定したPC1列で線形回帰を学習し、テスト側の決定係数を返す。"""
            data = frame.copy()
            data[VEGETATION_WATER_PC1_COLUMN] = pc1_scores
            result, _, _ = fit_linear_regression(
                data.loc[in_train, features],
                data.loc[~in_train, features],
                data.loc[in_train, "LST"],
                data.loc[~in_train, "LST"],
            )
            return float(result["metrics"]["r2"])

        r2_difference = abs(
            _r2(whole_fit[VEGETATION_WATER_PC1_COLUMN].to_numpy()) - _r2(fold_scores)
        )

        assert r2_difference < 1e-4


class TestAddStandardizedPc1:
    """add_standardized_pc1（汎用化した主成分化）の引数検証と、建物高さ側の非回帰のテスト。"""

    def test_building_height_diagnostics_keep_the_existing_contents(self) -> None:
        """汎用化の前後で、建物高さの診断情報のキー・note が変わらない（results.json の互換）。"""
        _, diagnostics = add_building_height_pc1(_building_height_frame(n=500))

        assert list(diagnostics) == [
            "column",
            "source_columns",
            "fit_row_count",
            "loadings",
            "explained_variance_ratio",
            "source_correlation_pearson",
            "standardization",
            "sign_flipped",
            "non_finite_items",
            "note",
        ]
        assert diagnostics["note"] == (
            "主成分は分析サンプル全体で1回fitしており、Spatial CVのfold内では"
            "fitし直していない。標準化はfitと同じサンプル上の平均・標準偏差による。"
            "符号はBUILD_H_MEANへの寄与が正になる向きへ揃えてある。"
            "non_finite_items が空でない場合、高さ2列が定数に近く主成分が縮退している"
            "（該当項目の値は null に置き換えてある）。"
        )

    def test_building_height_missing_column_message_is_unchanged(self) -> None:
        """建物高さの列欠落時の例外メッセージは従来と同じ文言で始まる。"""
        frame = _building_height_frame(n=10).drop(columns=[BUILDING_HEIGHT_MAX_COLUMN])

        with pytest.raises(ValueError, match="^建物高さの主成分化に必要な列がありません"):
            add_building_height_pc1(frame)

    def test_rejects_other_than_two_columns(self) -> None:
        """合成対象は2列に限る（元2列の相関を診断情報に残す設計のため）。"""
        frame = _vegetation_water_frame(n=10).assign(EXTRA=1.0)

        with pytest.raises(ValueError, match="2列を対象"):
            add_standardized_pc1(
                frame,
                source_columns=[VEGETATION_INDEX_COLUMN, NDWI_COLUMN, "EXTRA"],
                output_column="PC1",
                sign_reference_column=VEGETATION_INDEX_COLUMN,
                label="テスト",
                note_subject="テスト列",
            )

    def test_rejects_a_sign_reference_outside_the_sources(self) -> None:
        """符号の基準列が合成対象に無い場合は例外にする（向きが決まらないため）。"""
        with pytest.raises(ValueError, match="符号の基準列"):
            add_standardized_pc1(
                _vegetation_water_frame(n=10),
                source_columns=[VEGETATION_INDEX_COLUMN, NDWI_COLUMN],
                output_column="PC1",
                sign_reference_column=MNDWI_COLUMN,
                label="テスト",
                note_subject="テスト列",
            )


class TestResolveRequiredMaskColumns:
    """resolve_required_mask_columns のテスト（有効母集団の品質列の組み立て）。

    main() と共通評価セル集合の生成が同じ品質列を使うよう、並び順も含めて固定する
    （results.json の `required_mask_columns` に並びのまま記録されるため）。
    """

    def test_default_order_is_area_then_population_then_nightlight(self) -> None:
        """既定の品質列・人口・夜間光の順に並び、GISマスクは含めない。"""
        assert resolve_required_mask_columns(DEFAULT_POPULATION_SOURCES) == (
            *DEFAULT_REQUIRED_MASK_COLUMNS,
            POPULATION_SOURCE_MASK_COLUMNS["worldpop2020"],
            VALID_NTL_MASK_COLUMN,
        )

    def test_survey_area_flag_comes_before_auxiliary_masks(self) -> None:
        """測量GIS範囲のフラグは、人口・夜間光の品質列より前に入る。"""
        assert resolve_required_mask_columns(["landscan2020"], ANALYSIS_AREA_SURVEY) == (
            *DEFAULT_REQUIRED_MASK_COLUMNS,
            IN_ANALYSIS_AREA_SURVEY_COLUMN,
            POPULATION_SOURCE_MASK_COLUMNS["landscan2020"],
            VALID_NTL_MASK_COLUMN,
        )

    def test_valid_gis_mask_is_appended_last(self) -> None:
        """感度分析の GIS マスクは末尾に加える。"""
        columns = resolve_required_mask_columns(
            DEFAULT_POPULATION_SOURCES, require_valid_gis_mask=True
        )

        assert columns[-1] == VALID_GIS_MASK_COLUMN

    def test_population_none_requires_only_nightlight_mask(self) -> None:
        """人口を投入しない構成では、人口の品質列を要求しない。"""
        assert resolve_required_mask_columns([POPULATION_SOURCE_NONE]) == (
            *DEFAULT_REQUIRED_MASK_COLUMNS,
            VALID_NTL_MASK_COLUMN,
        )


class TestLoadScenarioDataset:
    """load_scenario_dataset のテスト（読込列とフィルタに必要な列の検査）。

    読込関数は「指定された列のうち存在する列だけを返す」偽物へ差し替える。
    """

    def _install_loader(
        self, monkeypatch: pytest.MonkeyPatch, dataframe: pd.DataFrame
    ) -> dict[str, list[str]]:
        """列選択を模した読込関数へ差し替え、要求された列を控える。"""
        captured: dict[str, list[str]] = {}

        def fake_loader(dataset_path: Path, columns: list[str] | None = None) -> pd.DataFrame:
            captured["columns"] = list(columns or [])
            available = [column for column in captured["columns"] if column in dataframe.columns]
            return dataframe[available].copy()

        monkeypatch.setattr("src.common.rq3_limited.load_analysis_dataset", fake_loader)
        return captured

    def test_reads_masks_of_every_given_population_source(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """複数の人口ソースを渡すと、それぞれの品質列と実測値列を1回の読込で読む。"""
        captured = self._install_loader(monkeypatch, _quality_dataframe(n=5))
        sources = ["worldpop2020", "landscan2020", "landscan2023"]

        loaded = load_scenario_dataset(Path("dummy.gpkg"), sources)

        for source in sources:
            assert POPULATION_SOURCE_MASK_COLUMNS[source] in captured["columns"]
            assert POPULATION_SOURCE_MASK_COLUMNS[source] in loaded.columns
        assert VALID_GIS_MASK_COLUMN in captured["columns"]

    def test_raises_when_population_value_column_is_missing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """選んだ人口ソースの実測値列がデータセットに無ければ停止する。"""
        dataframe = _quality_dataframe(n=5).drop(columns=["POP_DEN_LANDSCAN2023"])
        self._install_loader(monkeypatch, dataframe)

        with pytest.raises(ValueError, match="POP_DEN_LANDSCAN2023"):
            load_scenario_dataset(Path("dummy.gpkg"), ["landscan2023"])


class TestResolveFeatureColumns:
    """resolve_feature_columns のテスト。"""

    def test_variable_set_swaps_only_spectral_and_coverage_blocks(self) -> None:
        """差し替わるのは分光指数と土地被覆のブロックだけで、共通ベースは全構成に入る。

        比較軸を「分光 vs 被覆率」に絞るための設計を固定する。
        """
        common = {*BASE_FEATURE_COLUMNS, *NIGHTLIGHT_FEATURE_COLUMNS, "POP_DEN_WORLDPOP2020"}

        # 建物高さ構成・水指数構成は変数セット軸と独立の軸であるため、ここでは
        # both・ndwi に固定して「変数セットで差し替わるのは分光・被覆率の2ブロック
        # だけ」を検証する。
        spectral = resolve_feature_columns("spectral", DEFAULT_POPULATION_SOURCES, "both", "ndwi")
        coverage = resolve_feature_columns("coverage", DEFAULT_POPULATION_SOURCES, "both", "ndwi")
        both = resolve_feature_columns("both", DEFAULT_POPULATION_SOURCES, "both", "ndwi")

        assert common.issubset(set(spectral))
        assert common.issubset(set(coverage))
        assert common.issubset(set(both))
        assert set(spectral) - common == set(SPECTRAL_FEATURE_COLUMNS)
        assert set(coverage) - common == set(LULC_FEATURE_COLUMNS)
        assert set(both) - common == {*SPECTRAL_FEATURE_COLUMNS, *LULC_FEATURE_COLUMNS}

    def test_variable_set_counts(self) -> None:
        """3構成の名目変数数を固定する。

        水指数 ndwi（分光指数3列）のもとで、建物高さ2列を投入する `both` 構成で
        11 / 14 / 17、既定（高さ1列）で 10 / 13 / 16 になる。水指数の構成による
        列数の違いは `TestResolveSpectralColumns` で検証する。
        """
        for variable_set, both_count in (("spectral", 11), ("coverage", 14), ("both", 17)):
            assert (
                len(
                    resolve_feature_columns(
                        variable_set, DEFAULT_POPULATION_SOURCES, "both", "ndwi"
                    )
                )
                == both_count
            )
            assert (
                len(
                    resolve_feature_columns(
                        variable_set, DEFAULT_POPULATION_SOURCES, water_index_mode="ndwi"
                    )
                )
                == both_count - 1
            )

    def test_excludes_lulc_reference_class(self) -> None:
        """参照クラス（農地）は説明変数に含めない。

        7クラスの面積率の和が有効セルで1になるため、そのまま投入すると
        ダミー変数トラップと同一構造の完全な線形従属になる。
        """
        coverage = resolve_feature_columns("coverage", DEFAULT_POPULATION_SOURCES)

        assert LULC_REFERENCE_COLUMN not in coverage
        assert LULC_REFERENCE_COLUMN in ALL_CANDIDATE_FEATURE_COLUMNS

    def test_excludes_vegetation_coverage_as_independent_variable(self) -> None:
        """植生被覆率は独立した説明変数として投入しない（SHAPの事後合算で読む）。"""
        both = resolve_feature_columns("both", DEFAULT_POPULATION_SOURCES)

        assert "LULC_VEGETATION_COV" not in both
        # 合算の材料となるクラス列そのものは投入される。
        assert set(VEGETATION_COVERAGE_COLUMNS).issubset(set(both))

    def test_multiple_population_sources_are_all_included(self) -> None:
        """人口を複数指定すると、指定順にすべて投入される。"""
        columns = resolve_feature_columns("spectral", ["worldpop2020", "landscan2023"])

        assert "POP_DEN_WORLDPOP2020" in columns
        assert "POP_DEN_LANDSCAN2023" in columns
        assert columns.index("POP_DEN_WORLDPOP2020") < columns.index("POP_DEN_LANDSCAN2023")

    def test_population_source_none_drops_population_columns(self) -> None:
        """none を指定すると人口の列を1つも投入しない。"""
        columns = resolve_feature_columns("spectral", ["none"])

        assert not [column for column in columns if column.startswith("POP_DEN_")]

    def test_raises_for_unsupported_variable_set(self) -> None:
        """対応外の変数セットは原因の分かる例外にする。"""
        with pytest.raises(ValueError, match="対応していない変数セット"):
            resolve_feature_columns("unknown", DEFAULT_POPULATION_SOURCES)

    def test_raises_for_unknown_population_source(self) -> None:
        """未知の人口ソースは原因の分かる例外にする。"""
        with pytest.raises(ValueError, match="未知の人口密度データソース"):
            resolve_feature_columns("spectral", ["worldpop2019"])

    def test_raises_with_the_right_reason_when_none_is_combined(self) -> None:
        """none の併用は「未知のデータソース」ではなく併用不可として拒否する。

        CLI経由では parse_arguments が先に弾くが、関数を直接呼ぶ経路で誤った
        理由のエラーになると原因の特定を誤らせる。
        """
        with pytest.raises(ValueError, match="併用できません"):
            resolve_feature_columns("spectral", ["none", "worldpop2020"])

    def test_omitting_the_building_height_mode_uses_the_default(self) -> None:
        """建物高さを指定しない場合、既定の構成が使われる。"""
        explicit = resolve_feature_columns(
            "both", DEFAULT_POPULATION_SOURCES, DEFAULT_BUILDING_HEIGHT_MODE
        )

        assert resolve_feature_columns("both", DEFAULT_POPULATION_SOURCES) == explicit

    def test_both_mode_reproduces_the_base_block(self) -> None:
        """both を指定した場合、共通ベースは従来の並び（高さ2列）のままになる。

        既定が mean へ変わった後も、both 構成そのものは以前と同じ列・同じ順序で
        再現できる必要がある（ラン1〜10 との比較可能性を保つため）。
        """
        columns = resolve_feature_columns("both", DEFAULT_POPULATION_SOURCES, "both")

        assert columns[: len(BASE_FEATURE_COLUMNS)] == BASE_FEATURE_COLUMNS

    def test_building_height_mode_swaps_only_the_height_block(self) -> None:
        """差し替わるのは建物高さブロックだけで、他の列は構成間で1つも変わらない。"""
        height_columns = {*BUILDING_HEIGHT_COLUMNS, BUILDING_HEIGHT_PC1_COLUMN}
        both = resolve_feature_columns("both", DEFAULT_POPULATION_SOURCES, "both")
        non_height_columns = [column for column in both if column not in height_columns]

        for mode, expected_height_columns in (
            ("both", list(BUILDING_HEIGHT_COLUMNS)),
            ("mean", [BUILDING_HEIGHT_MEAN_COLUMN]),
            ("max", [BUILDING_HEIGHT_MAX_COLUMN]),
            ("pc1", [BUILDING_HEIGHT_PC1_COLUMN]),
        ):
            columns = resolve_feature_columns("both", DEFAULT_POPULATION_SOURCES, mode)

            assert [
                column for column in columns if column in height_columns
            ] == expected_height_columns
            assert [
                column for column in columns if column not in height_columns
            ] == non_height_columns

    def test_building_height_mode_keeps_the_column_order(self) -> None:
        """高さ列は共通ベースの位置のまま差し替わる（重要度CSV等の並びを揃えるため）。

        列順は重要度CSV・VIF・SHAPの並びにそのまま現れるため、構成を変えても
        建物・道路・標高…の並びが崩れないことを固定する。
        """
        columns = resolve_feature_columns("both", DEFAULT_POPULATION_SOURCES, "pc1")

        footprint_size = len(BUILDING_FOOTPRINT_FEATURE_COLUMNS)
        assert columns[:footprint_size] == BUILDING_FOOTPRINT_FEATURE_COLUMNS
        assert columns.index(BUILDING_HEIGHT_PC1_COLUMN) == footprint_size
        other_start = footprint_size + 1
        assert columns[other_start : other_start + len(OTHER_BASE_FEATURE_COLUMNS)] == (
            OTHER_BASE_FEATURE_COLUMNS
        )

    def test_single_height_column_modes_reduce_the_variable_count_by_one(self) -> None:
        """mean / max / pc1 は both より1変数少なくなる（水指数 ndwi で 17 → 16）。"""
        assert (
            len(resolve_feature_columns("both", DEFAULT_POPULATION_SOURCES, "both", "ndwi")) == 17
        )
        for mode in ("mean", "max", "pc1"):
            assert (
                len(resolve_feature_columns("both", DEFAULT_POPULATION_SOURCES, mode, "ndwi")) == 16
            )

    def test_raises_for_unsupported_building_height_mode(self) -> None:
        """対応外の建物高さ構成は原因の分かる例外にする。"""
        with pytest.raises(ValueError, match="対応していない建物高さ構成"):
            resolve_feature_columns("both", DEFAULT_POPULATION_SOURCES, "median")


class TestResolveFilterColumnsWaterIndex:
    """水指数の構成に対するフィルタ列の不変性のテスト。"""

    def test_always_requires_all_four_spectral_columns(self) -> None:
        """NDVI・NDBI・NDWI・MNDWI の4列すべてに非NULLを要求する。"""
        filter_columns = resolve_filter_columns()

        assert set(SPECTRAL_FILTER_COLUMNS).issubset(set(filter_columns))
        assert MNDWI_COLUMN in filter_columns

    def test_is_a_superset_of_every_water_index_mode_excluding_synthesized_columns(self) -> None:
        """フィルタ列は、どの水指数構成の投入列も包含する（人口・夜間光・合成列を除く）。"""
        filter_columns = set(resolve_filter_columns())
        excluded = {"POP_DEN_WORLDPOP2020", *NIGHTLIGHT_FEATURE_COLUMNS}
        excluded.add(VEGETATION_WATER_PC1_COLUMN)

        for water_index_mode in WATER_INDEX_MODES:
            feature_columns = set(
                resolve_feature_columns(
                    "both", DEFAULT_POPULATION_SOURCES, water_index_mode=water_index_mode
                )
            )
            assert (feature_columns - excluded).issubset(filter_columns)

    def test_never_requires_the_synthesized_vegetation_water_pc1_column(self) -> None:
        """合成列 VEG_WATER_PC1 は入力データセットに無いため、フィルタ列に含めない。"""
        assert VEGETATION_WATER_PC1_COLUMN not in resolve_filter_columns()

    def test_mndwi_is_a_correlation_candidate(self) -> None:
        """相関行列の候補列に MNDWI を含め、NDVI × MNDWI を全ランで実測できるようにする。"""
        assert MNDWI_COLUMN in ALL_CANDIDATE_FEATURE_COLUMNS
        assert VEGETATION_WATER_PC1_COLUMN not in ALL_CANDIDATE_FEATURE_COLUMNS

    def test_mndwi_is_classified_into_the_other_dropout_group(self) -> None:
        """MNDWI は脱落診断の "other" グループに入る（分類漏れが無い）。"""
        groups = resolve_filter_dropout_column_groups(resolve_filter_columns())

        assert MNDWI_COLUMN in groups["other"]


class TestResolveOutputStemWaterIndex:
    """resolve_output_stem の水指数の付与規則のテスト。"""

    _DATASET_PATH = Path("data/output/datasets/dataset_limited_20230707_032305_hanoi_30m.gpkg")
    _STEM = "dataset_limited_20230707_032305_hanoi_30m"

    def _stem(
        self,
        variable_set: str,
        water_index_mode: str | None,
        population_sources: list[str] | None = None,
        require_valid_gis_mask: bool = False,
    ) -> str:
        """建物高さ mean（既定の人口ソース）で接頭辞を求める。"""
        return resolve_output_stem(
            self._DATASET_PATH,
            variable_set,
            population_sources or DEFAULT_POPULATION_SOURCES,
            require_valid_gis_mask=require_valid_gis_mask,
            building_height_mode="mean",
            water_index_mode=water_index_mode,
        )

    def test_omits_the_part_for_ndwi(self) -> None:
        """ndwi（従来の構成）では付けない（ラン1の出力名と一致する）。"""
        assert self._stem("both", "ndwi") == f"{self._STEM}_both_bh_mean"

    def test_omits_the_part_for_coverage_without_water_index(self) -> None:
        """水指数を持たない coverage（None）には付けない。"""
        assert self._stem("coverage", None) == f"{self._STEM}_coverage_bh_mean"

    @pytest.mark.parametrize("water_index_mode", ["none", "pc1", "mndwi"])
    def test_appends_the_part_for_other_modes(self, water_index_mode: str) -> None:
        """ndwi 以外は `_wi_{構成}` を建物高さの後に付ける。"""
        assert (
            self._stem("both", water_index_mode)
            == f"{self._STEM}_both_bh_mean_wi_{water_index_mode}"
        )

    def test_order_is_building_height_water_index_population_gismask(self) -> None:
        """付与順は `_bh_*` → `_wi_*` → `_pop_*` → `_gismask`。"""
        stem = self._stem(
            "both",
            "mndwi",
            population_sources=["landscan2020"],
            require_valid_gis_mask=True,
        )

        assert stem == f"{self._STEM}_both_bh_mean_wi_mndwi_pop_landscan2020_gismask"

    def test_water_index_part_is_decided_by_value_not_by_default(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """既定を変えても ndwi の出力名は動かない（省略基準は既定ではなく値）。"""
        monkeypatch.setattr("src.common.rq3_limited.DEFAULT_WATER_INDEX_MODE", "mndwi")

        assert self._stem("both", "ndwi") == f"{self._STEM}_both_bh_mean"
        assert self._stem("both", "mndwi") == f"{self._STEM}_both_bh_mean_wi_mndwi"


class TestAnalysisAreaArguments:
    """--analysis-area の引数解析と出力名のテスト。"""

    _DATASET_PATH = Path("dataset_limited_masksurvey_20230707_032305_hanoi_30m.gpkg")

    def test_roi_keeps_existing_output_stem(self) -> None:
        """roi は従来と同じ出力名になる（既存出力名との互換の回帰テスト）。"""
        stem_without_area = resolve_output_stem(
            self._DATASET_PATH,
            "both",
            DEFAULT_POPULATION_SOURCES,
            require_valid_gis_mask=False,
            building_height_mode="mean",
            water_index_mode="none",
        )
        stem_roi = resolve_output_stem(
            self._DATASET_PATH,
            "both",
            DEFAULT_POPULATION_SOURCES,
            require_valid_gis_mask=False,
            building_height_mode="mean",
            water_index_mode="none",
            analysis_area=ANALYSIS_AREA_ROI,
        )

        assert stem_roi == stem_without_area
        assert (
            stem_roi == "dataset_limited_masksurvey_20230707_032305_hanoi_30m_both_bh_mean_wi_none"
        )

    def test_survey_appends_area_suffix_last(self) -> None:
        """survey は _area_survey を _gismask の後ろ（末尾）に付ける。"""
        stem = resolve_output_stem(
            self._DATASET_PATH,
            "both",
            DEFAULT_POPULATION_SOURCES,
            require_valid_gis_mask=True,
            building_height_mode="mean",
            water_index_mode="ndwi",
            analysis_area=ANALYSIS_AREA_SURVEY,
        )

        assert stem == (
            "dataset_limited_masksurvey_20230707_032305_hanoi_30m_both_bh_mean_gismask_area_survey"
        )


class TestBuildValidPopulation:
    """build_valid_population のテスト（建物高さ補完→品質列フィルタの有効母集団）。

    `build_filtered_sample` と、共通評価セル集合の生成の両方がこの関数を呼ぶため、
    両者の母集団が一致することと、補完がフィルタより前に効くことを固定する。
    """

    def test_fills_building_heights_before_filtering(self) -> None:
        """建物が無いセルの高さNULLは0で補完されて残り、真の欠落は除外される。"""
        dataframe = _quality_dataframe(n=6)
        # 行0: 建物が無い（被覆率・密度とも0）ため高さを0で補完して残す
        dataframe.loc[0, [BUILD_COVERAGE_COLUMN, BUILD_DENSITY_COLUMN]] = 0.0
        dataframe.loc[0, BUILDING_HEIGHT_COLUMNS] = np.nan
        # 行1: 建物はあるが高さが無い（真の欠落）ため除外する
        dataframe.loc[1, BUILDING_HEIGHT_COLUMNS] = np.nan

        result = build_valid_population(
            dataframe,
            filter_columns=DEFAULT_FILTER_COLUMNS,
            lst_valid_ratio_threshold=0.5,
            required_mask_columns=resolve_required_mask_columns(DEFAULT_POPULATION_SOURCES),
        )

        assert list(result.population["cell_id"]) == [0, 2, 3, 4, 5]
        assert result.population.loc[0, BUILDING_HEIGHT_MEAN_COLUMN] == 0.0
        assert result.dataset_filled_cell_count == 1
        # 補完後・フィルタ前の全行も返す（フィルタ脱落診断が使う）
        assert len(result.filled) == len(dataframe)

    def test_population_mask_selects_population_source(self) -> None:
        """人口ソースの品質列を切り替えると、その品質列で母集団が変わる。"""
        dataframe = _quality_dataframe(n=6)
        dataframe.loc[0, POPULATION_SOURCE_MASK_COLUMNS["landscan2020"]] = 0

        worldpop = build_valid_population(
            dataframe,
            filter_columns=DEFAULT_FILTER_COLUMNS,
            lst_valid_ratio_threshold=0.5,
            required_mask_columns=resolve_required_mask_columns(["worldpop2020"]),
        )
        landscan = build_valid_population(
            dataframe,
            filter_columns=DEFAULT_FILTER_COLUMNS,
            lst_valid_ratio_threshold=0.5,
            required_mask_columns=resolve_required_mask_columns(["landscan2020"]),
        )

        assert len(worldpop.population) == 6
        assert list(landscan.population["cell_id"]) == [1, 2, 3, 4, 5]


def _building_existence_frame() -> pd.DataFrame:
    """建物の有無の4通り（被覆率・密度の片方だけ正・両方正・両方0）を持つ合成データ。

    行0: 被覆率だけ正、行1: 密度だけ正、行2: 両方正、行3: 両方0（建物なし）。
    """
    dataframe = _quality_dataframe(n=4)
    dataframe[BUILD_COVERAGE_COLUMN] = [0.3, 0.0, 0.5, 0.0]
    dataframe[BUILD_DENSITY_COLUMN] = [0.0, 2.0, 4.0, 0.0]
    dataframe.loc[3, BUILDING_HEIGHT_COLUMNS] = np.nan
    return dataframe


class TestComputeBuildingExistence:
    """compute_building_existence のテスト（BUILD_COV > 0 OR BUILD_DEN > 0）。"""

    def test_either_positive_means_building_exists(self) -> None:
        """被覆率・密度のどちらかが正なら1、両方0なら0になる。"""
        exists = compute_building_existence(_building_existence_frame())

        assert exists.name == BUILD_EXISTS_COLUMN
        assert exists.tolist() == [1.0, 1.0, 1.0, 0.0]

    def test_is_the_negation_of_the_fill_condition(self) -> None:
        """建物高さを0補完するセルと、建物なし（0）のセルがちょうど一致する。"""
        dataframe = _building_existence_frame()
        filled, _ = fill_missing_building_heights(dataframe)

        exists = compute_building_existence(filled)

        assert (filled[BUILDING_HEIGHT_FILLED_COLUMN] == (exists == 0.0)).all()

    def test_null_input_gives_nan(self) -> None:
        """被覆率・密度のどちらかが NULL のセルは、有無を決めず NaN にする。"""
        dataframe = _building_existence_frame()
        # 行0は被覆率が正だが、密度が NULL なら有無を決めない（片方 NULL の扱いを固定する）
        dataframe.loc[0, BUILD_DENSITY_COLUMN] = np.nan
        dataframe.loc[3, BUILD_COVERAGE_COLUMN] = np.nan

        exists = compute_building_existence(dataframe)

        assert np.isnan(exists.iloc[0])
        assert np.isnan(exists.iloc[3])
        assert exists.iloc[1:3].tolist() == [1.0, 1.0]

    def test_keeps_index(self) -> None:
        """入力と同じインデックスを持つ（フィルタ後の行にそのまま対応づけられる）。"""
        dataframe = _building_existence_frame()
        dataframe.index = [10, 20, 30, 40]

        exists = compute_building_existence(dataframe)

        assert exists.index.tolist() == [10, 20, 30, 40]

    def test_missing_column_raises(self) -> None:
        """被覆率・密度の列が無ければ、列名の分かる例外にする。"""
        dataframe = _building_existence_frame().drop(columns=[BUILD_DENSITY_COLUMN])

        with pytest.raises(ValueError, match=BUILD_DENSITY_COLUMN):
            compute_building_existence(dataframe)


class TestValidateBuildingExistenceMatchesFill:
    """validate_building_existence_matches_fill のテスト（補完の印 ⇔ 建物なし）。"""

    @staticmethod
    def _population(filled: list[bool], exists: list[float]) -> pd.DataFrame:
        """補完の印と建物の有無だけを持つ母集団を作る。"""
        return pd.DataFrame({BUILDING_HEIGHT_FILLED_COLUMN: filled, BUILD_EXISTS_COLUMN: exists})

    def test_consistent_population_passes(self) -> None:
        """補完したセルがちょうど建物なしのセルなら、例外にしない。"""
        validate_building_existence_matches_fill(
            self._population([False, True, False], [1.0, 0.0, 1.0])
        )

    def test_building_free_cell_with_height_raises(self) -> None:
        """建物なしなのに補完していない（高さの値が入っている）セルがあれば停止する。"""
        with pytest.raises(ValueError, match="補完していないのに建物なし: 1 件"):
            validate_building_existence_matches_fill(self._population([False, True], [0.0, 0.0]))

    def test_filled_cell_with_building_raises(self) -> None:
        """補完したのに建物ありのセルがあれば停止する。"""
        with pytest.raises(ValueError, match="補完したのに建物あり: 1 件"):
            validate_building_existence_matches_fill(self._population([True], [1.0]))

    def test_undetermined_cell_raises(self) -> None:
        """建物の有無が NaN のセルが残っていれば停止する。"""
        with pytest.raises(ValueError, match="決められないセルが 1 件"):
            validate_building_existence_matches_fill(self._population([False], [np.nan]))


class TestSelectBuildingExistenceStratum:
    """select_building_existence_stratum のテスト。"""

    def test_keeps_only_cells_with_buildings_in_order(self) -> None:
        """建物があるセルだけを、インデックスと並びを保って残す。"""
        population = pd.DataFrame(
            {"cell_id": [5, 6, 7, 8], BUILD_EXISTS_COLUMN: [1.0, 0.0, 1.0, 0.0]},
            index=[50, 60, 70, 80],
        )

        stratum = select_building_existence_stratum(population)

        assert stratum["cell_id"].tolist() == [5, 7]
        assert stratum.index.tolist() == [50, 70]

    def test_missing_column_raises(self) -> None:
        """建物の有無の列が無ければ例外にする（導出の前に呼んだ誤りを検出する）。"""
        with pytest.raises(ValueError, match=BUILD_EXISTS_COLUMN):
            select_building_existence_stratum(pd.DataFrame({"cell_id": [1]}))


class TestSummarizeBuildingExistence:
    """summarize_building_existence のテスト。"""

    def test_counts_and_height_summary_exclude_building_free_cells(self) -> None:
        """建物があるセルの数を数え、高さの要約は0補完のセルを含めずに求める。"""
        dataframe = pd.DataFrame(
            {
                BUILD_EXISTS_COLUMN: [1.0, 1.0, 1.0, 1.0, 0.0],
                BUILDING_HEIGHT_MEAN_COLUMN: [2.0, 4.0, 6.0, 8.0, 0.0],
            }
        )

        summary = summarize_building_existence(dataframe)

        assert summary["cell_count"] == 5
        assert summary["exists_cell_count"] == 4
        heights = summary["height_mean_summary"]
        assert heights["count"] == 4
        assert heights["mean"] == pytest.approx(5.0)
        assert heights["std"] == pytest.approx(np.std([2.0, 4.0, 6.0, 8.0], ddof=1))
        assert heights["min"] == pytest.approx(2.0)
        assert heights["q25"] == pytest.approx(3.5)
        assert heights["median"] == pytest.approx(5.0)
        assert heights["q75"] == pytest.approx(6.5)
        assert heights["max"] == pytest.approx(8.0)
        # 結果JSONへ書けること（save_summary は NaN を許さない）を、往復で確かめる
        assert json.loads(json.dumps(summary, allow_nan=False)) == summary

    def test_no_building_cells_gives_none(self) -> None:
        """建物があるセルが無ければ、統計量は None（JSON に書ける形）にする。"""
        dataframe = pd.DataFrame(
            {BUILD_EXISTS_COLUMN: [0.0, 0.0], BUILDING_HEIGHT_MEAN_COLUMN: [0.0, 0.0]}
        )

        summary = summarize_building_existence(dataframe)

        assert summary["exists_cell_count"] == 0
        assert summary["height_mean_summary"]["count"] == 0
        assert {
            value for key, value in summary["height_mean_summary"].items() if key != "count"
        } == {None}

    def test_single_cell_has_no_standard_deviation(self) -> None:
        """建物があるセルが1件なら、標準偏差は定義できず None にする。"""
        dataframe = pd.DataFrame({BUILD_EXISTS_COLUMN: [1.0], BUILDING_HEIGHT_MEAN_COLUMN: [3.0]})

        summary = summarize_building_existence(dataframe)

        assert summary["height_mean_summary"]["std"] is None
        assert summary["height_mean_summary"]["mean"] == pytest.approx(3.0)


class TestResolveFeatureColumnsBuildingExistence:
    """resolve_feature_columns の建物の有無の構成のテスト。"""

    def test_none_and_stratify_keep_the_columns(self) -> None:
        """none・stratify は投入列を変えない（none は構成を足す前と同じ列）。"""
        baseline = resolve_feature_columns("both", DEFAULT_POPULATION_SOURCES)

        assert BUILD_EXISTS_COLUMN not in baseline
        assert (
            resolve_feature_columns(
                "both", DEFAULT_POPULATION_SOURCES, building_existence_mode="none"
            )
            == baseline
        )
        assert (
            resolve_feature_columns(
                "both", DEFAULT_POPULATION_SOURCES, building_existence_mode="stratify"
            )
            == baseline
        )

    def test_flag_appends_to_the_building_block(self) -> None:
        """flag は建物ブロックの末尾（高さ列の後ろ）に加え、他の列の並びを変えない。"""
        baseline = resolve_feature_columns("both", DEFAULT_POPULATION_SOURCES)

        flagged = resolve_feature_columns(
            "both", DEFAULT_POPULATION_SOURCES, building_existence_mode="flag"
        )

        position = flagged.index(BUILD_EXISTS_COLUMN)
        assert flagged[position - 1] == BUILDING_HEIGHT_MEAN_COLUMN
        assert flagged[position + 1] == OTHER_BASE_FEATURE_COLUMNS[0]
        assert [column for column in flagged if column != BUILD_EXISTS_COLUMN] == baseline

    def test_unknown_mode_raises(self) -> None:
        """対応外の構成は例外にする。"""
        with pytest.raises(ValueError, match="建物の有無"):
            resolve_feature_columns(
                "both", DEFAULT_POPULATION_SOURCES, building_existence_mode="unknown"
            )

    def test_filter_columns_do_not_include_the_derived_column(self) -> None:
        """導出列は非NULL要求のフィルタ列に入らない（構成間で母数を揃える）。"""
        assert BUILD_EXISTS_COLUMN not in resolve_filter_columns()


class TestResolveOutputStemBuildingExistence:
    """resolve_output_stem の建物の有無の部品のテスト。"""

    _DATASET_PATH = Path("data/output/datasets/dataset_limited_20220906_032358_hanoi_30m.gpkg")

    def _stem(self, building_existence_mode: str, **kwargs: object) -> str:
        """採用構成（mean・水指数 none）で出力名を求める。"""
        return resolve_output_stem(
            self._DATASET_PATH,
            "both",
            kwargs.pop("population_sources", DEFAULT_POPULATION_SOURCES),
            require_valid_gis_mask=kwargs.pop("require_valid_gis_mask", False),
            building_height_mode="mean",
            water_index_mode="none",
            building_existence_mode=building_existence_mode,
        )

    def test_none_keeps_the_existing_name(self) -> None:
        """none では部品を付けず、構成を足す前の主結果のランと同じ名前になる。"""
        assert self._stem("none") == (
            "dataset_limited_20220906_032358_hanoi_30m_both_bh_mean_wi_none"
        )

    def test_flag_and_stratify_append_their_part(self) -> None:
        """flag・stratify は水指数の後ろに `_be_{構成}` を付け、全構成で名前が分かれる。"""
        stems = {mode: self._stem(mode) for mode in BUILDING_EXISTENCE_MODES}

        assert stems["flag"].endswith("_wi_none_be_flag")
        assert stems["stratify"].endswith("_wi_none_be_stratify")
        assert len(set(stems.values())) == len(BUILDING_EXISTENCE_MODES)

    def test_part_precedes_population_and_gismask(self) -> None:
        """人口ソース・GIS マスクの部品より前に置く。"""
        stem = self._stem("flag", population_sources=["landscan2020"], require_valid_gis_mask=True)

        assert stem.endswith("_be_flag_pop_landscan2020_gismask")

    def test_unknown_mode_raises(self) -> None:
        """対応外の構成は例外にする。"""
        with pytest.raises(ValueError, match="建物の有無"):
            self._stem("unknown")


class TestBuildValidPopulationBuildingExistence:
    """build_valid_population の建物の有無の導出と検査のテスト。"""

    def test_adds_building_existence_to_population_and_filled(self) -> None:
        """補完後の全行と有効母集団に、建物の有無の列が付く。"""
        result = build_valid_population(
            _building_existence_frame(),
            filter_columns=DEFAULT_FILTER_COLUMNS,
            lst_valid_ratio_threshold=0.5,
            required_mask_columns=resolve_required_mask_columns(DEFAULT_POPULATION_SOURCES),
        )

        assert result.filled[BUILD_EXISTS_COLUMN].tolist() == [1.0, 1.0, 1.0, 0.0]
        assert result.population[BUILD_EXISTS_COLUMN].tolist() == [1.0, 1.0, 1.0, 0.0]
        assert result.population[BUILDING_HEIGHT_FILLED_COLUMN].tolist() == [
            False,
            False,
            False,
            True,
        ]

    def test_stops_when_a_building_free_cell_has_a_height(self) -> None:
        """建物なしのセルに高さの値が入っていれば、前提が崩れているため停止する。"""
        dataframe = _building_existence_frame()
        dataframe.loc[3, BUILDING_HEIGHT_COLUMNS] = 0.0

        with pytest.raises(ValueError, match="補完していないのに建物なし: 1 件"):
            build_valid_population(
                dataframe,
                filter_columns=DEFAULT_FILTER_COLUMNS,
                lst_valid_ratio_threshold=0.5,
                required_mask_columns=resolve_required_mask_columns(DEFAULT_POPULATION_SOURCES),
            )
