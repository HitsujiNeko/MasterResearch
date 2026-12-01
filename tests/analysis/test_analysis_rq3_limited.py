"""src/analysis/analysis_rq3_limited.py（RQ3 Limitedエントリ）のテスト。

実データでのフルパイプライン実行（RF学習・SHAP計算等の重い処理）は動作確認
手順で扱い、ここでは薄いエントリとしての結線部分のみを対象とする:
CLI引数の解釈、出力パス解決、建物高さの補完、フィルタ条件の組み立て、
フィルタ脱落診断（filter_dropout）への結線。
cell_idデコード・ブロック割り当てそのもの（assign_canonical_blocks・
compute_block_cells）の正しさは tests/analysis/urban_params/test_canonical_grid.py
で検証する。`build_filtered_sample` はフィルタ脱落診断用のブロックIDを内側で
自ら計算するようになった（Spatial CV用のブロック割り当てとは対象母集団が別物で、
`main()` 側に残る）ため、ここでは「その結果を診断へ正しく結線しているか」
（`block_size_m` が `scale` の倍数でない場合に本関数の時点で例外になること等）
のみを対象とする。
観測ラベル生成・スケール検証・ランダム分割/Spatial CV学習パイプラインは
`src.common.analysis_runs` へ集約済みのため、tests/common/test_analysis_runs.py
で検証する（Rule of Two: Satellite Onlyと重複した実装をそちらへ抽出済み）。
例外として、results.json への実行パラメータ（run_parameters）と、results.json・
診断JSONへの来歴メタデータ（provenance）の記録は、合成データ・小規模設定
（決定木5本等）で main() を通して検証する。
"""

from __future__ import annotations

import hashlib
import importlib
import inspect
import json
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from matplotlib.figure import Figure
from sklearn.decomposition import PCA
from sklearn.preprocessing import StandardScaler

from src.analysis.analysis_rq3_limited import (
    ALL_CANDIDATE_FEATURE_COLUMNS,
    BASE_FEATURE_COLUMNS,
    BUILD_COVERAGE_COLUMN,
    BUILD_DENSITY_COLUMN,
    BUILDING_FOOTPRINT_FEATURE_COLUMNS,
    BUILDING_HEIGHT_COLUMNS,
    BUILDING_HEIGHT_MAX_COLUMN,
    BUILDING_HEIGHT_MEAN_COLUMN,
    BUILDING_HEIGHT_MODES,
    BUILDING_HEIGHT_PC1_COLUMN,
    BUILT_UP_INDEX_COLUMN,
    DEFAULT_BLOCK_SIZE_M,
    DEFAULT_BUILDING_HEIGHT_MODE,
    DEFAULT_DATASET_PATH,
    DEFAULT_OUTPUT_DIR,
    DEFAULT_POPULATION_SOURCES,
    DEFAULT_SCALE_M,
    DEFAULT_VARIABLE_SET,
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
    VEGETATION_COVERAGE_COLUMNS,
    VEGETATION_INDEX_COLUMN,
    VEGETATION_WATER_PC1_COLUMN,
    WATER_INDEX_MODES,
    AnalysisSample,
    FilteredSampleResult,
    RunSetup,
    add_building_height_pc1,
    add_standardized_pc1,
    add_vegetation_water_pc1,
    build_analysis_sample,
    build_candidate_correlation_frame,
    build_diagnostics_scope,
    build_filtered_sample,
    build_limited_filter_dropout,
    build_run_conditions,
    build_valid_population,
    drop_constant_features,
    fill_missing_building_heights,
    load_scenario_dataset,
    main,
    parse_arguments,
    prepare_run,
    resolve_auxiliary_mask_columns,
    resolve_building_height_columns,
    resolve_feature_columns,
    resolve_filter_columns,
    resolve_filter_dropout_column_groups,
    resolve_output_stem,
    resolve_required_mask_columns,
    resolve_spectral_columns,
    summarize_vegetation_shap,
)
from src.analysis.analysis_rq3_satellite_only import main as satellite_only_main
from src.analysis.analysis_rq3_satellite_only import (
    parse_arguments as parse_satellite_only_arguments,
)
from src.analysis.build_common_evaluation_set import draw_evaluation_cells
from src.analysis.urban_params.canonical_grid import make_cell_id
from src.common.analysis_dataset import (
    ANALYSIS_AREA_ROI,
    ANALYSIS_AREA_SURVEY,
    DEFAULT_REQUIRED_MASK_COLUMNS,
    IN_ANALYSIS_AREA_COLUMN,
    IN_ANALYSIS_AREA_SURVEY_COLUMN,
    LST_VALID_RATIO_COLUMN,
    analysis_area_title_part,
)
from src.common.analysis_runs import build_observation_label
from src.common.evaluation_cells import METADATA_OBSERVATION_KEY, save_evaluation_set
from src.common.regression_models import fit_linear_regression
from src.common.run_parameters import build_run_parameters_from_args

# 既定条件（--variable-set both / --population-source worldpop2020）の説明変数と、
# 非NULLを要求するフィルタ列。build_filtered_sample はモジュール定数ではなく引数で
# 列を受け取るため、テスト側で1度だけ解決して使い回す。
DEFAULT_FEATURE_COLUMNS = resolve_feature_columns(DEFAULT_VARIABLE_SET, DEFAULT_POPULATION_SOURCES)
DEFAULT_FILTER_COLUMNS = resolve_filter_columns()


class TestParseArguments:
    """parse_arguments のテスト。"""

    def test_defaults(self) -> None:
        """引数を指定しない場合、既定値が設定される。"""
        args = parse_arguments([])

        assert args.dataset_path == DEFAULT_DATASET_PATH
        assert args.output_dir == DEFAULT_OUTPUT_DIR
        assert args.scale == DEFAULT_SCALE_M
        assert args.lst_valid_ratio_threshold == pytest.approx(0.5)
        assert args.require_valid_gis_mask is False
        assert args.sample_size == 100_000
        assert args.random_state == 42
        assert args.cv_splits == 5
        assert args.block_size_m == DEFAULT_BLOCK_SIZE_M
        assert args.shap_sample_size == 2_000
        assert args.shap_background_size == 500
        assert args.rf_trees == 300

    def test_default_dataset_and_output_dir_share_observation(self) -> None:
        """既定の入力データセットと出力先が同じ観測日時を指す。

        片方だけを別の観測へ切り替えると、引数を省略した実行で別観測の結果が
        出力先に混在するため、両者の観測日時ラベルの一致を確かめる。
        """
        dataset_label = build_observation_label(DEFAULT_DATASET_PATH.stem)
        output_label = build_observation_label(DEFAULT_OUTPUT_DIR.name)

        # パターンが見つからないと入力がそのまま返るため、整形済みであることも確かめる
        assert dataset_label != DEFAULT_DATASET_PATH.stem
        assert dataset_label == output_label

    def test_overrides(self) -> None:
        """指定した引数で既定値を上書きできる。"""
        args = parse_arguments(
            [
                "--sample-size",
                "5000",
                "--block-size-m",
                "900",
                "--lst-valid-ratio-threshold",
                "0.8",
                "--require-valid-gis-mask",
            ]
        )

        assert args.sample_size == 5000
        assert args.block_size_m == 900
        assert args.lst_valid_ratio_threshold == pytest.approx(0.8)
        assert args.require_valid_gis_mask is True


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


def _quality_dataframe(n: int = 10) -> pd.DataFrame:
    """フィルタを全件通過する合成データセット（拡張後の全候補列 + 品質列）。

    値は列ごとに独立な変動を与える。全行同値にすると全列が定数列になり、
    `drop_constant_features` の検証が「定数列だけを落とす」ことの確認にならない。
    さらに、全列を同じ単調増加量（行番号由来の`step`）で作ると列どうしが完全な
    線形従属になり、`compute_vif` の補助回帰が決定係数1.0を返して全列のVIFが
    `inf` になる。これでは多重共線性の診断（本スクリプトの主目的）に対するテストが
    「有限のVIFを返す」ことを検証できないため、固定シードの乱数で列ごとに独立な
    変動を与え、再現性を保ちつつ有限のVIFが出る状態にする。
    """
    rng = np.random.default_rng(seed=20230707)

    def _values(base: float, spread: float) -> list[float]:
        """基準値のまわりに、他の列とは独立な変動を与えた列を作る。"""
        return (base + rng.normal(loc=0.0, scale=spread, size=n)).tolist()

    return pd.DataFrame(
        {
            "cell_id": range(n),
            IN_ANALYSIS_AREA_COLUMN: [1] * n,
            VALID_GIS_MASK_COLUMN: [1] * n,
            "BUILD_COV": _values(0.2, 0.03),
            "BUILD_DEN": _values(5.0, 1.0),
            "BUILD_H_MEAN": _values(10.0, 2.0),
            "BUILD_H_MAX": _values(15.0, 3.0),
            "ROAD_DEN": _values(50.0, 10.0),
            "ELEV_MEAN": _values(8.0, 2.0),
            "NDVI": _values(0.4, 0.05),
            "NDBI": _values(-0.1, 0.05),
            "NDWI": _values(0.2, 0.05),
            "LULC_WATER_COV": _values(0.05, 0.01),
            "LULC_TREE_COV": _values(0.10, 0.02),
            "LULC_CROP_COV": _values(0.60, 0.05),
            "LULC_BUILT_COV": _values(0.15, 0.03),
            "LULC_RANGE_COV": _values(0.05, 0.01),
            "LULC_WETLAND_COV": _values(0.03, 0.01),
            "LULC_BARE_COV": _values(0.02, 0.005),
            "NTL_MEAN": _values(12.0, 2.0),
            "POP_DEN_WORLDPOP2020": _values(100.0, 10.0),
            "POP_DEN_LANDSCAN2020": _values(120.0, 10.0),
            "POP_DEN_LANDSCAN2023": _values(130.0, 10.0),
            VALID_NTL_MASK_COLUMN: [1] * n,
            POPULATION_SOURCE_MASK_COLUMNS["worldpop2020"]: [1] * n,
            POPULATION_SOURCE_MASK_COLUMNS["landscan2020"]: [1] * n,
            POPULATION_SOURCE_MASK_COLUMNS["landscan2023"]: [1] * n,
            "LST": _values(35.0, 1.0),
            LST_VALID_RATIO_COLUMN: [0.9] * n,
            # 後から追加した列は末尾で乱数を引き、既存列の値を変えない。
            "MNDWI": _values(-0.3, 0.05),
        }
    )


