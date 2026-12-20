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
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from matplotlib.figure import Figure

from src.analysis.analysis_rq3_limited import (
    VEGETATION_COVERAGE_COLUMNS,
    AnalysisSample,
    FilteredSampleResult,
    RunSetup,
    build_analysis_sample,
    build_candidate_correlation_frame,
    build_diagnostics_scope,
    build_filtered_sample,
    build_limited_filter_dropout,
    build_run_conditions,
    main,
    parse_arguments,
    prepare_run,
    resolve_filter_dropout_column_groups,
    summarize_vegetation_shap,
)
from src.analysis.analysis_rq3_satellite_only import main as satellite_only_main
from src.analysis.analysis_rq3_satellite_only import (
    parse_arguments as parse_satellite_only_arguments,
)
from src.analysis.urban_params.canonical_grid import make_cell_id
from src.common.analysis_dataset import (
    ANALYSIS_AREA_ROI,
    ANALYSIS_AREA_SURVEY,
    IN_ANALYSIS_AREA_COLUMN,
    IN_ANALYSIS_AREA_SURVEY_COLUMN,
    LST_VALID_RATIO_COLUMN,
    analysis_area_title_part,
)
from src.common.analysis_runs import build_observation_label
from src.common.common_evaluation_set import (
    draw_evaluation_cells,
)
from src.common.evaluation_cells import METADATA_OBSERVATION_KEY, save_evaluation_set
from src.common.rq3_defaults import (
    DEFAULT_BLOCK_SIZE_M,
    DEFAULT_SCALE_M,
)
from src.common.rq3_limited import (
    ALL_CANDIDATE_FEATURE_COLUMNS,
    BUILD_COVERAGE_COLUMN,
    BUILD_DENSITY_COLUMN,
    BUILD_EXISTS_COLUMN,
    BUILDING_EXISTENCE_MODES,
    BUILDING_HEIGHT_COLUMNS,
    BUILDING_HEIGHT_MAX_COLUMN,
    BUILDING_HEIGHT_MEAN_COLUMN,
    BUILDING_HEIGHT_PC1_COLUMN,
    BUILT_UP_INDEX_COLUMN,
    DEFAULT_BUILDING_HEIGHT_MODE,
    DEFAULT_DATASET_PATH,
    DEFAULT_OUTPUT_DIR,
    DEFAULT_POPULATION_SOURCES,
    DEFAULT_VARIABLE_SET,
    DEFAULT_WATER_INDEX_MODE,
    LULC_REFERENCE_COLUMN,
    MNDWI_COLUMN,
    NDWI_COLUMN,
    SPECTRAL_FEATURE_COLUMNS,
    SPECTRAL_FILTER_COLUMNS,
    VALID_GIS_MASK_COLUMN,
    VEGETATION_INDEX_COLUMN,
    VEGETATION_WATER_PC1_COLUMN,
    WATER_INDEX_MODES,
    build_valid_population,
    resolve_feature_columns,
    resolve_filter_columns,
    resolve_output_stem,
    resolve_required_mask_columns,
)
from src.common.run_parameters import build_run_parameters_from_args
from tests.helpers_rq3_limited import DEFAULT_FILTER_COLUMNS, _quality_dataframe

# 既定条件（--variable-set both / --population-source worldpop2020）の説明変数と、
# 非NULLを要求するフィルタ列。build_filtered_sample はモジュール定数ではなく引数で
# 列を受け取るため、テスト側で1度だけ解決して使い回す。
DEFAULT_FEATURE_COLUMNS = resolve_feature_columns(DEFAULT_VARIABLE_SET, DEFAULT_POPULATION_SOURCES)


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
            "src.common.rq3_limited.load_analysis_dataset",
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
            "src.common.rq3_limited.load_analysis_dataset",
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
            "src.common.rq3_limited.load_analysis_dataset",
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
            "src.common.rq3_limited.load_analysis_dataset",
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
            "src.common.rq3_limited.load_analysis_dataset",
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
            "src.common.rq3_limited.load_analysis_dataset",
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
            "src.common.rq3_limited.load_analysis_dataset",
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
            "src.common.rq3_limited.load_analysis_dataset",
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
            "src.common.rq3_limited.load_analysis_dataset",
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

        monkeypatch.setattr("src.common.rq3_limited.load_analysis_dataset", fake_loader)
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