class TestBuildFilteredSample:
    """build_filtered_sample のテスト（建物高さ補完→フィルタ→サンプリングの結線）。

    戻り値は FilteredSampleResult（sampled / dataset_filled_cell_count /
    population_size / population_filled_cell_count / sample_filled_cell_count）。
    """

    def test_uses_given_feature_columns_for_filtering(self) -> None:
        """渡された feature_columns とLSTの非NULLをフィルタ条件に使う。"""
        dataframe = _quality_dataframe()
        dataframe.loc[0, "NDVI"] = np.nan  # 投入した特徴量の1つがNULL -> 除外されるはず

        result = build_filtered_sample(
            dataframe,
            filter_columns=DEFAULT_FILTER_COLUMNS,
            lst_valid_ratio_threshold=0.5,
            sample_size=0,
            random_state=42,
        )

        assert len(result.sampled) == len(dataframe) - 1

    def test_uses_given_columns_not_a_module_constant(self) -> None:
        """モジュール定数ではなく、渡された列だけをフィルタ条件に使う。

        分光指数のみを渡した場合、土地被覆列が欠測していても母数が減らない。
        """
        dataframe = _quality_dataframe()
        dataframe.loc[0, "LULC_BUILT_COV"] = np.nan
        spectral_columns = resolve_feature_columns("spectral", DEFAULT_POPULATION_SOURCES)

        result = build_filtered_sample(
            dataframe,
            filter_columns=spectral_columns,
            lst_valid_ratio_threshold=0.5,
            sample_size=0,
            random_state=42,
        )

        assert len(result.sampled) == len(dataframe)

    def test_applies_filter_before_sampling(self) -> None:
        """フィルタで除外された行はサンプリング対象に含まれない
        （フィルタ→サンプリングの順序を検証する）。

        sample_size(3) をフィルタ後の行数(5) より小さくすることで、
        sample_dataset の「サンプルサイズが行数以上なら全件返す」分岐を
        通らせず、実際のランダムサンプリングを踏ませる。この上で、
        サンプリングで先に選ばれた行がフィルタ前の cell_id (0-4) を含んで
        いないことを検証すれば、呼び出し順序（フィルタ→サンプリング）が
        入れ替わる回帰を検出できる。
        """
        dataframe = _quality_dataframe(n=10)
        dataframe.loc[:4, IN_ANALYSIS_AREA_COLUMN] = 0  # cell_id 0-4 を対象外にする

        result = build_filtered_sample(
            dataframe,
            filter_columns=DEFAULT_FILTER_COLUMNS,
            lst_valid_ratio_threshold=0.5,
            sample_size=3,
            random_state=42,
        )

        assert len(result.sampled) == 3
        assert set(result.sampled["cell_id"]).issubset({5, 6, 7, 8, 9})

    def test_respects_lst_valid_ratio_threshold(self) -> None:
        """LST_VALID_RATIOのしきい値が正しく渡される。"""
        dataframe = _quality_dataframe()
        dataframe[LST_VALID_RATIO_COLUMN] = 0.3

        result = build_filtered_sample(
            dataframe,
            filter_columns=DEFAULT_FILTER_COLUMNS,
            lst_valid_ratio_threshold=0.5,
            sample_size=0,
            random_state=42,
        )

        assert len(result.sampled) == 0

    def test_default_required_mask_columns_ignore_valid_gis_mask(self) -> None:
        """既定（required_mask_columns未指定）ではVALID_GIS_MASKを課さない。

        主結果はVALID_GIS_MASK==0の行も残す方針（計画書の決定事項）のため、
        VALID_GIS_MASKを0にしても除外されないことを検証する。
        """
        dataframe = _quality_dataframe()
        dataframe.loc[0, VALID_GIS_MASK_COLUMN] = 0

        result = build_filtered_sample(
            dataframe,
            filter_columns=DEFAULT_FILTER_COLUMNS,
            lst_valid_ratio_threshold=0.5,
            sample_size=0,
            random_state=42,
        )

        assert len(result.sampled) == len(dataframe)

    def test_require_valid_gis_mask_excludes_zero_rows(self) -> None:
        """required_mask_columnsにVALID_GIS_MASKを追加すると==0の行が除外される
        （--require-valid-gis-mask指定時の感度分析の挙動）。
        """
        dataframe = _quality_dataframe()
        dataframe.loc[0, VALID_GIS_MASK_COLUMN] = 0

        result = build_filtered_sample(
            dataframe,
            filter_columns=DEFAULT_FILTER_COLUMNS,
            lst_valid_ratio_threshold=0.5,
            sample_size=0,
            random_state=42,
            required_mask_columns=(IN_ANALYSIS_AREA_COLUMN, VALID_GIS_MASK_COLUMN),
        )

        assert len(result.sampled) == len(dataframe) - 1

    def test_fills_building_heights_before_filtering(self) -> None:
        """呼び出し側が補完を挟まなくても、内部で建物高さの0補完を先に適用する
        （fill_missing_building_heightsとの呼び出し順序をこの関数に閉じ込める結線を検証する）。

        全行がフィルタを通過するデータのため、dataset_filled_cell_count・
        population_filled_cell_count・sample_filled_cell_countはすべて一致する
        （3者が乖離するケースは
        test_dataset_population_and_sample_fill_counts_differ_when_filter_excludes_filled_rows
        で検証する）。
        """
        dataframe = _quality_dataframe()
        dataframe.loc[0, "BUILD_COV"] = 0.0
        dataframe.loc[0, "BUILD_DEN"] = 0.0
        dataframe.loc[0, "BUILD_H_MEAN"] = np.nan
        dataframe.loc[0, "BUILD_H_MAX"] = np.nan

        result = build_filtered_sample(
            dataframe,
            filter_columns=DEFAULT_FILTER_COLUMNS,
            lst_valid_ratio_threshold=0.5,
            sample_size=0,
            random_state=42,
        )

        assert result.dataset_filled_cell_count == 1
        assert result.population_size == len(dataframe)
        assert result.population_filled_cell_count == 1
        assert result.sample_filled_cell_count == 1
        # 補完されていれば非NULLフィルタを通過し、除外されない。
        assert len(result.sampled) == len(dataframe)
        assert result.sampled.loc[result.sampled["cell_id"] == 0, "BUILD_H_MEAN"].iloc[0] == 0.0
        # 内部一時列（BUILDING_HEIGHT_FILLED_COLUMN）は最終的な戻り値に残さない。
        assert "_BUILDING_HEIGHT_FILLED" not in result.sampled.columns

    def test_dataset_population_and_sample_fill_counts_differ_when_filter_excludes_filled_rows(
        self,
    ) -> None:
        """補完対象セルがフィルタで除外される場合、dataset_filled_cell_count・
        population_filled_cell_count・sample_filled_cell_countは一致しない
        （3者が常に一致するとは限らないことを固定する回帰テスト。取り違えると
        研究成果の記述が実態と乖離するため）。
        """
        dataframe = _quality_dataframe(n=10)
        # cell_id 0: 建物高さを補完対象にする（BUILD_COV==0 かつBUILD_DEN==0 かつ高さNULL）。
        dataframe.loc[0, "BUILD_COV"] = 0.0
        dataframe.loc[0, "BUILD_DEN"] = 0.0
        dataframe.loc[0, "BUILD_H_MEAN"] = np.nan
        dataframe.loc[0, "BUILD_H_MAX"] = np.nan
        # cell_id 0 をIN_ANALYSIS_AREAで除外し、補完はされるがフィルタ後の母数にも
        # 最終サンプルにも残らない状態を作る。
        dataframe.loc[0, IN_ANALYSIS_AREA_COLUMN] = 0

        result = build_filtered_sample(
            dataframe,
            filter_columns=DEFAULT_FILTER_COLUMNS,
            lst_valid_ratio_threshold=0.5,
            sample_size=0,
            random_state=42,
        )

        assert result.dataset_filled_cell_count == 1
        assert result.population_size == len(dataframe) - 1  # cell_id 0 が除外される
        assert result.population_filled_cell_count == 0
        assert result.sample_filled_cell_count == 0

    def test_population_size_reflects_filtered_row_count_before_sampling(self) -> None:
        """population_sizeはサンプリング前のフィルタ後件数を反映する
        （sample_sizeでさらに間引かれた後の件数とは異なる）。
        """
        dataframe = _quality_dataframe(n=10)

        result = build_filtered_sample(
            dataframe,
            filter_columns=DEFAULT_FILTER_COLUMNS,
            lst_valid_ratio_threshold=0.5,
            sample_size=3,
            random_state=42,
        )

        assert result.population_size == 10
        assert len(result.sampled) == 3

    def test_filter_dropout_reflects_population_and_stage_counts(self) -> None:
        """filter_dropoutはfeature_columns由来の脱落を段階別母数として反映する
        （FilteredSampleResult.filter_dropoutへの結線を検証する）。
        """
        dataframe = _quality_dataframe(n=10)
        dataframe.loc[0, "NDVI"] = np.nan  # 1件を非NULL要求で除外する

        result = build_filtered_sample(
            dataframe,
            filter_columns=DEFAULT_FILTER_COLUMNS,
            lst_valid_ratio_threshold=0.5,
            sample_size=0,
            random_state=42,
        )
        stages = result.filter_dropout["stages"]

        assert stages["dataset_row_count"] == len(dataframe)
        # IN_ANALYSIS_AREA・LST・LST_VALID_RATIOは全行有効なため、
        # target_availableはdataset_row_countと一致する。
        assert stages["target_available"] == len(dataframe)
        # feature_complete（=population_size・=len(sampled)）はNDVI除外分だけ減る。
        assert stages["feature_complete"] == len(dataframe) - 1
        assert stages["feature_complete"] == result.population_size
        assert stages["sampled"] == len(result.sampled)
        assert result.filter_dropout["dropped_count"] == 1

    def test_raises_when_block_size_m_is_not_multiple_of_scale(self) -> None:
        """block_size_mがscaleの倍数でない場合、build_filtered_sampleの時点で例外にする。

        フィルタ脱落診断用のブロック割り当て（assign_canonical_blocks →
        compute_block_cells）を本関数が内包したことにより、この検証は
        `--diagnose-only` の早期returnより前倒しで発火するようになった
        （意図的な挙動変更。計画書「ブロック割り当ての前倒しに伴う挙動変更」参照）。
        """
        dataframe = _quality_dataframe()

        with pytest.raises(ValueError, match="倍数"):
            build_filtered_sample(
                dataframe,
                filter_columns=DEFAULT_FILTER_COLUMNS,
                lst_valid_ratio_threshold=0.5,
                sample_size=0,
                random_state=42,
                block_size_m=100,  # 既定scale（30）の倍数ではない
            )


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


class TestVariableSetArguments:
    """--variable-set / --population-source / --diagnose-only のCLI検証。"""

    def test_defaults(self) -> None:
        """既定は both / worldpop2020 単独 / 診断のみでない。"""
        args = parse_arguments([])

        assert args.variable_set == DEFAULT_VARIABLE_SET
        assert args.population_source == list(DEFAULT_POPULATION_SOURCES)
        assert args.diagnose_only is False

    def test_accepts_multiple_population_sources(self) -> None:
        """人口ソースは複数受け取れる（3版同時投入へ切り替えられるようにする）。"""
        args = parse_arguments(
            ["--population-source", "worldpop2020", "landscan2020", "landscan2023"]
        )

        assert args.population_source == ["worldpop2020", "landscan2020", "landscan2023"]

    def test_rejects_none_combined_with_other_sources(self) -> None:
        """none は他の値と併用できない（人口を投入するのかしないのかが定まらないため）。"""
        with pytest.raises(SystemExit):
            parse_arguments(["--population-source", "none", "worldpop2020"])

    def test_rejects_duplicated_population_sources(self) -> None:
        """同じ人口ソースの重複指定は拒否する（同一列の二重投入は完全共線になる）。"""
        with pytest.raises(SystemExit):
            parse_arguments(["--population-source", "worldpop2020", "worldpop2020"])

    def test_rejects_unknown_variable_set(self) -> None:
        """対応外の変数セットはargparseの段階で拒否する。"""
        with pytest.raises(SystemExit):
            parse_arguments(["--variable-set", "unknown"])

    def test_building_height_defaults_to_the_adopted_mode(self) -> None:
        """--building-height の既定は採用構成（mean）である。

        建物高さ3構成の比較の結果、平均高さ1列を投入する構成を採用した。既定を
        固定しておくことで、以後のランが既定のまま共線性を持ち込まないようにする。
        """
        args = parse_arguments([])

        assert args.building_height == DEFAULT_BUILDING_HEIGHT_MODE
        assert DEFAULT_BUILDING_HEIGHT_MODE == "mean"

    @pytest.mark.parametrize("building_height_mode", ["both", "mean", "max", "pc1"])
    def test_accepts_every_building_height_mode(self, building_height_mode: str) -> None:
        """4構成すべてをCLIから指定できる。"""
        args = parse_arguments(["--building-height", building_height_mode])

        assert args.building_height == building_height_mode

    def test_rejects_unknown_building_height_mode(self) -> None:
        """対応外の建物高さ構成はargparseの段階で拒否する。"""
        with pytest.raises(SystemExit):
            parse_arguments(["--building-height", "median"])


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


class TestBuildCandidateCorrelationFrame:
    """build_candidate_correlation_frame のテスト。"""

    def test_targets_all_candidate_columns_not_the_model_features(self) -> None:
        """相関行列の対象は変数セットに依らず全候補列である。

        人口3版どうし・参照クラスを含む土地被覆7クラス全部のように、特定の
        変数セットには同時に入らない組み合わせも診断対象に含める。
        """
        dataframe = _quality_dataframe()

        frame, missing = build_candidate_correlation_frame(dataframe)

        assert list(frame.columns) == ALL_CANDIDATE_FEATURE_COLUMNS
        assert missing == []
        assert LULC_REFERENCE_COLUMN in frame.columns
        assert {
            "POP_DEN_WORLDPOP2020",
            "POP_DEN_LANDSCAN2020",
            "POP_DEN_LANDSCAN2023",
        }.issubset(set(frame.columns))

    def test_drops_rows_with_missing_candidate_values(self) -> None:
        """候補列に欠測を含む行は落とす（ペアワイズ削除で母数が揃わなくなるため）。"""
        dataframe = _quality_dataframe(n=10)
        dataframe.loc[0, "LULC_CROP_COV"] = np.nan

        frame, _ = build_candidate_correlation_frame(dataframe)

        assert len(frame) == 9

    def test_reports_candidate_columns_absent_from_dataset(self) -> None:
        """データセットに無い候補列は結果から外し、名前を報告する。"""
        dataframe = _quality_dataframe().drop(columns=["NTL_MEAN"])

        frame, missing = build_candidate_correlation_frame(dataframe)

        assert "NTL_MEAN" not in frame.columns
        assert missing == ["NTL_MEAN"]


class TestSummarizeVegetationShap:
    """summarize_vegetation_shap のテスト。"""

    def test_sums_mean_abs_shap_of_vegetation_classes(self) -> None:
        """樹林・草地低木の平均絶対SHAP値を合算する（SHAP値は加法的）。"""
        mean_abs_shap = {
            "LULC_TREE_COV": 0.4,
            "LULC_RANGE_COV": 0.1,
            "LULC_BUILT_COV": 0.9,
        }

        result = summarize_vegetation_shap(mean_abs_shap, list(mean_abs_shap))

        assert result is not None
        assert result["columns"] == VEGETATION_COVERAGE_COLUMNS
        assert result["excluded_columns"] == []
        assert result["mean_abs_shap_sum"] == pytest.approx(0.5)

    def test_returns_none_when_no_vegetation_column_in_model(self) -> None:
        """分光指数のみの構成では合算する対象が無いため None を返す。"""
        spectral = resolve_feature_columns("spectral", DEFAULT_POPULATION_SOURCES)
        mean_abs_shap = dict.fromkeys(spectral, 0.1)

        assert summarize_vegetation_shap(mean_abs_shap, spectral) is None

    def test_reports_excluded_columns_when_partially_present(self) -> None:
        """一部の植生クラスだけが投入されている場合、欠けた列名を記録する
        （定数列として除外されたケースを合算結果から追えるようにする）。
        """
        mean_abs_shap = {"LULC_TREE_COV": 0.4}

        result = summarize_vegetation_shap(mean_abs_shap, ["LULC_TREE_COV"])

        assert result is not None
        assert result["columns"] == ["LULC_TREE_COV"]
        assert result["excluded_columns"] == ["LULC_RANGE_COV"]
        assert result["mean_abs_shap_sum"] == pytest.approx(0.4)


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


class TestResolveFilterDropoutColumnGroups:
    """resolve_filter_dropout_column_groups のテスト。

    `summarize_filter_dropout` は `summary_columns` と `column_groups` の列集合が
    完全に一致することを検証するため、ここでの分類結果はその前提を満たしている
    必要がある（`test_every_filter_column_is_classified_exactly_once` で固定する）。
    """

    def test_classifies_building_height_and_leaves_population_and_nighttime_light_empty(
        self,
    ) -> None:
        """建物高さの列は対応する要因グループへ分類し、人口・夜間光は常に空になる。

        人口・夜間光は `resolve_filter_columns` に含まれなくなった
        （有効域品質列で判定する方針への変更）ため、この2グループへ分類される列は
        存在しない（`resolve_filter_columns` のdocstring参照）。
        """
        filter_columns = resolve_filter_columns()

        groups = resolve_filter_dropout_column_groups(filter_columns)

        assert groups["building_height"] == list(BUILDING_HEIGHT_COLUMNS)
        assert groups["population"] == []
        assert groups["nighttime_light"] == []

    def test_other_group_contains_remaining_columns(self) -> None:
        """建物高さのいずれにも属さない列は"other"にまとまる。"""
        filter_columns = resolve_filter_columns()

        groups = resolve_filter_dropout_column_groups(filter_columns)

        assert "NDVI" in groups["other"]
        assert "ELEV_MEAN" in groups["other"]
        assert "LULC_BUILT_COV" in groups["other"]
        assert "BUILD_H_MEAN" not in groups["other"]

    def test_every_filter_column_is_classified_exactly_once(self) -> None:
        """全フィルタ列がいずれか1つのグループにのみ分類される
        （重複所属・分類漏れが無いこと。summarize_filter_dropoutのcolumn_groups
        検証を満たすための前提を固定する）。
        """
        filter_columns = resolve_filter_columns()

        groups = resolve_filter_dropout_column_groups(filter_columns)

        classified = [column for columns in groups.values() for column in columns]
        assert sorted(classified) == sorted(filter_columns)
        assert len(classified) == len(set(classified))


class TestPopulationIsEqualAcrossVariableSets:
    """変数セットを変えてもフィルタ後の母数が変わらないことの回帰テスト。"""

    def test_same_row_count_for_every_variable_set(self) -> None:
        """分光指数がすべてNULLのセルは、どの変数セットでも同じように除外される。"""
        dataframe = _quality_dataframe(n=10)
        # 雲マスク由来の欠測を模す（VALID_SATELLITE_MASK == 0 に相当する状態）。
        for column in SPECTRAL_FEATURE_COLUMNS:
            dataframe.loc[0, column] = np.nan

        filter_columns = resolve_filter_columns()
        row_counts = set()
        for variable_set in ("spectral", "coverage", "both"):
            result = build_filtered_sample(
                dataframe,
                filter_columns=filter_columns,
                lst_valid_ratio_threshold=0.5,
                sample_size=0,
                random_state=42,
            )
            row_counts.add(len(result.sampled))
            # 投入列は構成ごとに変わるが、母数には影響しない。
            assert len(resolve_feature_columns(variable_set, DEFAULT_POPULATION_SOURCES)) > 0

        assert row_counts == {len(dataframe) - 1}

    def test_coverage_would_leak_cloudy_cells_without_the_fix(self) -> None:
        """投入列でフィルタすると coverage だけ母数が増えることを示す（退行の検出）。

        修正の効果を測るため、あえて coverage の投入列でフィルタした場合と比較する。
        両者の母数が一致してしまうと、この回帰テストは意味を失う。
        """
        dataframe = _quality_dataframe(n=10)
        for column in SPECTRAL_FEATURE_COLUMNS:
            dataframe.loc[0, column] = np.nan

        with_fix = build_filtered_sample(
            dataframe,
            filter_columns=resolve_filter_columns(),
            lst_valid_ratio_threshold=0.5,
            sample_size=0,
            random_state=42,
        )
        without_fix = build_filtered_sample(
            dataframe,
            filter_columns=resolve_feature_columns("coverage", DEFAULT_POPULATION_SOURCES),
            lst_valid_ratio_threshold=0.5,
            sample_size=0,
            random_state=42,
        )

        assert len(with_fix.sampled) == len(dataframe) - 1
        assert len(without_fix.sampled) == len(dataframe)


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


# 来歴を検証するためのダミーの入力ファイルの中身（ハッシュの期待値を計算できるよう固定する）
DUMMY_DATASET_BYTES = b"dummy geopackage for provenance test"