class TestBuildValidPopulation:
    """build_valid_population のテスト（建物高さ補完→品質列フィルタの有効母集団）。

    `build_filtered_sample` と、共通評価セル集合の生成の両方がこの関数を呼ぶため、
    両者の母集団が一致することと、補完がフィルタより前に効くことを固定する。
    """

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
            "src.common.rq3_satellite_only.load_analysis_dataset",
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
        building_existence={"mode": "none"},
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
    "building_existence_mode",
    "water_index_mode",
    "population_sources",
    "features",
    "requested_features",
    "excluded_features",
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
            "src.common.rq3_limited.load_analysis_dataset",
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


def _without_buildings(dataframe: pd.DataFrame, rows: Sequence[int]) -> pd.DataFrame:
    """指定した行を建物なし（被覆率・密度とも0、高さ NULL）にした写しを返す。

    Args:
        dataframe: 元の合成データ。
        rows: 建物なしにする行の位置。
    Returns:
        書き換えた写し。
    """
    result = dataframe.copy()
    labels = result.index[list(rows)]
    result.loc[labels, [BUILD_COVERAGE_COLUMN, BUILD_DENSITY_COLUMN]] = 0.0
    result.loc[labels, BUILDING_HEIGHT_COLUMNS] = np.nan
    return result