# build_provenance が返す来歴のトップレベルキー
PROVENANCE_KEYS = {
    "script",
    "executed_at",
    "python_version",
    "platform",
    "git",
    "code",
    "packages",
    "inputs",
}


def _write_dummy_dataset(
    tmp_path: Path, dataset_name: str = "dataset_limited_dummy_hanoi_30m.gpkg"
) -> Path:
    """main() に渡すダミーのデータセットファイルを書き出してパスを返す。

    データ読込（load_analysis_dataset）は合成データへ差し替えるが、来歴
    （provenance）は入力ファイルの実体をハッシュするため、中身を固定した
    ファイルを置く。

    Args:
        tmp_path: pytest の一時ディレクトリ。
        dataset_name: ファイル名（既定は観測日時を含まない名前）。
    Returns:
        ダミーのデータセットGeoPackageのパス（ファイル名は30mの命名規則に従う）。
    """
    dataset_path = tmp_path / dataset_name
    dataset_path.write_bytes(DUMMY_DATASET_BYTES)
    return dataset_path


def _assert_dataset_provenance(provenance: dict[str, object]) -> None:
    """来歴のキー構成・script名・入力（データセット1件とそのハッシュ）を検証する。

    Args:
        provenance: 結果JSONから読み込んだ `provenance` の値。
    """
    assert set(provenance) == PROVENANCE_KEYS
    assert provenance["script"] == "src.analysis.analysis_rq3_limited"
    # VIF の計算に使う statsmodels の版も残す
    assert "statsmodels" in provenance["packages"]
    inputs = provenance["inputs"]
    assert len(inputs) == 1
    assert inputs[0]["path"].endswith("dataset_limited_dummy_hanoi_30m.gpkg")
    assert inputs[0]["sha256"] == hashlib.sha256(DUMMY_DATASET_BYTES).hexdigest()