class TestBuildingExistenceArguments:
    """--building-existence の引数の解釈のテスト。"""

    def test_default_is_none(self) -> None:
        """既定は none（主結果のランと同じ構成）。"""
        assert parse_arguments([]).building_existence == "none"

    @pytest.mark.parametrize("mode", BUILDING_EXISTENCE_MODES)
    def test_accepts_each_mode(self, mode: str) -> None:
        """3つの構成をそれぞれ受け付ける。"""
        assert parse_arguments(["--building-existence", mode]).building_existence == mode

    def test_rejects_unknown_mode(self) -> None:
        """対応外の構成は引数の段階で拒否する。"""
        with pytest.raises(SystemExit):
            parse_arguments(["--building-existence", "unknown"])

    def test_stratify_with_evaluation_cells_is_rejected(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """stratify は共通の評価セルと併用できない（評価セルに建物なしのセルが入るため）。"""
        with pytest.raises(SystemExit):
            parse_arguments(["--building-existence", "stratify", "--evaluation-cells", "cells.csv"])

        assert "--evaluation-cells と併用できません" in capsys.readouterr().err

    def test_flag_with_evaluation_cells_is_accepted(self) -> None:
        """flag は共通の評価セルと併用できる（ベースラインと同じセル・同じ fold で比べる）。"""
        args = parse_arguments(["--building-existence", "flag", "--evaluation-cells", "cells.csv"])

        assert args.building_existence == "flag"


class TestBuildFilteredSampleBuildingExistence:
    """build_filtered_sample の建物の有無の構成（列の残し方・層別・記録）のテスト。"""

    @staticmethod
    def _dataframe() -> pd.DataFrame:
        """10行のうち先頭4行が建物なしの合成データ（全行が有効母集団に入る）。"""
        return _without_buildings(_quality_dataframe(n=10), range(4))

    @staticmethod
    def _build(dataframe: pd.DataFrame, mode: str, sample_size: int = 0) -> FilteredSampleResult:
        """既定のフィルタ列で build_filtered_sample を呼ぶ。"""
        return build_filtered_sample(
            dataframe,
            filter_columns=DEFAULT_FILTER_COLUMNS,
            lst_valid_ratio_threshold=0.5,
            sample_size=sample_size,
            random_state=42,
            building_existence_mode=mode,
        )

    def test_none_keeps_the_sample_columns_unchanged(self) -> None:
        """none の分析サンプルには導出列を残さない（構成を足す前と同じ列）。"""
        result = self._build(self._dataframe(), "none")

        assert BUILD_EXISTS_COLUMN not in result.sampled.columns
        assert len(result.sampled) == 10
        assert result.building_existence["mode"] == "none"
        assert result.building_existence["stratified"] is False
        assert result.building_existence["dataset_exists_cell_count"] == 6
        assert result.building_existence["population"]["exists_cell_count"] == 6
        assert result.building_existence["sample"]["exists_cell_count"] == 6
        assert result.building_existence["analysis_population_size"] == 10

    def test_flag_keeps_the_column_and_the_same_rows(self) -> None:
        """flag は導出列を残し、none と同じ行を抽出する（同じセルで比べるため）。"""
        dataframe = self._dataframe()
        baseline = self._build(dataframe, "none", sample_size=5)

        flagged = self._build(dataframe, "flag", sample_size=5)

        assert flagged.sampled[BUILD_EXISTS_COLUMN].isin([0.0, 1.0]).all()
        pd.testing.assert_frame_equal(
            flagged.sampled.drop(columns=[BUILD_EXISTS_COLUMN]), baseline.sampled
        )
        assert flagged.population_size == baseline.population_size

    def test_stratify_samples_only_cells_with_buildings(self) -> None:
        """stratify は建物があるセルだけから抽出し、母数・フィルタ脱落は絞る前のまま残す。"""
        dataframe = self._dataframe()
        baseline = self._build(dataframe, "none")

        result = self._build(dataframe, "stratify")

        assert sorted(result.sampled["cell_id"]) == [4, 5, 6, 7, 8, 9]
        assert BUILD_EXISTS_COLUMN not in result.sampled.columns
        assert result.sample_filled_cell_count == 0
        assert result.population_size == 10
        assert result.population_filled_cell_count == 4
        assert result.building_existence["stratified"] is True
        assert result.building_existence["analysis_population_size"] == 6
        assert result.building_existence["sample"]["cell_count"] == 6
        # フィルタ脱落の段階は絞る前の母集団で数え、標本の段階だけが層の件数になる
        stages = dict(result.filter_dropout["stages"])
        baseline_stages = dict(baseline.filter_dropout["stages"])
        assert stages.pop("sampled") == 6
        assert baseline_stages.pop("sampled") == 10
        assert stages == baseline_stages

    def test_height_summary_excludes_filled_cells(self) -> None:
        """高さの要約は0補完のセルを含めず、建物があるセルの平均建物高さで求める。"""
        dataframe = self._dataframe()

        result = self._build(dataframe, "none")

        expected = dataframe.loc[4:, BUILDING_HEIGHT_MEAN_COLUMN]
        summary = result.building_existence["sample"]["height_mean_summary"]
        assert summary["count"] == 6
        assert summary["mean"] == pytest.approx(expected.mean())
        assert summary["min"] == pytest.approx(expected.min())

    def test_stratify_with_evaluation_cells_raises(self) -> None:
        """関数を直接呼んでも、stratify と評価セルの併用は拒否する。"""
        dataframe = self._dataframe()

        with pytest.raises(ValueError, match="stratify"):
            build_filtered_sample(
                dataframe,
                filter_columns=DEFAULT_FILTER_COLUMNS,
                lst_valid_ratio_threshold=0.5,
                sample_size=0,
                random_state=42,
                evaluation_cells=pd.DataFrame({"cell_id": [0], "fold": [0]}),
                building_existence_mode="stratify",
            )


class TestMainBuildingExistence:
    """main() の --building-existence の結線（投入列・出力名・記録・評価セルとの対応）のテスト。"""

    _install_loader = TestMainAnalysisArea._install_loader
    _LIGHT_RUN_ARGS = TestMainEvaluationCells._LIGHT_RUN_ARGS

    def _diagnose(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *extra_args: str
    ) -> tuple[dict[str, object], str]:
        """先頭5行が建物なしの合成データで診断のみを実行し、診断JSONとファイル名を返す。"""
        self._install_loader(monkeypatch, _without_buildings(_quality_dataframe(n=20), range(5)))
        output_dir = TestMainAnalysisArea._set_argv(
            self, monkeypatch, tmp_path, "--diagnose-only", *extra_args
        )

        main()

        path = next(output_dir.glob("*_diagnostics.json"))
        return json.loads(path.read_text(encoding="utf-8")), path.name

    def test_default_run_keeps_the_existing_name(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """既定（none）のランは出力名に `_be_` を付けず、構成と建物の記録を残す。"""
        diagnostics, file_name = self._diagnose(monkeypatch, tmp_path)

        assert "_be_" not in file_name
        assert diagnostics["building_existence_mode"] == "none"
        assert BUILD_EXISTS_COLUMN not in diagnostics["features"]
        assert diagnostics["building_existence"]["population"]["exists_cell_count"] == 15

    def test_flag_adds_the_column_to_the_model_and_vif(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """flag は導出列を投入列と VIF に加え、フィルタ列・母数は変えない。"""
        diagnostics, file_name = self._diagnose(
            monkeypatch, tmp_path, "--building-existence", "flag"
        )

        assert "_be_flag_" in file_name
        assert diagnostics["building_existence_mode"] == "flag"
        assert BUILD_EXISTS_COLUMN in diagnostics["features"]
        assert BUILD_EXISTS_COLUMN in diagnostics["vif"]
        assert BUILD_EXISTS_COLUMN not in diagnostics["filter_columns"]
        assert diagnostics["population_size"] == 20

    def test_stratify_samples_from_the_stratum(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """stratify は層から抽出し、母数は絞る前のまま、層の大きさを別に記録する。"""
        diagnostics, file_name = self._diagnose(
            monkeypatch, tmp_path, "--building-existence", "stratify", "--sample-size", "0"
        )

        assert "_be_stratify_" in file_name
        assert diagnostics["population_size"] == 20
        assert diagnostics["sample_size"] == 15
        assert diagnostics["building_existence"]["analysis_population_size"] == 15
        assert BUILD_EXISTS_COLUMN not in diagnostics["features"]

    def test_flag_and_baseline_share_the_evaluation_cells(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """flag とベースラインは同じ評価セル・fold・学習行数で走る（対応のある差の前提）。"""
        dataframe = _without_buildings(TestMainEvaluationCells._dataframe(), range(0, 200, 4))
        cells_path = TestMainEvaluationCells._save_cells(tmp_path, dataframe["cell_id"].to_numpy())
        self._install_loader(monkeypatch, dataframe)
        results = {}
        samples = {}
        folds = {}
        for mode in ("none", "flag"):
            run_dir = tmp_path / mode
            run_dir.mkdir()
            output_dir = TestMainAnalysisArea._set_argv(
                self,
                monkeypatch,
                run_dir,
                *self._LIGHT_RUN_ARGS,
                "--evaluation-cells",
                str(cells_path),
                "--building-existence",
                mode,
                dataset_name=TestMainEvaluationCells._DATASET_NAME,
            )
            main()
            results[mode] = json.loads(next(output_dir.glob("*_results.json")).read_text("utf-8"))
            samples[mode] = pd.read_csv(next(output_dir.glob("*_sample_0.csv")))
            folds[mode] = pd.read_csv(next(output_dir.glob("*_spatial_cv_folds.csv")))

        assert (
            results["none"]["evaluation_cells"]["digest"]
            == (results["flag"]["evaluation_cells"]["digest"])
        )
        for key in ("sample_size", "train_size", "test_size"):
            assert results["none"][key] == results["flag"][key]
        pd.testing.assert_frame_equal(
            folds["none"][["fold", "train_size", "test_size"]],
            folds["flag"][["fold", "train_size", "test_size"]],
        )
        assert list(samples["none"]["cell_id"]) == list(samples["flag"]["cell_id"])
        assert BUILD_EXISTS_COLUMN not in samples["none"].columns
        assert BUILD_EXISTS_COLUMN in samples["flag"].columns
        assert BUILD_EXISTS_COLUMN in results["flag"]["features"]
        assert results["flag"]["building_existence"]["sample"]["exists_cell_count"] == 150
        assert results["none"]["building_existence_mode"] == "none"


class TestExcludeFeaturesArguments:
    """--exclude-features の引数の解釈のテスト。"""

    def test_default_is_empty(self) -> None:
        """既定では何も除かない。"""
        assert parse_arguments([]).exclude_features == []

    def test_order_follows_the_feature_columns(self) -> None:
        """指定の順序に依らず、投入列の順に並べ直す。"""
        args = parse_arguments(["--exclude-features", "LULC_BUILT_COV", "NDBI"])

        assert args.exclude_features == ["NDBI", "LULC_BUILT_COV"]

    @pytest.mark.parametrize(
        ("extra_args", "message"),
        [
            (["--exclude-features", "NDBI", "NDBI"], "重複した指定"),
            (["--exclude-features", "UNKNOWN"], "投入しない列"),
            # 参照クラスの農地は候補列だが、モデルへは投入しない
            (["--exclude-features", LULC_REFERENCE_COLUMN], "投入しない列"),
            (["--variable-set", "coverage", "--exclude-features", "NDBI"], "投入しない列"),
            (["--exclude-features", *DEFAULT_FEATURE_COLUMNS[1:]], "2列未満"),
        ],
    )
    def test_rejects_invalid_columns(
        self, capsys: pytest.CaptureFixture[str], extra_args: list[str], message: str
    ) -> None:
        """重複・投入しない列・残りが2列未満になる指定は、データを読む前に拒否する。"""
        with pytest.raises(SystemExit):
            parse_arguments(extra_args)

        assert message in capsys.readouterr().err

    def test_accepts_when_two_columns_remain(self) -> None:
        """残りがちょうど2列なら受け付ける。"""
        args = parse_arguments(["--exclude-features", *DEFAULT_FEATURE_COLUMNS[2:]])

        assert args.exclude_features == DEFAULT_FEATURE_COLUMNS[2:]


class TestMainExcludeFeatures:
    """main() の --exclude-features の結線（投入列・出力名・記録・標本の対応）のテスト。"""

    _install_loader = TestMainAnalysisArea._install_loader
    _LIGHT_RUN_ARGS = TestMainEvaluationCells._LIGHT_RUN_ARGS

    def test_diagnose_only_removes_columns_without_changing_the_population(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """投入列と VIF から除き、フィルタ列・母数は変えない。

        除いた列が NULL のセルを1つ混ぜ、除いた後もそのセルが母数から外れることを
        確かめる（フィルタ列を投入列に合わせると母数が 20 になる）。
        """
        dataframe = _quality_dataframe(n=20)
        dataframe.loc[dataframe.index[0], "NDBI"] = np.nan
        self._install_loader(monkeypatch, dataframe)
        output_dir = TestMainAnalysisArea._set_argv(
            self,
            monkeypatch,
            tmp_path,
            "--diagnose-only",
            "--exclude-features",
            "LULC_BUILT_COV",
            "NDBI",
        )

        main()

        path = next(output_dir.glob("*_diagnostics.json"))
        diagnostics = json.loads(path.read_text(encoding="utf-8"))
        excluded = ["NDBI", "LULC_BUILT_COV"]
        assert path.name.endswith("_ex_ndbi_lulc_built_cov_diagnostics.json")
        assert diagnostics["excluded_features"] == excluded
        assert diagnostics["requested_features"] == [
            column for column in DEFAULT_FEATURE_COLUMNS if column not in excluded
        ]
        assert not set(excluded) & set(diagnostics["features"])
        assert not set(excluded) & set(diagnostics["vif"])
        assert diagnostics["filter_columns"] == resolve_filter_columns()
        assert diagnostics["population_size"] == 19

    def test_full_run_shares_the_evaluation_cells_with_the_baseline(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """除いた構成と除かない構成が、同じ評価セル・fold・学習行数で走る。"""
        dataframe = TestMainEvaluationCells._dataframe()
        cells_path = TestMainEvaluationCells._save_cells(tmp_path, dataframe["cell_id"].to_numpy())
        self._install_loader(monkeypatch, dataframe)
        results = {}
        samples = {}
        folds = {}
        for role, extra_args in (("base", ()), ("excluded", ("--exclude-features", "NDBI"))):
            run_dir = tmp_path / role
            run_dir.mkdir()
            output_dir = TestMainAnalysisArea._set_argv(
                self,
                monkeypatch,
                run_dir,
                *self._LIGHT_RUN_ARGS,
                "--evaluation-cells",
                str(cells_path),
                *extra_args,
                dataset_name=TestMainEvaluationCells._DATASET_NAME,
            )
            main()
            result_path = next(output_dir.glob("*_results.json"))
            results[role] = json.loads(result_path.read_text("utf-8"))
            results[role]["file_name"] = result_path.name
            samples[role] = pd.read_csv(next(output_dir.glob("*_sample_0.csv")))
            folds[role] = pd.read_csv(next(output_dir.glob("*_spatial_cv_folds.csv")))

        assert "_ex_" not in results["base"]["file_name"]
        assert results["base"]["excluded_features"] == []
        assert results["excluded"]["file_name"].endswith(
            "_ex_ndbi_evaluation_cells_seed42_results.json"
        )
        assert (
            results["base"]["evaluation_cells"]["digest"]
            == results["excluded"]["evaluation_cells"]["digest"]
        )
        for key in ("sample_size", "train_size", "test_size"):
            assert results["base"][key] == results["excluded"][key]
        # 標本は除いた列も含めて同じ（除くのはモデルへ投入する列だけ）
        pd.testing.assert_frame_equal(samples["base"], samples["excluded"])
        pd.testing.assert_frame_equal(
            folds["base"][["fold", "train_size", "test_size"]],
            folds["excluded"][["fold", "train_size", "test_size"]],
        )
        expected = [name for name in results["base"]["features"] if name != "NDBI"]
        assert results["excluded"]["features"] == expected
        assert set(results["excluded"]["shap"]["mean_abs_shap"]) == set(expected)