class TestMainDiagnoseOnly:
    """main() に新規追加した2つのロジックを検証する
    （フィルタ列欠損時のValueError送出、--diagnose-only指定時のモデル学習・SHAP省略）。

    データ読込（load_analysis_dataset）だけを合成データへ差し替え、実データや
    実GeoPackageは使わない（薄いエントリとしての結線部分のみを対象とする方針は
    本ファイル冒頭のdocstring参照）。
    """

    def _run_argv(self, dataset_path: Path, output_dir: Path, *extra_args: str) -> list[str]:
        """main() が読むCLI引数を組み立てる（--diagnose-onlyを常に含める）。"""
        return [
            "analysis_rq3_limited.py",
            "--dataset-path",
            str(dataset_path),
            "--output-dir",
            str(output_dir),
            "--diagnose-only",
            *extra_args,
        ]

    def test_missing_filter_column_raises(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """フィルタに必要な列がデータセットに存在しない場合、ValueErrorを送出する。

        既定の --population-source（worldpop2020）が要求する列を合成データから
        落とすことで、main() の「フィルタに必要な列がデータセットに存在しません」
        検証（load_analysis_dataset の直後、build_filtered_sample の前）を踏ませる。
        """
        dataframe = _quality_dataframe().drop(columns=["POP_DEN_WORLDPOP2020"])
        monkeypatch.setattr(
            "src.analysis.analysis_rq3_limited.load_analysis_dataset",
            lambda *args, **kwargs: dataframe,
        )
        dataset_path = _write_dummy_dataset(tmp_path)
        output_dir = tmp_path / "output"
        monkeypatch.setattr(sys, "argv", self._run_argv(dataset_path, output_dir))

        with pytest.raises(ValueError, match="POP_DEN_WORLDPOP2020"):
            main()

    def test_diagnose_only_skips_modeling_and_writes_diagnostics(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """--diagnose-only指定時、モデル学習・SHAPを実行せず診断結果のみを保存する。

        モデル学習・SHAP関数を「呼ばれたら失敗」に差し替えることで、main() の
        `args.diagnose_only` による早期return分岐が実際に効いていること
        （後続のモデル学習コードへ進まないこと）を確認する。
        """
        dataframe = _quality_dataframe(n=20)
        monkeypatch.setattr(
            "src.analysis.analysis_rq3_limited.load_analysis_dataset",
            lambda *args, **kwargs: dataframe,
        )

        def _fail_if_called(*args: object, **kwargs: object) -> None:
            raise AssertionError("--diagnose-only指定時にモデル学習・SHAPが呼ばれてはならない")

        monkeypatch.setattr(
            "src.analysis.analysis_rq3_limited.run_random_split_models", _fail_if_called
        )
        monkeypatch.setattr(
            "src.analysis.analysis_rq3_limited.run_spatial_cv_models", _fail_if_called
        )
        monkeypatch.setattr(
            "src.analysis.analysis_rq3_limited.compute_shap_outputs", _fail_if_called
        )

        dataset_path = _write_dummy_dataset(tmp_path)
        output_dir = tmp_path / "output"
        monkeypatch.setattr(
            sys,
            "argv",
            self._run_argv(dataset_path, output_dir, "--variable-set", "spectral"),
        )

        main()

        diagnostics_files = list(output_dir.glob("*_diagnostics.json"))
        assert len(diagnostics_files) == 1
        diagnostics = json.loads(diagnostics_files[0].read_text(encoding="utf-8"))
        assert diagnostics["scenario"] == "Limited"
        assert diagnostics["mode"] == "diagnose_only"
        assert diagnostics["variable_set"] == "spectral"
        assert diagnostics["sample_size"] == len(dataframe)
        assert diagnostics["population_size"] == len(dataframe)
        assert "vif" in diagnostics
        assert "correlation_pearson_csv" in diagnostics["outputs"]
        # 診断JSONも数値の出典になるため来歴を持つ。実行パラメータは持たない。
        _assert_dataset_provenance(diagnostics["provenance"])
        assert "run_parameters" not in diagnostics
        # モデル学習・SHAP由来の結果ファイルは存在しない（診断のみで終了した証跡）。
        assert not list(output_dir.glob("*_results.json"))

    def test_diagnose_only_output_includes_filter_dropout(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """--diagnose-only の出力に filter_dropout キーが含まれる
        （FilteredSampleResult.filter_dropout を diagnose_only のJSONへ結線した
        ことの確認）。diagnose_only のJSONは building_height_fill を持たないため、
        Limited固有のキー名への言及（note）はここでは付与しない。
        """
        dataframe = _quality_dataframe(n=20)
        monkeypatch.setattr(
            "src.analysis.analysis_rq3_limited.load_analysis_dataset",
            lambda *args, **kwargs: dataframe,
        )
        dataset_path = _write_dummy_dataset(tmp_path)
        output_dir = tmp_path / "output"
        monkeypatch.setattr(sys, "argv", self._run_argv(dataset_path, output_dir))

        main()

        diagnostics_files = list(output_dir.glob("*_diagnostics.json"))
        diagnostics = json.loads(diagnostics_files[0].read_text(encoding="utf-8"))

        assert "filter_dropout" in diagnostics
        assert diagnostics["filter_dropout"]["stages"]["feature_complete"] == len(dataframe)
        assert diagnostics["filter_dropout"]["base_stage"] == "target_available"
        assert "building_height_fill" not in diagnostics
        assert "building_height_fill" not in diagnostics["filter_dropout"]["note"]

    def test_both_mode_records_no_component_diagnostics(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """both では主成分の診断情報を持たず、出力名にも建物高さは現れない。

        出力名の省略基準は既定値ではなく both という値であるため、既定が mean へ
        変わった後も both のランの出力名は `_bh_` 無しのまま動かない。これにより
        ラン1〜10 の既存の出力ファイルと衝突しない。
        """
        dataframe = _quality_dataframe(n=20)
        monkeypatch.setattr(
            "src.analysis.analysis_rq3_limited.load_analysis_dataset",
            lambda *args, **kwargs: dataframe,
        )
        dataset_path = _write_dummy_dataset(tmp_path)
        output_dir = tmp_path / "output"
        monkeypatch.setattr(
            sys, "argv", self._run_argv(dataset_path, output_dir, "--building-height", "both")
        )

        main()

        diagnostics_files = list(output_dir.glob("*_diagnostics.json"))
        assert len(diagnostics_files) == 1
        assert "_bh_" not in diagnostics_files[0].name
        diagnostics = json.loads(diagnostics_files[0].read_text(encoding="utf-8"))
        assert diagnostics["building_height_mode"] == "both"
        assert "building_height_pc1" not in diagnostics
        assert set(BUILDING_HEIGHT_COLUMNS).issubset(set(diagnostics["features"]))

    def test_default_run_uses_the_adopted_mode_and_names_the_output(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """引数を指定しないランは採用構成（mean）で走り、出力名に `_bh_mean` が付く。"""
        dataframe = _quality_dataframe(n=20)
        monkeypatch.setattr(
            "src.analysis.analysis_rq3_limited.load_analysis_dataset",
            lambda *args, **kwargs: dataframe,
        )
        dataset_path = _write_dummy_dataset(tmp_path)
        output_dir = tmp_path / "output"
        monkeypatch.setattr(sys, "argv", self._run_argv(dataset_path, output_dir))

        main()

        diagnostics_files = list(output_dir.glob("*_diagnostics.json"))
        assert len(diagnostics_files) == 1
        assert "_bh_mean_" in diagnostics_files[0].name
        diagnostics = json.loads(diagnostics_files[0].read_text(encoding="utf-8"))
        assert diagnostics["building_height_mode"] == "mean"
        assert BUILDING_HEIGHT_MEAN_COLUMN in diagnostics["features"]
        assert BUILDING_HEIGHT_MAX_COLUMN not in diagnostics["features"]
        # 既定を変えてもフィルタ列は2列のままで、母数は変わらない。
        assert set(BUILDING_HEIGHT_COLUMNS).issubset(set(diagnostics["filter_columns"]))

    def test_pc1_mode_swaps_the_model_columns_but_not_the_sample(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """pc1構成では合成列を投入しつつ、フィルタ列・相関行列の対象は据え置く。

        標本統制（フィルタ列は2列とも要求）と、相関行列の比較可能性
        （対象列は拡張後の全候補列のまま・合成列を含めない）を同時に固定する。
        """
        dataframe = _quality_dataframe(n=20)
        monkeypatch.setattr(
            "src.analysis.analysis_rq3_limited.load_analysis_dataset",
            lambda *args, **kwargs: dataframe,
        )
        dataset_path = _write_dummy_dataset(tmp_path)
        output_dir = tmp_path / "output"
        monkeypatch.setattr(
            sys,
            "argv",
            self._run_argv(dataset_path, output_dir, "--building-height", "pc1"),
        )

        main()

        diagnostics_files = list(output_dir.glob("*_diagnostics.json"))
        assert len(diagnostics_files) == 1
        assert diagnostics_files[0].name.startswith("dataset_limited_dummy_hanoi_30m_both_bh_pc1_")
        diagnostics = json.loads(diagnostics_files[0].read_text(encoding="utf-8"))

        assert diagnostics["building_height_mode"] == "pc1"
        # モデルへ投入するのは合成列のみ（元の2列は入らない）。
        assert BUILDING_HEIGHT_PC1_COLUMN in diagnostics["features"]
        assert not set(BUILDING_HEIGHT_COLUMNS) & set(diagnostics["features"])
        assert BUILDING_HEIGHT_PC1_COLUMN in diagnostics["vif"]
        # フィルタは構成に依らず元の2列とも非NULLを要求する（標本統制）。
        assert set(BUILDING_HEIGHT_COLUMNS).issubset(set(diagnostics["filter_columns"]))
        assert BUILDING_HEIGHT_PC1_COLUMN not in diagnostics["filter_columns"]
        # 相関行列の対象列は構成に依らず一定（合成列は加えない）。
        correlation_columns = diagnostics["diagnostics_scope"]["correlation_columns"]
        assert BUILDING_HEIGHT_PC1_COLUMN not in correlation_columns
        assert set(BUILDING_HEIGHT_COLUMNS).issubset(set(correlation_columns))
        # 主成分の向き・寄与率は解釈に直結するため診断のみの実行でも残す。
        component = diagnostics["building_height_pc1"]
        assert component["fit_row_count"] == len(dataframe)
        assert component["loadings"][BUILDING_HEIGHT_MEAN_COLUMN] > 0
        assert 0.0 < component["explained_variance_ratio"] <= 1.0

    @pytest.mark.parametrize(
        ("building_height_mode", "expected_column"),
        [("mean", BUILDING_HEIGHT_MEAN_COLUMN), ("max", BUILDING_HEIGHT_MAX_COLUMN)],
    )
    def test_single_column_modes_keep_the_sample_control(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        building_height_mode: str,
        expected_column: str,
    ) -> None:
        """mean / max は片方だけを投入するが、母数はどの構成でも変わらない。"""
        dataframe = _quality_dataframe(n=20)
        monkeypatch.setattr(
            "src.analysis.analysis_rq3_limited.load_analysis_dataset",
            lambda *args, **kwargs: dataframe,
        )
        dataset_path = _write_dummy_dataset(tmp_path)
        output_dir = tmp_path / "output"
        monkeypatch.setattr(
            sys,
            "argv",
            self._run_argv(dataset_path, output_dir, "--building-height", building_height_mode),
        )

        main()

        diagnostics_files = list(output_dir.glob("*_diagnostics.json"))
        assert len(diagnostics_files) == 1
        diagnostics = json.loads(diagnostics_files[0].read_text(encoding="utf-8"))

        assert diagnostics["features"].count(expected_column) == 1
        assert len([c for c in diagnostics["features"] if c in BUILDING_HEIGHT_COLUMNS]) == 1
        assert set(BUILDING_HEIGHT_COLUMNS).issubset(set(diagnostics["filter_columns"]))
        assert diagnostics["population_size"] == len(dataframe)


# main() が保存する図のファイル名の末尾（図の控えが働いていることの確認に使う）
EXPECTED_FIGURE_SUFFIXES = (
    "_correlation_pearson.png",
    "_correlation_spearman.png",
    "_model_comparison.png",
    "_feature_importance.png",
    "_spatial_cv.png",
    "_shap_summary.png",
    "_shap_bar.png",
)


def _capture_saved_figure_titles(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[str]]:
    """保存される図のタイトルを、実際の保存処理を通したまま控える。

    図を描く関数の引数ではなく保存時の図を見るため、範囲を渡し忘れた図も検出できる。

    Args:
        monkeypatch: pytest の monkeypatch。

    Returns:
        ファイル名をキー、図の全タイトルを値とする辞書（main() 実行後に埋まる）。
    """
    original_savefig = Figure.savefig
    saved_titles: dict[str, list[str]] = {}

    def recording_savefig(figure: Figure, fname: object, *args: object, **kwargs: object) -> None:
        titles = [axis.get_title() for axis in figure.axes]
        saved_titles[Path(str(fname)).name] = [*titles, figure.get_suptitle()]
        original_savefig(figure, fname, *args, **kwargs)

    monkeypatch.setattr(Figure, "savefig", recording_savefig)
    return saved_titles


def _capture_model_run_arguments(
    monkeypatch: pytest.MonkeyPatch, module_name: str
) -> dict[str, dict[str, object]]:
    """モデル実行関数を元の処理を呼ぶラッパーへ差し替え、実際に渡された引数を控える。

    記録値（run_parameters）と、学習に実際に使われた値との一致を検証するために使う。

    Args:
        monkeypatch: pytest の monkeypatch。
        module_name: 差し替え対象の関数を import している分析スクリプトのモジュール名。

    Returns:
        関数名をキー、束縛済みの引数辞書を値とする辞書（main() 実行後に埋まる）。
    """
    module = importlib.import_module(module_name)
    captured: dict[str, dict[str, object]] = {}

    for function_name in ("run_random_split_models", "run_spatial_cv_models"):
        original = getattr(module, function_name)
        signature = inspect.signature(original)

        def wrapper(*args, _original=original, _signature=signature, _name=function_name, **kwargs):
            captured[_name] = dict(_signature.bind(*args, **kwargs).arguments)
            return _original(*args, **kwargs)

        monkeypatch.setattr(module, function_name, wrapper)
    return captured


class TestMainRunParameters:
    """main()（フル実行）が results.json へ実行パラメータ（run_parameters）を記録することの検証。

    データ読込（load_analysis_dataset）だけを合成データへ差し替え、決定木本数・
    SHAP件数を小さくしてフルパイプラインを実行する（実データは使わない）。
    `_quality_dataframe` の `cell_id` は連番（全行が同一ブロック）のため、Spatial CV
    のfoldを組めるよう30セル（900m）間隔の列へ置き直す。
    """

    def _run_main(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *extra_args: str
    ) -> dict[str, object]:
        """合成データで main() を実行し、保存された results.json を読み込んで返す。"""
        n = 200
        dataframe = _quality_dataframe(n=n)
        dataframe["cell_id"] = make_cell_id(np.zeros(n, dtype=np.int64), np.arange(n) * 30)
        # --analysis-area survey でも同じ合成データを使えるよう、全行を測量GIS範囲内にする
        dataframe[IN_ANALYSIS_AREA_SURVEY_COLUMN] = 1
        monkeypatch.setattr(
            "src.analysis.analysis_rq3_limited.load_analysis_dataset",
            lambda *args, **kwargs: dataframe,
        )
        dataset_path = _write_dummy_dataset(tmp_path)
        output_dir = tmp_path / "output"
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "analysis_rq3_limited.py",
                "--dataset-path",
                str(dataset_path),
                "--output-dir",
                str(output_dir),
                "--sample-size",
                "0",
                "--rf-trees",
                "5",
                "--shap-sample-size",
                "10",
                "--shap-background-size",
                "10",
                # 記録の検証が目的のため、特徴量の少ない構成でSHAP図の生成時間を抑える
                "--variable-set",
                "spectral",
                *extra_args,
            ],
        )

        main()

        result_files = list(output_dir.glob("*_results.json"))
        assert len(result_files) == 1
        return json.loads(result_files[0].read_text(encoding="utf-8"))

    def test_records_run_parameters_from_cli(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """--random-state・--rf-trees 等の指定値が run_parameters にそのまま記録され、
        既存のトップレベルキー（sample_size・lst_valid_ratio_threshold 等）も残る。
        """
        captured = _capture_model_run_arguments(monkeypatch, "src.analysis.analysis_rq3_limited")
        result = self._run_main(monkeypatch, tmp_path, "--random-state", "7")

        run_parameters = result["run_parameters"]
        assert run_parameters["random_state"] == 7
        assert run_parameters["rf_trees"] == 5
        assert run_parameters["requested_sample_size"] == 0
        assert run_parameters["scale_m"] == DEFAULT_SCALE_M
        assert run_parameters["requested_shap_sample_size"] == 10
        assert run_parameters["requested_shap_background_size"] == 10

        # 記録値が、学習に実際に渡された値と一致する（記録側と使用側の乖離を検出する）
        for function_name in ("run_random_split_models", "run_spatial_cv_models"):
            used = captured[function_name]
            assert used["random_state"] == run_parameters["random_state"]
            assert used["rf_trees"] == run_parameters["rf_trees"]
        assert result["sample_size"] == 200
        assert result["lst_valid_ratio_threshold"] == pytest.approx(0.5)
        assert result["spatial_cv"]["cv_splits"] == 5
        assert result["spatial_cv"]["block_definition"]["block_size_m"] == DEFAULT_BLOCK_SIZE_M

    def test_records_provenance_with_dataset_hash(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """results.json に来歴（provenance）が付与され、入力はデータセット1件でハッシュが
        実体と一致する（Satellite Only のテストも同じキー集合を確認し、シナリオ間の
        一致を担保する）。
        """
        result = self._run_main(monkeypatch, tmp_path)

        _assert_dataset_provenance(result["provenance"])

    def test_survey_run_shows_area_in_every_figure_title(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """survey ランは、保存するすべての図のタイトルに範囲を表示する。"""
        saved_titles = _capture_saved_figure_titles(monkeypatch)
        self._run_main(monkeypatch, tmp_path, "--analysis-area", ANALYSIS_AREA_SURVEY)

        for suffix in EXPECTED_FIGURE_SUFFIXES:
            assert any(name.endswith(suffix) for name in saved_titles), suffix
        assert any("_shap_dependence_" in name for name in saved_titles)
        area_part = analysis_area_title_part(ANALYSIS_AREA_SURVEY)
        for name, titles in saved_titles.items():
            assert any(area_part in title for title in titles), name

    def test_roi_run_does_not_show_area_in_figure_titles(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """roi ランのタイトルは範囲を付けず、観測ラベルを保つ（既存の図との互換）。"""
        saved_titles = _capture_saved_figure_titles(monkeypatch)
        self._run_main(monkeypatch, tmp_path)

        comparison_name = next(
            name for name in saved_titles if name.endswith("_model_comparison.png")
        )
        observation_label = build_observation_label(
            comparison_name.removesuffix("_model_comparison.png")
        )
        area_part = analysis_area_title_part(ANALYSIS_AREA_SURVEY)
        for name, titles in saved_titles.items():
            assert not any(area_part in title for title in titles), name
            # Spatial CV 図のタイトルは、もともと観測ラベルを持たない
            if not name.endswith("_spatial_cv.png"):
                assert any(observation_label in title for title in titles), name


class TestRunParametersConsistencyAcrossScenarios:
    """Satellite Only と Limited で run_parameters のキー・階層・既定値が一致することの検証。"""

    def test_same_keys_and_defaults_as_satellite_only(self) -> None:
        """既定のCLI引数から作った run_parameters が両シナリオで完全に一致する。

        値の型も含めて比較し、階層（フラットな辞書）とキー名の一致を保証する。
        """
        limited = build_run_parameters_from_args(parse_arguments([]))
        satellite_only = build_run_parameters_from_args(parse_satellite_only_arguments([]))

        assert limited == satellite_only
        assert {key: type(value) for key, value in limited.items()} == {
            key: type(value) for key, value in satellite_only.items()
        }
        assert limited["random_state"] == 42
        assert limited["rf_trees"] == 300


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
        monkeypatch.setattr("src.analysis.analysis_rq3_limited.DEFAULT_WATER_INDEX_MODE", "mndwi")

        assert self._stem("both", "ndwi") == f"{self._STEM}_both_bh_mean"
        assert self._stem("both", "mndwi") == f"{self._STEM}_both_bh_mean_wi_mndwi"


class TestWaterIndexArguments:
    """--water-index のCLI検証。"""

    @pytest.mark.parametrize("variable_set", ["both", "spectral"])
    def test_defaults_to_the_adopted_mode_when_spectral_block_is_used(
        self, variable_set: str
    ) -> None:
        """分光指数を投入する変数セットで省略した場合は既定（採用構成 none）になる。"""
        args = parse_arguments(["--variable-set", variable_set])

        assert args.water_index == DEFAULT_WATER_INDEX_MODE

    def test_coverage_has_no_water_index(self) -> None:
        """coverage で省略した場合は None（水指数の構成を持たない）。"""
        args = parse_arguments(["--variable-set", "coverage"])

        assert args.water_index is None

    @pytest.mark.parametrize("water_index_mode", ["ndwi", "none", "pc1", "mndwi"])
    def test_rejects_explicit_water_index_with_coverage(self, water_index_mode: str) -> None:
        """coverage と --water-index の明示的な併用は拒否する（誤った構成の実行を防ぐ）。

        ndwi を明示した場合も拒否する。値ではなく指定の有無で判定するため、既定を
        変えても coverage の既存コマンド（--water-index 無し）は通り続ける。
        """
        with pytest.raises(SystemExit):
            parse_arguments(["--variable-set", "coverage", "--water-index", water_index_mode])

    @pytest.mark.parametrize("water_index_mode", ["ndwi", "none", "pc1", "mndwi"])
    def test_accepts_every_water_index_mode(self, water_index_mode: str) -> None:
        """4構成すべてをCLIから指定できる。"""
        args = parse_arguments(["--water-index", water_index_mode])

        assert args.water_index == water_index_mode

    def test_rejects_unknown_water_index_mode(self) -> None:
        """対応外の構成はargparseの段階で拒否する。"""
        with pytest.raises(SystemExit):
            parse_arguments(["--water-index", "awei"])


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


class TestMainWaterIndex:
    """main() の --water-index の結線（診断のみの実行で検証する）。"""

    def _run(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        dataframe: pd.DataFrame,
        *extra_args: str,
    ) -> tuple[dict[str, object], str]:
        """合成データで --diagnose-only を実行し、診断JSONとそのファイル名を返す。"""
        monkeypatch.setattr(
            "src.analysis.analysis_rq3_limited.load_analysis_dataset",
            lambda *args, **kwargs: dataframe,
        )
        dataset_path = _write_dummy_dataset(tmp_path)
        output_dir = tmp_path / "output"
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "analysis_rq3_limited.py",
                "--dataset-path",
                str(dataset_path),
                "--output-dir",
                str(output_dir),
                "--diagnose-only",
                *extra_args,
            ],
        )

        main()

        diagnostics_files = list(output_dir.glob("*_diagnostics.json"))
        assert len(diagnostics_files) == 1
        diagnostics = json.loads(diagnostics_files[0].read_text(encoding="utf-8"))
        return diagnostics, diagnostics_files[0].name

    def test_default_run_uses_the_adopted_mode_and_names_the_output(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """引数を指定しないランは採用構成（none）で走り、出力名に `_wi_none` が付く。"""
        diagnostics, file_name = self._run(monkeypatch, tmp_path, _quality_dataframe(n=20))

        assert diagnostics["water_index_mode"] == "none"
        assert "_wi_none_" in file_name
        assert NDWI_COLUMN not in diagnostics["features"]
        assert MNDWI_COLUMN not in diagnostics["features"]
        # 既定を変えてもフィルタ列は4列のままで、母数は変わらない。
        assert set(SPECTRAL_FILTER_COLUMNS).issubset(set(diagnostics["filter_columns"]))

    def test_explicit_ndwi_run_keeps_the_existing_output_name(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """ndwi を明示したランは従来の列を投入し、出力名に `_wi_` を付けない。

        省略基準が既定ではなく値であるため、既定を none へ変えた後も ndwi のランの
        出力名はラン1〜11・構成 A の出力と同じ形のまま動かない。
        """
        diagnostics, file_name = self._run(
            monkeypatch, tmp_path, _quality_dataframe(n=20), "--water-index", "ndwi"
        )

        assert diagnostics["water_index_mode"] == "ndwi"
        assert "_wi_" not in file_name
        assert "vegetation_water_pc1" not in diagnostics
        assert set(SPECTRAL_FEATURE_COLUMNS).issubset(set(diagnostics["features"]))
        assert MNDWI_COLUMN not in diagnostics["features"]

    def test_mndwi_mode_swaps_ndwi_for_mndwi(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """mndwi では NDWI を投入せず MNDWI を投入する。フィルタ列は4列のまま。"""
        diagnostics, file_name = self._run(
            monkeypatch, tmp_path, _quality_dataframe(n=20), "--water-index", "mndwi"
        )

        assert diagnostics["water_index_mode"] == "mndwi"
        assert "_wi_mndwi_" in file_name
        assert MNDWI_COLUMN in diagnostics["features"]
        assert NDWI_COLUMN not in diagnostics["features"]
        assert MNDWI_COLUMN in diagnostics["vif"]
        assert set(SPECTRAL_FILTER_COLUMNS).issubset(set(diagnostics["filter_columns"]))

    def test_pc1_mode_swaps_the_model_columns_but_not_the_sample(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """pc1 では合成列を投入しつつ、フィルタ列・相関行列の対象は据え置く。"""
        dataframe = _quality_dataframe(n=20)
        diagnostics, file_name = self._run(monkeypatch, tmp_path, dataframe, "--water-index", "pc1")

        assert diagnostics["water_index_mode"] == "pc1"
        assert "_wi_pc1_" in file_name
        assert VEGETATION_WATER_PC1_COLUMN in diagnostics["features"]
        assert not {VEGETATION_INDEX_COLUMN, NDWI_COLUMN} & set(diagnostics["features"])
        assert BUILT_UP_INDEX_COLUMN in diagnostics["features"]
        assert VEGETATION_WATER_PC1_COLUMN not in diagnostics["filter_columns"]
        correlation_columns = diagnostics["diagnostics_scope"]["correlation_columns"]
        assert VEGETATION_WATER_PC1_COLUMN not in correlation_columns
        assert MNDWI_COLUMN in correlation_columns
        component = diagnostics["vegetation_water_pc1"]
        assert component["fit_row_count"] == len(dataframe)
        assert component["loadings"][VEGETATION_INDEX_COLUMN] > 0

    def test_population_is_equal_across_water_index_modes(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """水指数の構成を変えても母数とフィルタ列は変わらない（標本統制）。

        MNDWI だけが欠測の行を混ぜ、その行が全構成で等しく除外されることも確かめる。
        投入列でフィルタしていれば、ndwi・none・pc1 ではこの行が母集団に残る。
        """
        dataframe = _quality_dataframe(n=20)
        dataframe.loc[0, MNDWI_COLUMN] = np.nan
        populations = set()
        filter_columns = set()

        for index, water_index_mode in enumerate(WATER_INDEX_MODES):
            run_dir = tmp_path / str(index)
            run_dir.mkdir()
            diagnostics, _ = self._run(
                monkeypatch, run_dir, dataframe, "--water-index", water_index_mode
            )
            populations.add(diagnostics["population_size"])
            filter_columns.add(tuple(diagnostics["filter_columns"]))

        assert populations == {len(dataframe) - 1}
        assert len(filter_columns) == 1

    def test_coverage_records_no_water_index(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """coverage では水指数の構成を None として記録し、出力名にも付けない。"""
        diagnostics, file_name = self._run(
            monkeypatch, tmp_path, _quality_dataframe(n=20), "--variable-set", "coverage"
        )

        assert diagnostics["water_index_mode"] is None
        assert "_wi_" not in file_name

    def test_dataset_without_mndwi_is_rejected(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """MNDWI 列の無い旧データセットは、どの構成でも原因の分かる例外にする。"""
        dataframe = _quality_dataframe(n=20).drop(columns=[MNDWI_COLUMN])

        with pytest.raises(ValueError, match="MNDWI"):
            self._run(monkeypatch, tmp_path, dataframe)


class TestAnalysisAreaArguments:
    """--analysis-area の引数解析と出力名のテスト。"""

    _DATASET_PATH = Path("dataset_limited_masksurvey_20230707_032305_hanoi_30m.gpkg")

    def test_default_is_roi(self) -> None:
        """既定は roi（既存コマンドの挙動を変えない）。"""
        assert parse_arguments([]).analysis_area == ANALYSIS_AREA_ROI

    def test_accepts_survey(self) -> None:
        """--analysis-area に測量範囲を指定できる。"""
        args = parse_arguments(["--analysis-area", ANALYSIS_AREA_SURVEY])

        assert args.analysis_area == ANALYSIS_AREA_SURVEY

    def test_rejects_unknown_area(self) -> None:
        """--analysis-area に未対応の値を指定すると終了する。"""
        with pytest.raises(SystemExit):
            parse_arguments(["--analysis-area", "full"])

    def test_same_choices_as_satellite_only(self) -> None:
        """シナリオ間で同じ範囲名・既定値を受け付ける（比較の前提をそろえる）。"""
        for argv in ([], ["--analysis-area", ANALYSIS_AREA_SURVEY]):
            assert (
                parse_arguments(argv).analysis_area
                == parse_satellite_only_arguments(argv).analysis_area
            )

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


class TestMainAnalysisArea:
    """main() の分析対象範囲の結線（読込列・列不足時の停止・JSONへの記録）のテスト。

    読込関数は、実物と同じく「指定された列のうち存在する列だけを返す」偽物へ
    差し替える。`gpd.read_file(columns=...)` は存在しない列を黙って読み飛ばす
    ため、読込列への追加漏れや列不足を、実物と同じ条件で検出できる。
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

        monkeypatch.setattr("src.analysis.analysis_rq3_limited.load_analysis_dataset", fake_loader)
        return captured

    def _set_argv(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        *extra_args: str,
        dataset_name: str = "dataset_limited_dummy_hanoi_30m.gpkg",
    ) -> Path:
        """main() のCLI引数を設定し、出力先ディレクトリを返す。"""
        dataset_path = _write_dummy_dataset(tmp_path, dataset_name)
        output_dir = tmp_path / "output"
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "analysis_rq3_limited.py",
                "--dataset-path",
                str(dataset_path),
                "--output-dir",
                str(output_dir),
                *extra_args,
            ],
        )
        return output_dir

    @staticmethod
    def _survey_dataframe(n: int, n_inside: int) -> pd.DataFrame:
        """先頭 n_inside 件だけが測量GIS範囲内の合成データ（Spatial CV が組める配置）。"""
        dataframe = _quality_dataframe(n=n)
        dataframe["cell_id"] = make_cell_id(np.zeros(n, dtype=np.int64), np.arange(n) * 30)
        dataframe[IN_ANALYSIS_AREA_SURVEY_COLUMN] = [1] * n_inside + [0] * (n - n_inside)
        return dataframe

    def test_survey_without_mask_survey_column_stops(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """mask_survey を結合していないデータセットでは、ValueError で止まる。"""
        self._install_loader(monkeypatch, _quality_dataframe(n=20))
        self._set_argv(
            monkeypatch, tmp_path, "--diagnose-only", "--analysis-area", ANALYSIS_AREA_SURVEY
        )

        with pytest.raises(ValueError, match="mask_survey"):
            main()

    def test_survey_diagnose_only_records_area(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """survey は測量GISフラグを読込列に含めて母数を絞り、診断JSONにも範囲を残す。"""
        captured = self._install_loader(monkeypatch, self._survey_dataframe(n=40, n_inside=25))
        output_dir = self._set_argv(
            monkeypatch, tmp_path, "--diagnose-only", "--analysis-area", ANALYSIS_AREA_SURVEY
        )

        main()

        assert IN_ANALYSIS_AREA_SURVEY_COLUMN in captured["columns"]
        diagnostics_files = list(output_dir.glob("*_diagnostics.json"))
        assert len(diagnostics_files) == 1
        assert diagnostics_files[0].name.endswith("_area_survey_diagnostics.json")
        diagnostics = json.loads(diagnostics_files[0].read_text(encoding="utf-8"))
        assert diagnostics["analysis_area"] == ANALYSIS_AREA_SURVEY
        assert IN_ANALYSIS_AREA_SURVEY_COLUMN in diagnostics["required_mask_columns"]
        assert diagnostics["population_size"] == 25
        assert diagnostics["filter_dropout"]["stages"]["mask_passed"] == 25

    def test_roi_diagnose_only_keeps_existing_behavior(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """roi（既定）は測量GISフラグを読まず、従来の出力名・母数のまま範囲を記録する。"""
        captured = self._install_loader(monkeypatch, _quality_dataframe(n=20))
        output_dir = self._set_argv(monkeypatch, tmp_path, "--diagnose-only")

        main()

        assert IN_ANALYSIS_AREA_SURVEY_COLUMN not in captured["columns"]
        diagnostics_files = list(output_dir.glob("*_diagnostics.json"))
        assert len(diagnostics_files) == 1
        assert "_area_" not in diagnostics_files[0].name
        diagnostics = json.loads(diagnostics_files[0].read_text(encoding="utf-8"))
        assert diagnostics["analysis_area"] == ANALYSIS_AREA_ROI
        assert IN_ANALYSIS_AREA_SURVEY_COLUMN not in diagnostics["required_mask_columns"]
        assert diagnostics["population_size"] == 20

    def test_survey_full_run_records_area_in_results(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """フル実行の結果JSONにも範囲と品質列が残り、母数が測量GIS範囲に絞られる。"""
        self._install_loader(monkeypatch, self._survey_dataframe(n=200, n_inside=150))
        output_dir = self._set_argv(
            monkeypatch,
            tmp_path,
            "--analysis-area",
            ANALYSIS_AREA_SURVEY,
            "--sample-size",
            "0",
            "--rf-trees",
            "5",
            "--shap-sample-size",
            "10",
            "--shap-background-size",
            "10",
            # 記録の検証が目的のため、特徴量の少ない構成でSHAP図の生成時間を抑える
            "--variable-set",
            "spectral",
        )

        main()

        result_files = list(output_dir.glob("*_results.json"))
        assert len(result_files) == 1
        assert result_files[0].name.endswith("_area_survey_results.json")
        result = json.loads(result_files[0].read_text(encoding="utf-8"))
        assert result["analysis_area"] == ANALYSIS_AREA_SURVEY
        assert IN_ANALYSIS_AREA_SURVEY_COLUMN in result["required_mask_columns"]
        assert result["sample_size"] == 150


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

    def test_matches_population_used_by_build_filtered_sample(self) -> None:
        """全件抽出（sample_size=0）の build_filtered_sample と同じ行を同じ順で返す。"""
        dataframe = _quality_dataframe(n=10)
        dataframe.loc[[2, 7], "LULC_TREE_COV"] = np.nan
        required_mask_columns = resolve_required_mask_columns(DEFAULT_POPULATION_SOURCES)

        result = build_valid_population(
            dataframe,
            filter_columns=DEFAULT_FILTER_COLUMNS,
            lst_valid_ratio_threshold=0.5,
            required_mask_columns=required_mask_columns,
        )
        filtered_sample = build_filtered_sample(
            dataframe,
            filter_columns=DEFAULT_FILTER_COLUMNS,
            lst_valid_ratio_threshold=0.5,
            sample_size=0,
            random_state=42,
            required_mask_columns=required_mask_columns,
        )

        assert list(result.population["cell_id"]) == list(filtered_sample.sampled["cell_id"])
        assert len(result.population) == filtered_sample.population_size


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

        monkeypatch.setattr("src.analysis.analysis_rq3_limited.load_analysis_dataset", fake_loader)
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


class TestMainEvaluationCells:
    """main() の --evaluation-cells の結線（標本・fold の固定、記録、2シナリオの対応）のテスト。"""

    _install_loader = TestMainAnalysisArea._install_loader
    # 評価セルを使うテストの観測日時と、その観測から作ったデータセットの名前
    # （分析スクリプトはファイル名から読める観測日時を評価セルのメタデータと照合する）。
    _OBSERVATION = "2022-09-06 03:23:58"
    _DATASET_NAME = "dataset_limited_20220906_032358_hanoi_30m.gpkg"
    # SHAP図の生成時間を抑えるため、特徴量の少ない構成・小規模設定で回す。
    _LIGHT_RUN_ARGS = (
        "--sample-size",
        "0",
        "--rf-trees",
        "5",
        "--shap-sample-size",
        "10",
        "--shap-background-size",
        "10",
        "--variable-set",
        "spectral",
    )

    def _set_argv(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *extra_args: str) -> Path:
        """評価セルと同じ観測の名前のデータセットで CLI 引数を設定し、出力先を返す。"""
        return TestMainAnalysisArea._set_argv(
            self, monkeypatch, tmp_path, *extra_args, dataset_name=self._DATASET_NAME
        )

    @staticmethod
    def _dataframe(n: int = 200) -> pd.DataFrame:
        """Spatial CV が組める配置の合成データ（全行が有効母集団に入る）。"""
        dataframe = _quality_dataframe(n=n)
        dataframe["cell_id"] = make_cell_id(np.zeros(n, dtype=np.int64), np.arange(n) * 30)
        return dataframe

    @classmethod
    def _save_cells(cls, tmp_path: Path, cell_ids: np.ndarray) -> Path:
        """評価セル CSV とメタデータを作り、CSV のパスを返す（設定は既定値・全件抽出）。"""
        cells, _ = draw_evaluation_cells(
            cell_ids, sample_size=0, random_state=42, block_size_m=2_700, scale=30, cv_splits=5
        )
        cells_path = tmp_path / "common" / "evaluation_cells_seed42.csv"
        save_evaluation_set(
            cells,
            cells_path,
            {
                "block_size_m": 2_700,
                "cv_splits": 5,
                "scale_m": 30,
                "random_state": 42,
                "sample_size": 0,
                "lst_valid_ratio_threshold": 0.5,
                "analysis_area": ANALYSIS_AREA_ROI,
                "common_size": len(cell_ids),
                METADATA_OBSERVATION_KEY: cls._OBSERVATION,
            },
        )
        return cells_path

    def test_uses_cells_in_csv_order_and_records_them(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """標本は CSV の行順、fold は CSV のとおりで、評価セルと来歴を記録する。"""
        dataframe = self._dataframe()
        cells_path = self._save_cells(tmp_path, dataframe["cell_id"].to_numpy())
        self._install_loader(monkeypatch, dataframe)
        output_dir = self._set_argv(
            monkeypatch, tmp_path, *self._LIGHT_RUN_ARGS, "--evaluation-cells", str(cells_path)
        )

        main()

        cells = pd.read_csv(cells_path)
        result_path = next(output_dir.glob("*_results.json"))
        assert result_path.name.endswith("_evaluation_cells_seed42_results.json")
        result = json.loads(result_path.read_text(encoding="utf-8"))
        sample = pd.read_csv(next(output_dir.glob("*_sample_0.csv")))
        assert list(sample["cell_id"]) == list(cells["cell_id"])
        folds = pd.read_csv(next(output_dir.glob("*_spatial_cv_folds.csv")))
        assert list(folds["test_size"]) == list(cells["fold"].value_counts().sort_index())
        assert result["evaluation_cells"]["population_size"] == 200
        input_paths = [entry["path"] for entry in result["provenance"]["inputs"]]
        assert any(path.endswith("evaluation_cells_seed42_results.json") for path in input_paths)

    def test_diagnose_only_records_evaluation_cells(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """診断のみの実行でも、評価セルの標本と記録・来歴が残る。"""
        dataframe = self._dataframe()
        cells_path = self._save_cells(tmp_path, dataframe["cell_id"].to_numpy())
        self._install_loader(monkeypatch, dataframe)
        output_dir = self._set_argv(
            monkeypatch,
            tmp_path,
            "--diagnose-only",
            "--sample-size",
            "0",
            "--evaluation-cells",
            str(cells_path),
        )

        main()

        diagnostics = json.loads(
            next(output_dir.glob("*_diagnostics.json")).read_text(encoding="utf-8")
        )
        assert diagnostics["evaluation_cells"]["row_count"] == 200
        assert len(diagnostics["provenance"]["inputs"]) == 3

    def test_both_scenarios_share_train_and_test_rows(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """同じ評価セルを使えば、Satellite Only と Limited の標本・fold・ランダム分割が一致する。

        対応のある差を取る前提（同じセル・同じ train/test）を、2つのスクリプトを
        実際に通して確かめる。
        """
        dataframe = self._dataframe()
        cells_path = self._save_cells(tmp_path, dataframe["cell_id"].to_numpy())
        self._install_loader(monkeypatch, dataframe)
        monkeypatch.setattr(
            "src.analysis.analysis_rq3_satellite_only.load_analysis_dataset",
            lambda dataset_path, columns=None: dataframe[
                [column for column in columns or [] if column in dataframe.columns]
            ].copy(),
        )
        limited_dir = self._set_argv(
            monkeypatch, tmp_path, *self._LIGHT_RUN_ARGS, "--evaluation-cells", str(cells_path)
        )
        main()
        satellite_dir = tmp_path / "satellite_output"
        dataset_path = tmp_path / "dataset_satellite_only_20220906_032358_hanoi_30m.gpkg"
        dataset_path.write_bytes(DUMMY_DATASET_BYTES)
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "analysis_rq3_satellite_only.py",
                "--dataset-path",
                str(dataset_path),
                "--output-dir",
                str(satellite_dir),
                *self._LIGHT_RUN_ARGS[:8],
                "--evaluation-cells",
                str(cells_path),
            ],
        )
        satellite_only_main()

        limited_result = json.loads(next(limited_dir.glob("*_results.json")).read_text("utf-8"))
        satellite_result = json.loads(next(satellite_dir.glob("*_results.json")).read_text("utf-8"))
        limited_folds = pd.read_csv(next(limited_dir.glob("*_spatial_cv_folds.csv")))
        satellite_folds = pd.read_csv(next(satellite_dir.glob("*_spatial_cv_folds.csv")))
        pd.testing.assert_frame_equal(
            limited_folds[["fold", "train_size", "test_size"]],
            satellite_folds[["fold", "train_size", "test_size"]],
        )
        # 標本の行順と乱数シードが同じなら、ランダム分割の train/test も同じ行になる。
        limited_sample = pd.read_csv(next(limited_dir.glob("*_sample_0.csv")))
        satellite_sample = pd.read_csv(next(satellite_dir.glob("*_sample_0.csv")))
        assert list(limited_sample["cell_id"]) == list(satellite_sample["cell_id"])
        for key in ("sample_size", "train_size", "test_size"):
            assert limited_result[key] == satellite_result[key]
        assert (
            limited_result["evaluation_cells"]["digest"]
            == satellite_result["evaluation_cells"]["digest"]
        )


def _analysis_sample(
    building_height_pc1: dict[str, object] | None = None,
    vegetation_water_pc1: dict[str, object] | None = None,
) -> AnalysisSample:
    """main の部品のテストに使う、小さな分析サンプルを組み立てる。

    Args:
        building_height_pc1: 建物高さの主成分の記録（既定は主成分化しない）。
        vegetation_water_pc1: 植生・水指数の主成分の記録（既定は主成分化しない）。
    Returns:
        合成データ10行の `AnalysisSample`。
    """
    sampled = _quality_dataframe(n=10)
    filtered = FilteredSampleResult(
        sampled=sampled,
        dataset_filled_cell_count=3,
        population_size=10,
        population_filled_cell_count=2,
        sample_filled_cell_count=1,
        filter_dropout={"stages": {}, "note": "共通の注記。"},
    )
    return AnalysisSample(
        filtered=filtered,
        sampled=sampled,
        model_feature_columns=["BUILD_COV", "NDVI"],
        dropped_constant_features=["BUILD_DEN"],
        building_height_pc1=building_height_pc1,
        vegetation_water_pc1=vegetation_water_pc1,
    )


def _run_setup() -> RunSetup:
    """データセットを読まずに作った、評価セルなしの `RunSetup` を返す。

    Returns:
        既定の引数から組み立てた `RunSetup`。
    """
    args = parse_arguments([])
    return RunSetup(
        feature_columns=resolve_feature_columns(
            args.variable_set, args.population_source, args.building_height, args.water_index
        ),
        filter_columns=resolve_filter_columns(),
        required_mask_columns=resolve_required_mask_columns(
            args.population_source, args.analysis_area, args.require_valid_gis_mask
        ),
        output_stem="dataset_limited_dummy_hanoi_30m",
        plot_label="dummy",
        evaluation_set=None,
    )


# `build_run_conditions` が返すキーの並び（主成分の記録を除く）。結果JSONの並びになる
RUN_CONDITION_KEYS = [
    "variable_set",
    "building_height_mode",
    "water_index_mode",
    "population_sources",
    "features",
    "requested_features",
    "filter_columns",
    "filter_columns_note",
    "dropped_constant_features",
    "lst_valid_ratio_threshold",
    "require_valid_gis_mask",
    "analysis_area",
    "required_mask_columns",
    "evaluation_cells",
]


class TestMainParts:
    """main() から切り出した部品（実行の準備・実行条件・診断の範囲・フィルタ脱落の注記）の検証。

    main() を通した結線は TestMainRunParameters 等で検証済みのため、ここでは部品ごとの
    分岐（主成分の有無・評価セルの有無）と、引数を書き換えないことを確かめる。
    """

    def test_prepare_run_resolves_paths_and_creates_output_dir(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """相対パスを絶対パスに直し、出力先を作り、評価セルなしの設定を返す。"""
        monkeypatch.chdir(tmp_path)
        dataset_path = _write_dummy_dataset(tmp_path)
        args = parse_arguments(["--dataset-path", dataset_path.name, "--output-dir", "out/limited"])

        setup = prepare_run(args)

        assert args.dataset_path == dataset_path.resolve()
        assert args.output_dir == (tmp_path / "out" / "limited").resolve()
        assert args.output_dir.is_dir()
        assert setup.evaluation_set is None
        assert setup.filter_columns == resolve_filter_columns()
        assert setup.feature_columns == resolve_feature_columns(
            args.variable_set, args.population_source, args.building_height, args.water_index
        )
        assert setup.required_mask_columns == resolve_required_mask_columns(
            args.population_source, args.analysis_area, args.require_valid_gis_mask
        )
        assert setup.output_stem == resolve_output_stem(
            args.dataset_path,
            args.variable_set,
            args.population_source,
            args.require_valid_gis_mask,
            args.building_height,
            args.water_index,
            args.analysis_area,
        )

    def test_build_analysis_sample_raises_when_no_rows_remain(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """フィルタ後に行が残らない場合は、読込元を示して ValueError にする。"""
        dataframe = _quality_dataframe()
        dataframe[LST_VALID_RATIO_COLUMN] = 0.0
        monkeypatch.setattr(
            "src.analysis.analysis_rq3_limited.load_analysis_dataset",
            lambda *args, **kwargs: dataframe,
        )
        dataset_path = _write_dummy_dataset(tmp_path)
        args = parse_arguments(
            ["--dataset-path", str(dataset_path), "--output-dir", str(tmp_path / "out")]
        )
        setup = prepare_run(args)

        with pytest.raises(ValueError, match="フィルタ後の有効な行がありません"):
            build_analysis_sample(args, setup)

    def test_build_run_conditions_omits_pc1_without_principal_components(self) -> None:
        """主成分化しない構成では主成分のキーを持たず、評価セルは None になる。"""
        args = parse_arguments([])
        setup = _run_setup()
        conditions = build_run_conditions(args, setup, _analysis_sample())

        assert "building_height_pc1" not in conditions
        assert "vegetation_water_pc1" not in conditions
        assert conditions["evaluation_cells"] is None
        assert conditions["features"] == ["BUILD_COV", "NDVI"]
        assert conditions["dropped_constant_features"] == ["BUILD_DEN"]
        assert conditions["required_mask_columns"] == list(setup.required_mask_columns)
        # キーの並びは結果JSON・診断JSONの並びになるため、全体を固定する
        assert list(conditions) == RUN_CONDITION_KEYS

    def test_build_run_conditions_appends_pc1_records_at_end(self) -> None:
        """主成分化した構成では、建物高さ→植生・水指数の順に記録を末尾へ足す。"""
        building = {"explained_variance_ratio": 0.9}
        vegetation = {"explained_variance_ratio": 0.8}
        conditions = build_run_conditions(
            parse_arguments([]), _run_setup(), _analysis_sample(building, vegetation)
        )

        assert list(conditions) == [
            *RUN_CONDITION_KEYS,
            "building_height_pc1",
            "vegetation_water_pc1",
        ]
        assert conditions["building_height_pc1"] == building
        assert conditions["vegetation_water_pc1"] == vegetation

    def test_build_diagnostics_scope_records_columns_and_row_counts(self) -> None:
        """VIF と相関行列の対象列・行数を、取り違えないよう別々に記録する。"""
        sample = _analysis_sample()
        candidate_frame = sample.sampled[["BUILD_COV", "NDVI", "NDBI"]].head(7)

        scope = build_diagnostics_scope(sample, candidate_frame, ["POP_DEN_GHSL"])

        assert scope["vif_columns"] == ["BUILD_COV", "NDVI"]
        assert scope["correlation_columns"] == ["BUILD_COV", "NDVI", "NDBI"]
        assert scope["correlation_row_count"] == 7
        assert scope["correlation_missing_columns"] == ["POP_DEN_GHSL"]
        assert scope["sample_row_count"] == 10

    def test_build_limited_filter_dropout_appends_note_without_mutation(self) -> None:
        """共通の注記の後ろに Limited 固有の注記を足し、元の辞書は書き換えない。"""
        original = {"stages": {"feature_complete": 5}, "note": "共通の注記。"}

        result = build_limited_filter_dropout(original)

        assert result["stages"] == {"feature_complete": 5}
        assert result["note"].startswith("共通の注記。stages.feature_completeは")
        assert original["note"] == "共通の注記。"
