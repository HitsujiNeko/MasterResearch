"""RQ3のLimitedシナリオ（衛星データ + 公開GIS）を、cell_id結合の新経路で評価するスクリプト。

`analysis_rq3_satellite_only.py` と同じ「薄いエントリ」構成であり、実際の処理
（フィルタ・サンプリング・モデル学習・Spatial CV・SHAP・プロット）はすべて
`src.common` 配下の共通モジュールに委譲する。Limited固有の前処理（建物高さの
0補完）のみ本スクリプトに置く（詳細は `fill_missing_building_heights` を参照）。

説明変数はブロック単位で保持し、`--variable-set` で分光指数（NDVI/NDBI/NDWI）と
土地被覆クラス別面積率のどちらを投入するかを切り替える。建物高さブロック
（`BUILD_H_MEAN`/`BUILD_H_MAX`）は強い相関を持つため、既定では平均高さの1列のみを
投入し、`--building-height` で2列とも投入する構成・最大高さのみの構成・主成分へ
合成する構成へ切り替えられる。分光指数の水指数ブロック（NDVI と強く負相関する
`NDWI`）も同様に、`--water-index` で除外・主成分化・MNDWI への差し替えを選べる。
多重共線性の診断のみを行いたい場合は `--diagnose-only` を指定すると、モデル学習・
SHAPを実行せずに相関行列・VIF・フィルタ後母数だけを出力して終了する。
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import matplotlib
import pandas as pd
from sklearn.decomposition import PCA
from sklearn.preprocessing import StandardScaler

from src.analysis.urban_params.canonical_grid import assign_canonical_blocks
from src.common.analysis_dataset import (
    ANALYSIS_AREA_ROI,
    ANALYSIS_AREAS,
    DEFAULT_REQUIRED_MASK_COLUMNS,
    IN_ANALYSIS_AREA_COLUMN,
    LST_VALID_RATIO_COLUMN,
    analysis_area_output_part,
    analysis_area_title_part,
    filter_valid_rows,
    load_analysis_dataset,
    require_analysis_area_columns,
    resolve_analysis_area_mask_columns,
    sample_dataset,
    summarize_filter_dropout,
    valid_population_mask_column,
)
from src.common.analysis_plots import (
    save_correlation_heatmap,
    save_feature_importance_plot,
    save_model_comparison_plot,
    save_spatial_cv_plot,
)
from src.common.analysis_runs import (
    RandomSplitResult,
    build_plot_label,
    run_random_split_models,
    run_spatial_cv_models,
    validate_scale_matches_dataset,
)
from src.common.config import PRIMARY_OBSERVATION_ID, PROJECT_ROOT
from src.common.evaluation_cells import (
    EvaluationSet,
    build_evaluation_record,
    evaluation_input_paths,
    load_evaluation_set_for_run,
    resolve_evaluation_folds,
    resolve_evaluation_output_dir,
    resolve_evaluation_output_stem,
    select_evaluation_rows,
)
from src.common.model_metrics import (
    CORRELATION_METHODS,
    compute_correlation_matrix,
    compute_vif,
    sanitize_vif_for_json,
)
from src.common.model_metrics import (
    EXTRA_PROVENANCE_PACKAGES as MODEL_METRICS_EXTRA_PROVENANCE_PACKAGES,
)
from src.common.paths import to_project_relative_string
from src.common.run_parameters import build_run_parameters_from_args
from src.common.shap_report import compute_shap_outputs
from src.common.spatial_cv import split_by_spatial_blocks
from src.common.summary import (
    DEFAULT_PROVENANCE_PACKAGES,
    build_provenance,
    save_summary,
)

# 分析対象は30m・単一観測日（2022-09-06 03:23:58Z）に限定する
# （Satellite Onlyと同じ制約。他日時・他スケールの拡張は別途行う）。
DEFAULT_DATASET_PATH = (
    PROJECT_ROOT
    / "data"
    / "output"
    / "datasets"
    / f"dataset_limited_{PRIMARY_OBSERVATION_ID}_hanoi_30m.gpkg"
)
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "data" / "output" / "limited" / PRIMARY_OBSERVATION_ID
# 説明変数はブロック単位で持ち、`resolve_feature_columns()` が変数セット・建物高さ
# 構成の指定に応じて組み立てる。比較軸を「分光指数 vs 被覆率型」に絞るため、変数
# セットで差し替えるのは SPECTRAL と LULC の2ブロックだけで、それ以外は全構成に
# 共通して入れる。建物高さブロックはこれとは独立に `--building-height` で差し替える
# （`resolve_building_height_columns` 参照）。
BUILDING_FOOTPRINT_FEATURE_COLUMNS = ["BUILD_COV", "BUILD_DEN"]
# 建物高さが取れる建物が1つも無いセルでNULLになる列（`_aggregate_heights`参照）。
BUILDING_HEIGHT_MEAN_COLUMN = "BUILD_H_MEAN"
BUILDING_HEIGHT_MAX_COLUMN = "BUILD_H_MAX"
BUILDING_HEIGHT_COLUMNS = [BUILDING_HEIGHT_MEAN_COLUMN, BUILDING_HEIGHT_MAX_COLUMN]
# 建物ブロック以外の共通ベース列。
OTHER_BASE_FEATURE_COLUMNS = ["ROAD_DEN", "ELEV_MEAN"]
# 共通ベースの既定の並び（建物高さ2列を投入する `both` 構成）。相関行列の対象列
# （`ALL_CANDIDATE_FEATURE_COLUMNS`）は建物高さ構成に依らずこの並びを使うため、
# 高さ2列を含んだ形のまま保つ。
BASE_FEATURE_COLUMNS = [
    *BUILDING_FOOTPRINT_FEATURE_COLUMNS,
    *BUILDING_HEIGHT_COLUMNS,
    *OTHER_BASE_FEATURE_COLUMNS,
]
VEGETATION_INDEX_COLUMN = "NDVI"
BUILT_UP_INDEX_COLUMN = "NDBI"
NDWI_COLUMN = "NDWI"
MNDWI_COLUMN = "MNDWI"
# 分光指数ブロックの既定（水指数 ndwi 構成）の並び。水指数の構成（`--water-index`）に
# 応じた投入列は `resolve_spectral_columns` が組み立てる。
SPECTRAL_FEATURE_COLUMNS = [VEGETATION_INDEX_COLUMN, BUILT_UP_INDEX_COLUMN, NDWI_COLUMN]
# 非NULLを要求する分光指数列。水指数の構成に依らず4列すべてを要求し、構成間で
# 母数・標本を揃える（`resolve_filter_columns` 参照）。
SPECTRAL_FILTER_COLUMNS = [*SPECTRAL_FEATURE_COLUMNS, MNDWI_COLUMN]
NIGHTLIGHT_FEATURE_COLUMNS = ["NTL_MEAN"]

# 土地被覆は雪氷を除く7クラスすべてがテーブルに出力される。7クラスの面積率の和は
# 有効セルで1になるため、そのまま投入するとダミー変数トラップと同一構造の完全な
# 線形従属になる。参照クラスを1つ除外して構成制約を解消する（除外するクラスは
# ROI で最大の農地。urban_structure_parameters.md §2.2 が正本）。
LULC_ALL_COVERAGE_COLUMNS = [
    "LULC_WATER_COV",
    "LULC_TREE_COV",
    "LULC_CROP_COV",
    "LULC_BUILT_COV",
    "LULC_RANGE_COV",
    "LULC_WETLAND_COV",
    "LULC_BARE_COV",
]
LULC_REFERENCE_COLUMN = "LULC_CROP_COV"
LULC_FEATURE_COLUMNS = [
    column for column in LULC_ALL_COVERAGE_COLUMNS if column != LULC_REFERENCE_COLUMN
]

# 植生被覆率（樹林＋草地低木）は独立した説明変数として投入せず、SHAP値を事後に
# 合算して読む。独立列にすると植生クラスの合計が土地被覆構成比に対して完全な線形
# 従属となり、本スクリプトが診断しようとしている多重共線性が形を変えて再発する
# （同 §2.2）。合算は平均絶対SHAP値どうしの和であり、グループ寄与の**上限**を
# 与える（行ごとに符号が逆のセルでは打ち消しが起こるため、符号付きSHAP値を先に
# 合算した場合の値以上になる）。順位の目安として読む。
VEGETATION_COVERAGE_COLUMNS = ["LULC_TREE_COV", "LULC_RANGE_COV"]

# 人口密度のデータソース識別子と、対応する列名。3版は概念（居住人口／実効人口）も
# 観測年も異なる別変数であり、データセットには3版とも結合されている。モデルへ
# 投入する版は `--population-source` で選ぶ。
POPULATION_SOURCE_COLUMNS = {
    "worldpop2020": "POP_DEN_WORLDPOP2020",
    "landscan2020": "POP_DEN_LANDSCAN2020",
    "landscan2023": "POP_DEN_LANDSCAN2023",
}
# 人口を1変数も投入しない構成を指定するための値。他の値とは併用できない。
POPULATION_SOURCE_NONE = "none"
DEFAULT_POPULATION_SOURCES = ["worldpop2020"]

# 人口ソース識別子から、対応する有効域品質列名（`build_dataset.py` の
# `add_auxiliary_quality_columns` が付与する列）への対応。列名の生成規則は
# `src.common.analysis_dataset.valid_population_mask_column` を共有し、
# `build_dataset.py` 側と文字列として重複定義しない（列名が食い違う回帰を
# 構造的に防ぐ）。接尾辞はソース識別子の大文字形であり、`ParamSet.column_suffix`
# の命名規則（`src.analysis.urban_params.config.population_param_set` 参照）と
# 一致する。
POPULATION_SOURCE_MASK_COLUMNS = {
    source: valid_population_mask_column(source.upper()) for source in POPULATION_SOURCE_COLUMNS
}
# 夜間光の有効域品質列。`NIGHTLIGHT_FEATURE_COLUMNS` はどの変数セットでも常に
# 投入するため、人口ソースの選択に関わらず常に要求する。
VALID_NTL_MASK_COLUMN = "VALID_NTL_MASK"

# 変数セットの選択肢。spectral / coverage は分光指数と被覆率型のどちらが LST を
# よりよく説明するかを対比するための構成であり、both は両方を投入した構成。
VARIABLE_SET_SPECTRAL = "spectral"
VARIABLE_SET_COVERAGE = "coverage"
VARIABLE_SET_BOTH = "both"
VARIABLE_SETS = (VARIABLE_SET_SPECTRAL, VARIABLE_SET_COVERAGE, VARIABLE_SET_BOTH)
DEFAULT_VARIABLE_SET = VARIABLE_SET_BOTH

# 建物高さ構成の選択肢。`BUILD_H_MEAN` と `BUILD_H_MAX` は同一の建物ポリゴンから
# 集計した高さであり強く相関するため、2列とも投入するとVIFが危険水準へ達する。
# both は2列とも投入する構成、mean / max はどちらか1列だけを投入する構成、
# pc1 は2列を標準化して第1主成分へ合成した1列を投入する構成
# （`resolve_building_height_columns` / `add_building_height_pc1` 参照）。
BUILDING_HEIGHT_MODE_BOTH = "both"
BUILDING_HEIGHT_MODE_MEAN = "mean"
BUILDING_HEIGHT_MODE_MAX = "max"
BUILDING_HEIGHT_MODE_PC1 = "pc1"
BUILDING_HEIGHT_MODES = (
    BUILDING_HEIGHT_MODE_BOTH,
    BUILDING_HEIGHT_MODE_MEAN,
    BUILDING_HEIGHT_MODE_MAX,
    BUILDING_HEIGHT_MODE_PC1,
)
# 既定は mean。3構成を同一セル上で比較した結果、VIFはいずれも危険水準を大きく下回り
# （1.72〜1.83）、説明力・重要度・SHAPに区別できる差が無かったため、
# 「セル内の平均建物高さ」として物理的な意味が直接読める生の観測列を採った
# （比較の実測値と判断は
# `docs/03_results/limited_analysis/limited_analysis_multicollinearity.md` 6.4節を正本とする）。
# **出力名の省略基準は既定ではなく both という値であり**（`resolve_output_stem` 参照）、
# この既定変更で既存ランの出力ファイル名は動かない。
DEFAULT_BUILDING_HEIGHT_MODE = BUILDING_HEIGHT_MODE_MEAN
# 主成分構成でのみ作る合成列。入力データセットには存在しない
# （`add_building_height_pc1` が分析サンプル上で追加する）。
BUILDING_HEIGHT_PC1_COLUMN = "BUILD_H_PC1"

# 水指数ブロックの構成の選択肢。NDVI と NDWI はどちらも NIR を含み符号が逆であるため
# 構造的に強い負の相関を持ち、両方を投入すると VIF が危険水準（>10）に達する。
# ndwi は従来どおり NDVI・NDBI・NDWI を投入する構成、none は NDWI を除外する構成、
# pc1 は NDVI と NDWI を標準化して第1主成分へ合成した1列で2列を置き換える構成、
# mndwi は NDWI を NIR を含まない MNDWI（GREEN と SWIR1）へ差し替える構成
# （`resolve_spectral_columns` / `add_vegetation_water_pc1` 参照）。
WATER_INDEX_MODE_NDWI = "ndwi"
WATER_INDEX_MODE_NONE = "none"
WATER_INDEX_MODE_PC1 = "pc1"
WATER_INDEX_MODE_MNDWI = "mndwi"
WATER_INDEX_MODES = (
    WATER_INDEX_MODE_NDWI,
    WATER_INDEX_MODE_NONE,
    WATER_INDEX_MODE_PC1,
    WATER_INDEX_MODE_MNDWI,
)
# 既定は none（NDWI を除外）。4構成を同一セル上で比較した結果、none・pc1 は共線性を
# 解消する（VIF 最大 3.24）一方、mndwi は NDVI・NDBI との共線性が残った（MNDWI は
# 定義上 NDWI と NDBI からほぼ決まる）。none は pc1 と説明力が同程度で、物理的な意味を
# 直接読める列だけで構成できるため採った。事前に決めた採用手順（ndwi 維持）から外れた
# 経緯・根拠と比較の実測値は
# `docs/03_results/limited_analysis/limited_analysis_multicollinearity.md` 6.5節を正本とする。
# **出力名の省略基準は既定ではなく ndwi という値であり**（`resolve_output_stem` 参照）、
# この既定変更で既存ランの出力ファイル名は動かない（既定のランには `_wi_none` が付く）。
DEFAULT_WATER_INDEX_MODE = WATER_INDEX_MODE_NONE
# 水指数の主成分構成でのみ作る合成列。入力データセットには存在しない
# （`add_vegetation_water_pc1` が分析サンプル上で追加する）。
VEGETATION_WATER_PC1_COLUMN = "VEG_WATER_PC1"

# 相関行列の対象となる「拡張後の全候補列」。VIF が実際に投入した特徴量列を対象と
# するのに対し、相関行列は変数セットの選択によらず同じ範囲で算出する。人口3版
# どうし・参照クラスを含む土地被覆7クラス全部のように、特定の変数セットには同時に
# 入らない組み合わせも診断対象に含めるためである。
# MNDWI も水指数の構成に依らず対象に含め、`NDVI × MNDWI` を全ランで実測できるようにする。
ALL_CANDIDATE_FEATURE_COLUMNS = [
    *BASE_FEATURE_COLUMNS,
    *SPECTRAL_FILTER_COLUMNS,
    *LULC_ALL_COVERAGE_COLUMNS,
    *NIGHTLIGHT_FEATURE_COLUMNS,
    *POPULATION_SOURCE_COLUMNS.values(),
]

TARGET_COLUMN = "LST"
DEFAULT_SCALE_M = 30
# Spatial CVのブロックサイズ（m）の既定値。argparseの`default`と
# `build_filtered_sample`の既定値の両方がこの定数を参照する
# （`--block-size-m`のhelp文言に既定値の性質の説明がある）。
DEFAULT_BLOCK_SIZE_M = 2_700
VALID_GIS_MASK_COLUMN = "VALID_GIS_MASK"
# BUILDING_HEIGHT_COLUMNSの0補完可否を判定する基準列。両方0なら「建物が無い」ため
# 0mとみなす（BUILD_COV単独では小規模建物の取りこぼしを誤検出するため、
# BUILD_DENとのAND条件にする。fill_missing_building_heightsのdocstring参照）。
BUILD_COVERAGE_COLUMN = "BUILD_COV"
BUILD_DENSITY_COLUMN = "BUILD_DEN"
# 建物高さを補完した行を追跡するための内部一時列。フィルタ・サンプリングを経ても
# どのセルが補完対象だったかを追えるようにするための列で、`filter_valid_rows` /
# `sample_dataset` は列を素通りさせる（`.loc[mask]` / `.sample()` は他の列を
# 保持するため）。最終的な戻り値（`sampled`）には残さない（内部実装の詳細のため）。
BUILDING_HEIGHT_FILLED_COLUMN = "_BUILDING_HEIGHT_FILLED"


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    """コマンドライン引数を解析する。

    Args:
        argv: 解析対象の引数リスト。`None` の場合は `sys.argv` から読む
            （テストで既定値以外を指定しやすくするための引数）。
    Returns:
        解析済みの引数オブジェクト。
    """
    parser = argparse.ArgumentParser(
        description="RQ3のLimitedシナリオをcell_id結合の新経路で評価する。"
    )
    parser.add_argument(
        "--dataset-path", type=Path, default=DEFAULT_DATASET_PATH, help="入力GeoPackageのパス"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help=(
            "出力先ディレクトリ。未指定なら DEFAULT_OUTPUT_DIR（--evaluation-cells 指定時は"
            "その名前に _common_evaluation を付けた別ディレクトリ）"
        ),
    )
    parser.add_argument(
        "--scale", type=int, default=DEFAULT_SCALE_M, help="正準グリッドの解像度（m）"
    )
    parser.add_argument(
        "--lst-valid-ratio-threshold",
        type=float,
        default=0.5,
        help="LST_VALID_RATIOの下限（この値以上のセルを残す）",
    )
    parser.add_argument(
        "--require-valid-gis-mask",
        action="store_true",
        help=(
            "指定すると VALID_GIS_MASK == 1 のセルに限定する感度分析として実行する"
            "（既定は VALID_GIS_MASK を課さず有効域全体を対象にする）。"
        ),
    )
    parser.add_argument(
        "--sample-size", type=int, default=100_000, help="抽出するサンプル数（0で全件）"
    )
    parser.add_argument("--random-state", type=int, default=42, help="乱数シード")
    parser.add_argument("--cv-splits", type=int, default=5, help="Spatial CVの分割数（2以上）")
    parser.add_argument(
        "--block-size-m",
        type=int,
        default=DEFAULT_BLOCK_SIZE_M,
        help=(
            "Spatial CVのブロックサイズ（m）。scaleの倍数である必要がある"
            "（compute_block_cellsが検証する）。既定の2700mはSNAP_UNIT_M（900m）の"
            "倍数でもあり、30/90/300mのいずれでもブロック境界が厳密に一致するが、"
            "この900m倍数の性質は既定値以外を指定した場合には保証されない。"
        ),
    )
    parser.add_argument("--shap-sample-size", type=int, default=2_000, help="SHAP評価サンプル数")
    parser.add_argument("--shap-background-size", type=int, default=500, help="SHAP背景データ数")
    parser.add_argument("--rf-trees", type=int, default=300, help="ランダムフォレストの決定木本数")
    parser.add_argument(
        "--variable-set",
        choices=VARIABLE_SETS,
        default=DEFAULT_VARIABLE_SET,
        help=(
            "投入する説明変数の構成。spectral は分光指数（NDVI/NDBI/NDWI）のみ、"
            "coverage は土地被覆クラス別面積率のみ、both は両方を投入する"
            "（建物・道路・標高・人口・夜間光はいずれの構成にも共通して入る）。"
        ),
    )
    parser.add_argument(
        "--building-height",
        choices=BUILDING_HEIGHT_MODES,
        default=DEFAULT_BUILDING_HEIGHT_MODE,
        help=(
            "モデルへ投入する建物高さ列の構成。both は BUILD_H_MEAN と BUILD_H_MAX を"
            "2列とも投入する、mean / max はどちらか1列だけを投入する、"
            "pc1 は2列を標準化して第1主成分へ合成した1列を投入する。"
            "既定の mean は高さ2列の多重共線性を避けつつ意味が直接読める構成である。"
            "いずれの構成でも非NULLを要求するフィルタ列は2列のまま変えないため、"
            "構成間で分析サンプルは同一になる。"
        ),
    )
    parser.add_argument(
        "--water-index",
        choices=WATER_INDEX_MODES,
        default=None,
        help=(
            "分光指数ブロックの水指数の構成。ndwi は NDVI・NDBI・NDWI を投入する、"
            "none は NDWI を除外する、pc1 は NDVI と NDWI を標準化して第1主成分へ"
            "合成した1列で置き換える、mndwi は NDWI を MNDWI へ差し替える。"
            f"省略時は {DEFAULT_WATER_INDEX_MODE}。分光指数を投入しない"
            " --variable-set coverage とは併用できない。いずれの構成でも非NULLを要求する"
            "フィルタ列は NDVI・NDBI・NDWI・MNDWI の4列のまま変えないため、"
            "構成間で分析サンプルは同一になる。"
        ),
    )
    parser.add_argument(
        "--population-source",
        nargs="+",
        choices=[*POPULATION_SOURCE_COLUMNS, POPULATION_SOURCE_NONE],
        default=list(DEFAULT_POPULATION_SOURCES),
        help=(
            "モデルへ投入する人口密度のデータソース（複数指定可）。"
            f"{POPULATION_SOURCE_NONE} は人口を投入しない指定であり、他の値とは併用できない。"
        ),
    )
    parser.add_argument(
        "--analysis-area",
        choices=ANALYSIS_AREAS,
        default=ANALYSIS_AREA_ROI,
        help=(
            "分析対象範囲。roi は IN_ANALYSIS_AREA == 1 のセル（従来どおり）、survey は"
            "さらに IN_ANALYSIS_AREA_SURVEY == 1（測量GIS範囲）に絞る。survey には"
            "mask_survey テーブルを結合したデータセットが必要。"
        ),
    )
    parser.add_argument(
        "--diagnose-only",
        action="store_true",
        help=(
            "相関行列・VIF・フィルタ後母数のみを出力し、モデル学習・SHAPを実行せずに"
            "終了する（多重共線性の診断を、RF学習を待たずに行うための入口）。"
        ),
    )
    parser.add_argument(
        "--evaluation-cells",
        type=Path,
        default=None,
        help=(
            "シナリオ間で共通の評価セル CSV（build_common_evaluation_set.py の出力）。"
            "指定すると標本抽出と GroupKFold の代わりに、CSV の cell_id を CSV の行順で選び、"
            "CSV の fold 列で Spatial CV を行う。対になるメタデータと引数が一致しなければ停止する。"
        ),
    )
    args = parser.parse_args(argv)
    if args.output_dir is None:
        args.output_dir = (
            DEFAULT_OUTPUT_DIR
            if args.evaluation_cells is None
            else resolve_evaluation_output_dir(DEFAULT_OUTPUT_DIR)
        )

    sources = args.population_source
    duplicated = sorted({source for source in sources if sources.count(source) > 1})
    if duplicated:
        parser.error(f"--population-source に重複した指定があります: {duplicated}")
    if POPULATION_SOURCE_NONE in args.population_source and len(args.population_source) > 1:
        parser.error(
            f"--population-source の {POPULATION_SOURCE_NONE} は他の値と併用できません: "
            f"{args.population_source}"
        )

    # 水指数の構成は分光指数ブロックを投入する変数セットでのみ意味を持つ。
    # 既定値を None にして「明示指定の有無」で判定するのは、既定値そのものを
    # 比較すると、既定を変えた瞬間に coverage の既存コマンドが通らなくなるため。
    if args.variable_set == VARIABLE_SET_COVERAGE:
        if args.water_index is not None:
            parser.error(
                "--water-index は分光指数を投入しない --variable-set coverage とは"
                f"併用できません: {args.water_index}"
            )
    elif args.water_index is None:
        args.water_index = DEFAULT_WATER_INDEX_MODE
    return args


def resolve_population_columns(population_sources: Sequence[str]) -> list[str]:
    """人口密度のデータソース指定を列名へ変換する。

    Args:
        population_sources: `--population-source` の値
            （`POPULATION_SOURCE_COLUMNS` のキー、または `POPULATION_SOURCE_NONE`）。
    Returns:
        投入する人口密度の列名リスト。`POPULATION_SOURCE_NONE` を指定した場合は空。
    Raises:
        ValueError: 未知のデータソース識別子が含まれる場合、または
            `POPULATION_SOURCE_NONE` が他の値と併用されている場合。
    """
    if list(population_sources) == [POPULATION_SOURCE_NONE]:
        return []

    # 併用は `parse_arguments` でも弾いているが、本関数を直接呼ぶ経路では
    # 「未知のデータソース」という誤った理由のエラーになるため、ここでも判定する。
    if POPULATION_SOURCE_NONE in population_sources:
        raise ValueError(
            f"{POPULATION_SOURCE_NONE} は他の人口密度データソースと併用できません: "
            f"{list(population_sources)}。"
        )

    unknown = [source for source in population_sources if source not in POPULATION_SOURCE_COLUMNS]
    if unknown:
        raise ValueError(
            f"未知の人口密度データソースです: {unknown}"
            f"（対応: {', '.join(POPULATION_SOURCE_COLUMNS)}）。"
        )
    return [POPULATION_SOURCE_COLUMNS[source] for source in population_sources]


def resolve_auxiliary_mask_columns(population_sources: Sequence[str]) -> list[str]:
    """人口・夜間光の有効域品質列を、選択した人口ソースに応じて組み立てる。

    人口・夜間光は非NULL要求（`feature_columns`）ではなくこの品質列でフィルタする
    （理由は `resolve_filter_columns` のdocstring参照）。夜間光
    （`NIGHTLIGHT_FEATURE_COLUMNS`）は `--population-source` の値に関わらず
    常に投入するため、`VALID_NTL_MASK_COLUMN` は無条件で含める。

    Args:
        population_sources: `--population-source` の値。
    Returns:
        `filter_valid_rows` の `required_mask_columns` へ追加する品質列名の
        リスト（選択した人口ソースごとの品質列 + `VALID_NTL_MASK_COLUMN`）。
        `POPULATION_SOURCE_NONE` を指定した場合は `VALID_NTL_MASK_COLUMN` のみ。
    Raises:
        ValueError: 未知のデータソース識別子が含まれる場合、または
            `POPULATION_SOURCE_NONE` が他の値と併用されている場合
            （`resolve_population_columns` の検証を再利用する）。
    """
    # 列名自体は使わないが、`resolve_population_columns` の検証（未知のデータ
    # ソース・NONEの併用）を再利用し、同じ検証ロジックを二重に持たない。
    resolve_population_columns(population_sources)
    if list(population_sources) == [POPULATION_SOURCE_NONE]:
        return [VALID_NTL_MASK_COLUMN]
    return [
        *(POPULATION_SOURCE_MASK_COLUMNS[source] for source in population_sources),
        VALID_NTL_MASK_COLUMN,
    ]


def resolve_building_height_columns(building_height_mode: str) -> list[str]:
    """建物高さ構成の指定から、モデルへ投入する建物高さ列の列名を求める。

    `BUILD_H_MEAN` と `BUILD_H_MAX` は同一の建物ポリゴンから集計した高さであり
    強く相関する。2列とも投入するとVIFが危険水準（>10）に達し、標準化係数を
    個別の寄与として読めなくなるため、投入する高さ列を切り替えられるようにする。

    **`BUILDING_HEIGHT_MODE_PC1` が返す `BUILDING_HEIGHT_PC1_COLUMN` は入力データ
    セットには存在しない合成列である**（`add_building_height_pc1` が分析サンプル上で
    作る）。そのため非NULL要求のフィルタ列には使えず、`resolve_filter_columns` は
    構成に依らず `BUILDING_HEIGHT_MODE_BOTH` を渡す。

    Args:
        building_height_mode: `BUILDING_HEIGHT_MODES` のいずれか。
    Returns:
        投入する建物高さ列の列名リスト。
    Raises:
        ValueError: `building_height_mode` が対応外の場合。
    """
    if building_height_mode not in BUILDING_HEIGHT_MODES:
        raise ValueError(
            f"対応していない建物高さ構成です: {building_height_mode}"
            f"（対応: {', '.join(BUILDING_HEIGHT_MODES)}）。"
        )
    if building_height_mode == BUILDING_HEIGHT_MODE_BOTH:
        return list(BUILDING_HEIGHT_COLUMNS)
    if building_height_mode == BUILDING_HEIGHT_MODE_MEAN:
        return [BUILDING_HEIGHT_MEAN_COLUMN]
    if building_height_mode == BUILDING_HEIGHT_MODE_MAX:
        return [BUILDING_HEIGHT_MAX_COLUMN]
    return [BUILDING_HEIGHT_PC1_COLUMN]


def resolve_spectral_columns(water_index_mode: str) -> list[str]:
    """水指数の構成の指定から、モデルへ投入する分光指数ブロックの列名を求める。

    NDVI と NDWI はどちらも NIR を含み符号が逆であるため、構造的に強い負の相関を
    持つ（両方を投入すると VIF が危険水準に達する）。この共線性への対処を構成として
    切り替えられるようにする。NDBI はどの構成にも入る。

    **`WATER_INDEX_MODE_PC1` が返す `VEGETATION_WATER_PC1_COLUMN` は入力データ
    セットには存在しない合成列である**（`add_vegetation_water_pc1` が分析サンプル上で
    作る）。そのため非NULL要求のフィルタ列には使えず、`resolve_filter_columns` は
    構成に依らず元の4列（`SPECTRAL_FILTER_COLUMNS`）を要求する。

    Args:
        water_index_mode: `WATER_INDEX_MODES` のいずれか。
    Returns:
        投入する分光指数の列名リスト。
    Raises:
        ValueError: `water_index_mode` が対応外の場合。
    """
    if water_index_mode not in WATER_INDEX_MODES:
        raise ValueError(
            f"対応していない水指数の構成です: {water_index_mode}"
            f"（対応: {', '.join(WATER_INDEX_MODES)}）。"
        )
    if water_index_mode == WATER_INDEX_MODE_NDWI:
        return list(SPECTRAL_FEATURE_COLUMNS)
    if water_index_mode == WATER_INDEX_MODE_NONE:
        return [VEGETATION_INDEX_COLUMN, BUILT_UP_INDEX_COLUMN]
    if water_index_mode == WATER_INDEX_MODE_PC1:
        return [BUILT_UP_INDEX_COLUMN, VEGETATION_WATER_PC1_COLUMN]
    return [VEGETATION_INDEX_COLUMN, BUILT_UP_INDEX_COLUMN, MNDWI_COLUMN]


def resolve_feature_columns(
    variable_set: str,
    population_sources: Sequence[str],
    building_height_mode: str = DEFAULT_BUILDING_HEIGHT_MODE,
    water_index_mode: str | None = DEFAULT_WATER_INDEX_MODE,
) -> list[str]:
    """変数セット・建物高さ構成・水指数構成・人口ソースの指定から、モデルへ投入する説明変数の列名を組み立てる。

    共通ベース（建物・道路・標高・人口・夜間光）を先に並べ、差し替え対象の
    ブロック（分光指数・土地被覆クラス別面積率）を後ろに置く。列順は
    重要度CSV・VIF・SHAPの並び順にそのまま現れるため、構成間で共通部分の
    並びが揃うようにしている。建物高さブロックも共通ベースの位置のまま
    差し替えるため、`building_height_mode` を変えても他の列の並びは動かない。
    分光指数ブロックの中身は `water_index_mode` で差し替える
    （`resolve_spectral_columns` 参照）。

    Args:
        variable_set: `VARIABLE_SETS` のいずれか。
        population_sources: `--population-source` の値。
        building_height_mode: `BUILDING_HEIGHT_MODES` のいずれか。既定は
            `DEFAULT_BUILDING_HEIGHT_MODE`。
        water_index_mode: `WATER_INDEX_MODES` のいずれか。既定は
            `DEFAULT_WATER_INDEX_MODE`。分光指数ブロックを投入しない `coverage` では
            参照しない（CLIでは `coverage` との明示的な併用を `parse_arguments` が拒否し、
            `None` を渡す）。
    Returns:
        説明変数の列名リスト。
    Raises:
        ValueError: `variable_set`・`building_height_mode`・`water_index_mode`
            （分光指数ブロックを投入する場合）が対応外の場合、または
            `population_sources` に未知のデータソース識別子が含まれる場合。
    """
    if variable_set not in VARIABLE_SETS:
        raise ValueError(
            f"対応していない変数セットです: {variable_set}（対応: {', '.join(VARIABLE_SETS)}）。"
        )

    feature_columns = [
        *BUILDING_FOOTPRINT_FEATURE_COLUMNS,
        *resolve_building_height_columns(building_height_mode),
        *OTHER_BASE_FEATURE_COLUMNS,
        *resolve_population_columns(population_sources),
        *NIGHTLIGHT_FEATURE_COLUMNS,
    ]
    if variable_set in (VARIABLE_SET_SPECTRAL, VARIABLE_SET_BOTH):
        feature_columns.extend(resolve_spectral_columns(water_index_mode))
    if variable_set in (VARIABLE_SET_COVERAGE, VARIABLE_SET_BOTH):
        feature_columns.extend(LULC_FEATURE_COLUMNS)
    return feature_columns


def resolve_filter_columns() -> list[str]:
    """非NULLを要求してフィルタに使う列名を、変数セットに依らず一定に組み立てる。

    **モデルへ投入する列（`resolve_feature_columns`）とは別物である。** フィルタ列を
    投入列と一致させると、変数セットごとにフィルタ後の母数が変わり、本スクリプトの
    目的である「分光指数 vs 被覆率型のどちらが LST をよりよく説明するか」の比較が
    母数差の影響と混ざる。比較軸（`--variable-set`）で母数を揃えるため、3構成の
    和集合＝`both` の列を常に要求する。

    これは衛星有効性の担保も兼ねる。`filter_valid_rows` は `VALID_SATELLITE_MASK`
    を独立の条件として課さず、「分光指数の非NULL要求が包含する」ことを前提にして
    いる。投入列でフィルタすると `coverage` 構成でこの前提が崩れ、分光指数が
    すべてNULLのセル（雲マスク由来の欠測）が `coverage` のときだけ母集団へ
    混入する。

    建物高さ構成（`--building-height`）についても同じ理由で `both` を固定し、
    **投入する高さ列が1本でも `BUILD_H_MEAN`・`BUILD_H_MAX` の両方に非NULLを要求
    する**。片方だけを要求すると、もう片方だけが欠測のセルが構成によって出入りし、
    3構成の比較が母数差と混ざる。主成分構成で投入する `BUILD_H_PC1` は入力データ
    セットに存在しない合成列であり、そもそもフィルタ列には使えない。

    水指数の構成（`--water-index`）についても同じ理由で、**投入する水指数に依らず
    NDVI・NDBI・NDWI・MNDWI の4列すべてに非NULLを要求する**
    （`SPECTRAL_FILTER_COLUMNS`）。このため MNDWI 列を持たないデータセット
    （MNDWI 追加前の衛星指標から作ったもの）は、どの構成でも実行できない。
    主成分構成の `VEG_WATER_PC1` も合成列であり、フィルタ列には使えない。

    **人口・夜間光はここに含めない。** 両者はROIクリップと粗い画素（LandScan約
    920m・VIIRS約460m）に起因する境界帯状の欠測を持ち、この欠測を「非NULL要求の
    副作用」ではなく明示的な有効域として扱う方針にしたため、`build_dataset.py` が
    付与する品質列（`VALID_POP_<ソース>_MASK` / `VALID_NTL_MASK`）で判定する
    （`resolve_auxiliary_mask_columns` 参照。呼び出し側が `required_mask_columns`
    へ追加する）。人口だけ選択した版のみを要求する（3版すべてを要求すると、
    投入しない版の欠測で母数が減る）という既存の考え方は、判定材料を品質列へ
    移してもそのまま引き継ぐ。

    **ここに残す（`feature_columns` で非NULLを要求し続ける）理由**: 品質列へ
    移すと `filter_valid_rows` の判定順序が変わり（`required_mask_columns` は
    `target_available` より前の段階で課される）、`summarize_filter_dropout` の
    列別・要因グループ別の内訳集計（`target_available` を基準とする）から見えなく
    なる。建物・道路・標高・分光指数・土地被覆はラン単位の欠測要因として内訳を
    追う価値があるため、影響範囲をここに限定する。人口・夜間光のROI全域での
    要因別内訳は `diagnose_nodata_dropout.py` が別途担う。

    Returns:
        非NULLを要求する列名リスト。
    """
    return [
        *BUILDING_FOOTPRINT_FEATURE_COLUMNS,
        *BUILDING_HEIGHT_COLUMNS,
        *OTHER_BASE_FEATURE_COLUMNS,
        *SPECTRAL_FILTER_COLUMNS,
        *LULC_FEATURE_COLUMNS,
    ]


def resolve_filter_dropout_column_groups(filter_columns: Sequence[str]) -> dict[str, list[str]]:
    """フィルタ列を、脱落診断（`summarize_filter_dropout`）の要因グループへ分類する。

    `filter_columns`（`resolve_filter_columns` の戻り値）の全列を
    `"building_height"` / `"population"` / `"nighttime_light"` / `"other"` の
    いずれか1つに分類する。どの列をどの要因とみなすかはLimited固有の判断であり、
    シナリオ非依存の `summarize_filter_dropout` へ埋め込まず、このエントリ
    スクリプト側に置く。

    `BUILD_H_MEAN`・`BUILD_H_MAX` は同一の建物ポリゴンから集計した高さで、
    同時にNULL/非NULLになる想定のため1グループにまとめる
    （`fill_missing_building_heights` のdocstring参照）。

    **`"population"`・`"nighttime_light"` は常に空リストになる。** 人口・夜間光は
    有効域品質列（`resolve_auxiliary_mask_columns`）で判定するようになり
    `filter_columns`（`resolve_filter_columns` の戻り値）に含まれなくなったため
    （`resolve_filter_columns` のdocstring参照）。`summarize_filter_dropout` は
    空グループを許容するため、キー自体は出力スキーマの安定のため残す。ROI全域での
    人口・夜間光の要因別内訳（境界帯型／WorldPopマスク型の区別を含む）は
    `diagnose_nodata_dropout.py` が別途担う。

    Args:
        filter_columns: `resolve_filter_columns` の戻り値。
    Returns:
        グループ名をキー、そのグループに属する列名リストを値とする辞書。
        `filter_columns` の並び順を保つ。
    """
    building_height = [c for c in filter_columns if c in BUILDING_HEIGHT_COLUMNS]
    population = [c for c in filter_columns if c in POPULATION_SOURCE_COLUMNS.values()]
    nighttime_light = [c for c in filter_columns if c in NIGHTLIGHT_FEATURE_COLUMNS]
    classified = {*building_height, *population, *nighttime_light}
    other = [c for c in filter_columns if c not in classified]
    return {
        "building_height": building_height,
        "population": population,
        "nighttime_light": nighttime_light,
        "other": other,
    }


def resolve_required_mask_columns(
    population_sources: Sequence[str],
    analysis_area: str = ANALYSIS_AREA_ROI,
    require_valid_gis_mask: bool = False,
) -> tuple[str, ...]:
    """`== 1` を要求する品質列名を、人口ソース・分析対象範囲・感度分析の指定から組み立てる。

    有効母集団の定義の一部であり、`prepare_run` と、シナリオ間で共通の評価セル集合を
    作る処理の両方がこの関数を呼ぶ（条件を呼び出し側で書き直さないため）。
    人口・夜間光は非NULL要求ではなく有効域品質列で判定する
    （`resolve_filter_columns` / `resolve_auxiliary_mask_columns` のdocstring参照）。

    Args:
        population_sources: `--population-source` の値。
        analysis_area: 分析対象範囲（`ANALYSIS_AREAS` のいずれか）。既定は `roi`。
        require_valid_gis_mask: `--require-valid-gis-mask` の値。`True` なら
            `VALID_GIS_MASK_COLUMN` を末尾に加える（感度分析）。
    Returns:
        品質列名のタプル（既定の品質列・分析対象範囲・人口/夜間光・GISマスクの順）。
    Raises:
        ValueError: `analysis_area` が対応外の場合、または `population_sources` が
            不正な場合（`resolve_auxiliary_mask_columns` 参照）。
    """
    required_mask_columns = (
        *DEFAULT_REQUIRED_MASK_COLUMNS,
        *resolve_analysis_area_mask_columns(analysis_area),
        *resolve_auxiliary_mask_columns(population_sources),
    )
    if require_valid_gis_mask:
        required_mask_columns = (*required_mask_columns, VALID_GIS_MASK_COLUMN)
    return required_mask_columns


def drop_constant_features(
    dataframe: pd.DataFrame, feature_columns: Sequence[str]
) -> tuple[list[str], list[str]]:
    """分散が0の特徴量列を、モデル学習・VIF算出の対象から外す。

    定数列を残すと、分散0の列は決定係数を定義できないため `compute_vif` が `inf` を
    返し、**完全共線と同じ形で報告される**。これは実体のある共線性ではなく定数列に
    起因する偽陽性であり、多重共線性の診断そのものを汚染する。

    データ依存の判定にするのは、ソース固定の除外リストでは対応できないためである。
    たとえば主ソース GLC_FCS30D はハノイROIに裸地クラスの画素を1つも持たないため
    `LULC_BARE_COV` が全セルで厳密に0.0になるが、副ソース Esri では非0になりうる。

    **判定は母集団ではなく、渡されたデータフレーム（実運用では分析サンプル）を
    対象に行う。** VIF も同じサンプルで算出するため、判定対象を揃えないと
    「母集団では非定数だがサンプルでは定数」の列が残って VIF が `inf` になる。
    代償として、母集団での出現頻度が低いクラスは `--sample-size` /
    `--random-state` によって除外されたりされなかったりしうる。ラン間で構成が
    変わったことを後から追えるよう、除外した列名は結果JSONへ記録する。

    Args:
        dataframe: 判定対象のデータフレーム（`feature_columns` を含む）。
        feature_columns: 判定する説明変数の列名。
    Returns:
        （残した列名リスト, 除外した列名リスト）のタプル。順序は
        `feature_columns` の並びを保つ。
    """
    kept: list[str] = []
    dropped: list[str] = []
    for column in feature_columns:
        # nunique() は既定でNaNを数えない。ここへ来る時点で filter_valid_rows により
        # 特徴量列は非NULLに揃っているため、0または1なら定数列とみなせる。
        if dataframe[column].nunique(dropna=True) <= 1:
            dropped.append(column)
            continue
        kept.append(column)
    return kept, dropped


def summarize_vegetation_shap(
    mean_abs_shap: dict[str, float], feature_columns: Sequence[str]
) -> dict[str, object] | None:
    """植生被覆率の寄与を、土地被覆クラス列のSHAP値の事後合算として求める。

    植生被覆率は独立した説明変数として投入しない（モジュール冒頭の
    `VEGETATION_COVERAGE_COLUMNS` のコメント参照）。代わりに樹林・草地低木の
    平均絶対SHAP値を合算する。この合算は符号付きSHAP値を先に合算した場合と
    一致せず、グループ寄与の**上限**にあたる（`VEGETATION_COVERAGE_COLUMNS`
    のコメント参照）。

    Args:
        mean_abs_shap: `compute_shap_outputs` が返す `mean_abs_shap`
            （特徴量名をキー、平均絶対SHAP値を値とする辞書）。
        feature_columns: 実際にモデルへ投入した説明変数の列名。
    Returns:
        合算結果の辞書。植生クラス列が1つもモデルに入っていない場合は `None`
        （分光指数のみの構成では合算する対象が無いため）。
    """
    included = [column for column in VEGETATION_COVERAGE_COLUMNS if column in feature_columns]
    if not included:
        return None

    return {
        "columns": included,
        "excluded_columns": [
            column for column in VEGETATION_COVERAGE_COLUMNS if column not in included
        ],
        "mean_abs_shap_sum": float(sum(mean_abs_shap[column] for column in included)),
        "note": (
            "植生被覆率は独立変数として投入せず、樹林・草地低木クラスの平均絶対SHAP値を"
            "事後合算した値を記録する。符号付きSHAP値を先に合算した場合と一致せず、"
            "グループ寄与の上限にあたる。"
        ),
    }


def resolve_output_stem(
    dataset_path: Path,
    variable_set: str,
    population_sources: Sequence[str],
    require_valid_gis_mask: bool,
    building_height_mode: str = DEFAULT_BUILDING_HEIGHT_MODE,
    water_index_mode: str | None = DEFAULT_WATER_INDEX_MODE,
    analysis_area: str = ANALYSIS_AREA_ROI,
) -> str:
    """データセットパスと実行条件から出力ファイル名の接頭辞を求める。

    構成の異なるランを同一ディレクトリへ出力しても上書きしないよう、
    `{データセットstem}_{変数セット}[_bh_{建物高さ}][_wi_{水指数}][_pop_{ソース}...][_gismask][_area_{範囲}]`
    の順で組み立てる。これにより出力ファイル名自体が実行条件を示す。

    **省略の基準が人口ソースと建物高さ・水指数で異なる。**

    - **人口ソースは既定（`DEFAULT_POPULATION_SOURCES`）の場合は付けない。**
      既定から変えたランだけが名前に現れるようにして、既存の出力名との差分を
      変数セットの追加だけに抑えるためである。
    - **建物高さは既定ではなく `BUILDING_HEIGHT_MODE_BOTH` という値の場合に付けない。**
      建物高さは比較の結果しだいで `DEFAULT_BUILDING_HEIGHT_MODE` そのものが
      変わりうる軸である。既定を基準に省略すると、既定を変えた瞬間に新しい既定
      （例: `mean`）の出力名が `_bh_mean` 無しの形へ移り、**`both` で実行済みの
      既存ランの出力ファイルと衝突して上書きする**。値を基準にすれば既定を
      変えても既存の出力名は動かない。
    - **水指数も同じ理由で、既定ではなく `WATER_INDEX_MODE_NDWI` という値の場合に
      付けない。** 水指数を持たない `coverage`（`water_index_mode` が `None`）にも
      付けない。
    - **`_gismask` は末尾に置く。** 感度分析の印を末尾に付ける既存の規約を保つ。
    - **分析対象範囲は `roi` という値の場合に付けず、それ以外は `_gismask` の後ろに
      `_area_{範囲}` を付ける。** 建物高さ・水指数と同じく値を基準に省略し、
      既存の出力名を動かさない。範囲の絞り込みも感度分析の印として末尾に置く。
      部品の規則は `analysis_area_output_part` に一本化し、Satellite Only と共有する。

    Args:
        dataset_path: 分析用データセットGeoPackageのパス。
        variable_set: `VARIABLE_SETS` のいずれか。
        population_sources: `--population-source` の値。
        require_valid_gis_mask: `VALID_GIS_MASK == 1` を課す感度分析かどうか。
        building_height_mode: `BUILDING_HEIGHT_MODES` のいずれか。既定は
            `DEFAULT_BUILDING_HEIGHT_MODE`。
        water_index_mode: `WATER_INDEX_MODES` のいずれか、または水指数を持たない
            構成での `None`。既定は `DEFAULT_WATER_INDEX_MODE`。
        analysis_area: `ANALYSIS_AREAS` のいずれか。既定は `ANALYSIS_AREA_ROI`。
    Returns:
        出力ファイル名の接頭辞。
    """
    parts = [dataset_path.stem, variable_set]
    if building_height_mode != BUILDING_HEIGHT_MODE_BOTH:
        parts.append(f"bh_{building_height_mode}")
    if water_index_mode is not None and water_index_mode != WATER_INDEX_MODE_NDWI:
        parts.append(f"wi_{water_index_mode}")
    if list(population_sources) != list(DEFAULT_POPULATION_SOURCES):
        parts.extend(f"pop_{source}" for source in population_sources)
    if require_valid_gis_mask:
        parts.append("gismask")
    area_part = analysis_area_output_part(analysis_area)
    if area_part:
        parts.append(area_part)
    return "_".join(parts)


def fill_missing_building_heights(dataframe: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """建物が存在しないセルに限り、建物高さ列のNULLを0で補完する。

    `BUILD_H_MEAN`/`BUILD_H_MAX` は、高さが取れる建物が1つも無いセルでNULLになる
    （`src.analysis.urban_params.params.buildings._aggregate_heights`）。この
    NULLには「建物が無い」場合と「建物はあるが高さが得られない」場合の2種類が
    混在する。前者のみ「建物が無い ⇒ 建物高さ0m」として0補完し、後者は真の欠落
    として補完せず、後段の `filter_valid_rows` の非NULL要求で除外させる。

    「建物が無い」の判定は `BUILD_COV == 0`（被覆率）単独ではなく
    `BUILD_COV == 0 AND BUILD_DEN == 0`（棟数密度も0）で行う。`BUILD_COV` と
    `BUILD_DEN` は逆方向に取りこぼすため、どちらか一方だけでは「建物が無い」
    を判定できない。`BUILD_COV` はfineグリッドへのラスタ化による近似であり、
    `docs/01_planning/gis_data/gis_data_buildings.md`「小さい建物の取りこぼし」
    に実測があるとおり、30mでは建物の重心が存在するセル（`BUILD_DEN > 0`）の
    14.0%で `BUILD_COV == 0` になる（GBAの建物の80.7%が100m²未満で、fine 10m
    セルの中心を1つも含まない場合に被覆率へ寄与しないため）。逆に `BUILD_DEN`
    は建物重心の帰属方式であるため、輪郭だけが隣セルへ張り出した大きい建物を
    取りこぼす（重心は隣セルに帰属する）。両者のANDを取ることで、どちらか
    一方が拾えれば「建物が無い」とは判定しない実用上の近似としている
    （AND条件も論理的な証明ではなく近似であり、重心が隣セルにあり、かつ
    当該セル内でfineセル中心を1つも覆わない薄い張り出しは両方0になりうる）。

    9変数構成を維持したまま有効域を最大化するためのLimited固有の判断であり、
    シナリオ非依存の `filter_valid_rows` へ暗黙に波及させないよう、共通モジュール
    ではなくこのエントリスクリプト側に置く。呼び出し側は `filter_valid_rows` の
    **前**にこの関数を適用する必要がある。

    **前提（未対応の既知の制約）**: 建物データがROI全域をカバーしていることを
    前提とし、建物データ固有のカバレッジ確認（データが届いていない領域かどうか）
    は行わない。現在の主ソース（GBA）はROI全域取得済みでこの前提が成立している
    （`docs/01_planning/available_gis_data.md` 参照）が、カバレッジが不完全な
    建物データソースへ切り替えた場合、カバレッジ外のセルを「建物が無い」として
    誤って0.0補完しうる。詳細は `docs/02_methods/analysis_workflow.md` の
    該当節を参照。

    Args:
        dataframe: `load_analysis_dataset` の戻り値
            （`BUILDING_HEIGHT_COLUMNS`・`BUILD_COVERAGE_COLUMN`・
            `BUILD_DENSITY_COLUMN` を含む）。
    Returns:
        補完後のデータフレームと、補完したセル数（`BUILDING_HEIGHT_COLUMNS` の
        いずれかを補完した行数。両列とも同時にNULL/非NULLになる想定のため、
        実質的にはどちらの列で数えても同じ値になる）のタプル。
    Raises:
        ValueError: `dataframe` に `BUILDING_HEIGHT_COLUMNS`・
            `BUILD_COVERAGE_COLUMN`・`BUILD_DENSITY_COLUMN` のいずれかの列が
            存在しない場合。
    """
    required_columns = [*BUILDING_HEIGHT_COLUMNS, BUILD_COVERAGE_COLUMN, BUILD_DENSITY_COLUMN]
    missing_columns = [column for column in required_columns if column not in dataframe.columns]
    if missing_columns:
        raise ValueError(f"次の列がデータセットに存在しません: {missing_columns}")

    filled = dataframe.copy()
    # BUILD_COV・BUILD_DENはいずれも建物が1つも無いセルで演算を経ずに厳密な0.0
    # になる（BUILD_COVはfine grid二値マスクの平均、BUILD_DENは建物カウントの
    # 面積除算。いずれも分子が整数0であり丸め誤差は生じない）ため、「==0」の
    # 完全一致比較で「建物が無い」ケースを検出できる。
    no_building_mask = (filled[BUILD_COVERAGE_COLUMN] == 0) & (filled[BUILD_DENSITY_COLUMN] == 0)
    fillable_mask = pd.Series(False, index=filled.index)
    for column in BUILDING_HEIGHT_COLUMNS:
        column_mask = no_building_mask & filled[column].isna()
        fillable_mask |= column_mask
        filled.loc[column_mask, column] = 0.0

    # フィルタ・サンプリング後も「どのセルが補完対象だったか」を追跡できるよう、
    # マスクを列としても残す（呼び出し側の build_filtered_sample が、最終的な
    # 分析サンプルに残った補完セル数を集計するために使う）。
    filled[BUILDING_HEIGHT_FILLED_COLUMN] = fillable_mask
    return filled, int(fillable_mask.sum())


def load_scenario_dataset(
    dataset_path: Path,
    population_sources: Sequence[str],
    analysis_area: str = ANALYSIS_AREA_ROI,
) -> pd.DataFrame:
    """Limited の分析に使う列だけを読み込み、フィルタに必要な列の有無を検査する。

    相関行列は全候補列を対象とするため、モデルへ投入しない候補列も読み込む。
    分析対象範囲の品質列は、フィルタ条件（`resolve_required_mask_columns`）だけで
    なく読込列にも加える。読込列に無いと列が読まれず、
    `require_analysis_area_columns` が常に停止する。

    Args:
        dataset_path: 分析用データセットGeoPackageのパス。
        population_sources: `--population-source` の値。複数の人口ソースの有効
            母集団を1回の読込から求める場合は、それらをまとめて渡す。
        analysis_area: 分析対象範囲（`ANALYSIS_AREAS` のいずれか）。既定は `roi`。
    Returns:
        読み込んだデータフレーム（建物高さ補完前・フィルタ前の全行）。
    Raises:
        ValueError: `analysis_area`・`population_sources` が不正な場合、分析対象範囲の
            品質列が無い場合、またはフィルタに必要な列がデータセットに無い場合。
    """
    filter_columns = resolve_filter_columns()
    auxiliary_mask_columns = resolve_auxiliary_mask_columns(population_sources)
    analysis_area_mask_columns = resolve_analysis_area_mask_columns(analysis_area)
    # 人口・夜間光の実測値列。品質列（auxiliary_mask_columns）が「揃っているか」を
    # 判定するのに対し、モデルへの投入に使うのはこちらの実測値列である。
    # `filter_columns` から人口・夜間光を除いた分、以下の欠損列チェックだけでは
    # 実測値列自体の欠落を検出できなくなるため、個別に持つ
    # （`resolve_filter_columns` のdocstring参照）。
    auxiliary_value_columns = [
        *resolve_population_columns(population_sources),
        *NIGHTLIGHT_FEATURE_COLUMNS,
    ]

    # 実際に使う列だけを読み込み、他シナリオ用の品質列等の読込コストを避ける
    # （dict.fromkeys で順序を保ったまま重複を除く）。
    required_columns = [
        "cell_id",
        "lon",
        "lat",
        *dict.fromkeys([*filter_columns, *ALL_CANDIDATE_FEATURE_COLUMNS]),
        TARGET_COLUMN,
        IN_ANALYSIS_AREA_COLUMN,
        LST_VALID_RATIO_COLUMN,
        VALID_GIS_MASK_COLUMN,
        *auxiliary_mask_columns,
        *analysis_area_mask_columns,
    ]
    dataframe = load_analysis_dataset(dataset_path, columns=required_columns)
    # 存在しない列は読込時に黙って読み飛ばされるため、読込後に検査する。
    require_analysis_area_columns(dataframe, analysis_area, dataset_path)
    # フィルタ列・有効域品質列・人口/夜間光の実測値列はいずれも投入列の上位集合で
    # あり、変数セットに依らず全て必要になる。
    missing_columns = [
        column
        for column in (*filter_columns, *auxiliary_mask_columns, *auxiliary_value_columns)
        if column not in dataframe.columns
    ]
    if missing_columns:
        raise ValueError(
            f"フィルタに必要な列がデータセットに存在しません: {missing_columns}"
            f"（{dataset_path}）。--variable-set・--water-index の選択に関わらず、"
            "構成間で母数を揃えるため分光指数（MNDWI を含む4列）・土地被覆の両方を"
            "要求します。--population-source の指定と、データセットの生成時に結合した"
            "テーブルを確認してください（MNDWI が無い場合は、MNDWI を含む衛星指標から"
            "idx テーブルとデータセットを再生成する必要があります）。"
        )
    return dataframe


@dataclass(frozen=True)
class ValidPopulationResult:
    """build_valid_population の戻り値。

    有効母集団に加え、フィルタ脱落診断が対象とする補完後の全行（`filled`）も
    返す。補完を2回走らせずに `build_filtered_sample` が両方を使えるようにする
    ためである。

    Attributes:
        population: 有効母集団（建物高さ0補完の後に品質列フィルタを適用した行。
            行の並びは入力のまま）。補完セルの印 `BUILDING_HEIGHT_FILLED_COLUMN`
            （内部用の列）を持つ。
        filled: 建物高さ0補完の後・品質列フィルタの前の全行。
        dataset_filled_cell_count: `filled` での建物高さ補完セル数。
    """

    population: pd.DataFrame
    filled: pd.DataFrame
    dataset_filled_cell_count: int


def build_valid_population(
    dataframe: pd.DataFrame,
    filter_columns: Sequence[str],
    lst_valid_ratio_threshold: float,
    required_mask_columns: tuple[str, ...] = DEFAULT_REQUIRED_MASK_COLUMNS,
) -> ValidPopulationResult:
    """建物高さの補完→品質列フィルタの順に適用し、サンプリング前の有効母集団を求める。

    `fill_missing_building_heights` は `filter_valid_rows` より前に適用する
    必要がある（先に非NULL要求で欠損域を除外すると、補完すべきだった行まで
    落ちてしまうため）。この順序依存を本関数に閉じ込め、`build_filtered_sample`
    と、シナリオ間で共通の評価セル集合を作る処理の両方から呼ぶ
    （有効母集団の定義を呼び出し側で書き直さないため）。

    Args:
        dataframe: `load_scenario_dataset` の戻り値（未加工。補完前でよい）。
        filter_columns: 非NULLを要求する列名（`resolve_filter_columns` の戻り値）。
        lst_valid_ratio_threshold: `LST_VALID_RATIO` の下限。
        required_mask_columns: `== 1` を要求する品質列名
            （`resolve_required_mask_columns` の戻り値）。
    Returns:
        `ValidPopulationResult`。
    """
    filled, dataset_filled_cell_count = fill_missing_building_heights(dataframe)
    population = filter_valid_rows(
        filled,
        feature_columns=list(filter_columns),
        target_column=TARGET_COLUMN,
        lst_valid_ratio_threshold=lst_valid_ratio_threshold,
        required_mask_columns=required_mask_columns,
    )
    return ValidPopulationResult(
        population=population,
        filled=filled,
        dataset_filled_cell_count=dataset_filled_cell_count,
    )


@dataclass(frozen=True)
class FilteredSampleResult:
    """build_filtered_sample の戻り値。

    補完件数を3段階（データセット全体・フィルタ後の母数・最終的な分析サンプル）で
    別々に保持する。段階ごとに規模が大きく異なり（ROI全体で数百万セル→フィルタ後の
    有効域→既定10万件のサンプル）、取り違えると研究記述の母数を誤るため、
    フィールド名で明示的に区別する（`dict[str, object]` にしないのは
    `RandomSplitResult` と同じ理由）。

    Attributes:
        sampled: フィルタ・サンプリング後のデータフレーム（学習・評価に使う実体）。
        dataset_filled_cell_count: 入力 `dataframe`（フィルタ・サンプリング前の
            全体）での建物高さ補完セル数。
        population_size: フィルタ後・サンプリング前の母数（有効域のセル数）。
        population_filled_cell_count: `population_size` のうち建物高さ補完セル数。
        sample_filled_cell_count: 最終的な分析サンプル（`sampled`）に残った
            補完セル数。
        filter_dropout: `summarize_filter_dropout` が返すフィルタ脱落診断
            （`src.common.analysis_dataset` 参照）。基準段階（target_available）
            からの脱落の内訳を要因グループ別に持つ。
    """

    sampled: pd.DataFrame
    dataset_filled_cell_count: int
    population_size: int
    population_filled_cell_count: int
    sample_filled_cell_count: int
    filter_dropout: dict[str, object]


def build_filtered_sample(
    dataframe: pd.DataFrame,
    filter_columns: Sequence[str],
    lst_valid_ratio_threshold: float,
    sample_size: int,
    random_state: int,
    required_mask_columns: tuple[str, ...] = DEFAULT_REQUIRED_MASK_COLUMNS,
    block_size_m: int = DEFAULT_BLOCK_SIZE_M,
    scale: int = DEFAULT_SCALE_M,
    evaluation_cells: pd.DataFrame | None = None,
) -> FilteredSampleResult:
    """建物高さの補完→品質列フィルタ→サンプリング→フィルタ脱落診断の順に適用する。

    補完とフィルタの順序依存は `build_valid_population` に閉じ込めてあり、本関数は
    その戻り値（有効母集団と補完後の全行）を使う。呼び出し側（`build_analysis_sample`）に
    順序を持たせないことで、呼び出し順を誤って補完が空振りする回帰を構造的に防ぐ。

    **Spatial CV用のブロック割り当てとは別物**として、フィルタ脱落診断
    （`summarize_filter_dropout`）用のブロックIDを本関数の内側で計算する。
    Spatial CV用のブロック割り当ては `run_models` がサンプリング後の `sampled`
    （既定10万件）を対象に行う（ブロック割り当てを先にすると各ブロックの
    セル数が不均等に減り、fold のサイズ均衡が崩れるため。この呼び出し順は
    変更しない）のに対し、診断用は補完後フレーム `filled` の**全行**
    （既定30mで約373万件）を対象に行う必要がある。基準段階
    （target_available）の行だけをデコードする案は、その行を選び出すために
    呼び出し側がマスク条件を書き直すことになり不採用とした
    （フィルタ条件を二重定義しない設計判断。`resolve_filter_dropout_column_groups`
    参照）。1回の実行でブロック割り当てが2回走るが、対象母集団が別物であり
    統合しない。

    **意図的な挙動変更**: `block_size_m` が `scale` の倍数であることの検証
    （`compute_block_cells`）は、従来は `--diagnose-only` の早期returnより
    後（フル実行時のみ）に発火していたが、本関数がブロック割り当てを内包した
    ことで `--diagnose-only` でも発火するようになる。設定ミスをより早く検出
    する方向の変更であり、フィルタ結果の行集合自体は変えない。

    補完件数はデータセット全体・フィルタ後の母数（サンプリング前）・最終的な
    分析サンプル（フィルタ・サンプリング後）の3段階で別々に返す
    （`FilteredSampleResult` 参照）。フィルタ後の母数は `filtered`
    （サンプリングの直前に既に計算済みのデータフレーム）の件数を読むだけであり、
    RF学習等の重い処理を追加で行うわけではない。

    Args:
        dataframe: `load_analysis_dataset` の戻り値（未加工。補完前でよい）。
        filter_columns: 非NULLを要求する列名（`resolve_filter_columns` の戻り値）。
            **モデルへ投入する列とは別物**であり、変数セットに依らず同じ列を
            渡すことで構成間の母数を揃える（理由は `resolve_filter_columns`）。
            フィルタ脱落診断の `feature_columns`・`summary_columns` の両方に
            同じ列を渡す（マスク構築と内訳集計を同じ列基準で揃えるため）。
        lst_valid_ratio_threshold: `LST_VALID_RATIO` の下限。
        sample_size: 抽出するサンプル数（0で全件）。
        random_state: 乱数シード。
        required_mask_columns: `== 1` を要求する品質列名。既定は `IN_ANALYSIS_AREA`
            のみ（主結果）。`--require-valid-gis-mask` 指定時は呼び出し側が
            `VALID_GIS_MASK` を追加する（感度分析）。
        block_size_m: フィルタ脱落診断用ブロックの一辺の長さ（m）。既定は
            `DEFAULT_BLOCK_SIZE_M`。
        scale: 正準グリッドの解像度（m/セル）。既定は `DEFAULT_SCALE_M`。
        evaluation_cells: シナリオ間で共通の評価セル（`EvaluationSet.cells`）。
            渡した場合は `sample_dataset` で抽出せず、有効母集団から評価セルの
            cell_id を評価セルの行順で選ぶ（`select_evaluation_rows`。1件でも
            有効母集団に無ければ停止する）。`None`（既定）なら従来どおり抽出する。
    Returns:
        `FilteredSampleResult`。
    """
    valid_population = build_valid_population(
        dataframe,
        filter_columns=filter_columns,
        lst_valid_ratio_threshold=lst_valid_ratio_threshold,
        required_mask_columns=required_mask_columns,
    )
    filled = valid_population.filled
    filtered = valid_population.population
    dataset_filled_cell_count = valid_population.dataset_filled_cell_count

    # フィルタ脱落診断用のブロックID。filledの全行（品質列フィルタ適用前）を
    # 対象にデコードし、summarize_filter_dropoutへ位置対応の配列として渡す。
    dropout_block_ids, _ = assign_canonical_blocks(
        filled["cell_id"].to_numpy(), block_size_m, scale
    )

    population_size = len(filtered)
    population_filled_cell_count = int(filtered[BUILDING_HEIGHT_FILLED_COLUMN].sum())

    if evaluation_cells is None:
        sampled = sample_dataset(filtered, sample_size=sample_size, random_state=random_state)
    else:
        sampled = select_evaluation_rows(filtered, evaluation_cells)
    sample_filled_cell_count = int(sampled[BUILDING_HEIGHT_FILLED_COLUMN].sum())

    filter_dropout = summarize_filter_dropout(
        filled,
        feature_columns=list(filter_columns),
        target_column=TARGET_COLUMN,
        lst_valid_ratio_threshold=lst_valid_ratio_threshold,
        summary_columns=list(filter_columns),
        column_groups=resolve_filter_dropout_column_groups(filter_columns),
        block_id=dropout_block_ids,
        block_size_m=block_size_m,
        sampled_row_count=len(sampled),
        required_mask_columns=required_mask_columns,
    )

    sampled = sampled.drop(columns=[BUILDING_HEIGHT_FILLED_COLUMN])
    return FilteredSampleResult(
        sampled=sampled,
        dataset_filled_cell_count=dataset_filled_cell_count,
        population_size=population_size,
        population_filled_cell_count=population_filled_cell_count,
        sample_filled_cell_count=sample_filled_cell_count,
        filter_dropout=filter_dropout,
    )


def _sanitize_finite_value(value: float, non_finite_keys: list[str], key: str) -> float | None:
    """非有限値（Inf・NaN）を `None` へ置き換え、該当したキーを記録する。

    `src.common.summary.save_summary` は `allow_nan=False` でありInf・NaNを例外に
    するため、そのまま渡すとフル実行の**最終保存時**に落ちる（モデル学習・SHAPを
    すべて終えた後であり、どの値が原因かも分からない）。`sanitize_vif_for_json` と
    同じ方針で、値は `None` に落としつつ「非有限だった項目名」を別に残す。

    Args:
        value: 検査する値。
        non_finite_keys: 非有限だった場合にキー名を追記するリスト（副作用あり）。
        key: 記録するキー名。**診断辞書の中でのパス**（例: `standardization.means.BUILD_H_MEAN`）
            を渡す。値だけを見て該当箇所を辿れるようにするため、辞書の入れ子構造を
            省略しない。
    Returns:
        有限なら `float`、非有限なら `None`。
    """
    if math.isfinite(value):
        return float(value)
    non_finite_keys.append(key)
    return None


def add_standardized_pc1(
    dataframe: pd.DataFrame,
    source_columns: Sequence[str],
    output_column: str,
    sign_reference_column: str,
    label: str,
    note_subject: str,
) -> tuple[pd.DataFrame, dict[str, object]]:
    """強く相関する2列を標準化し、第1主成分に合成した列を追加する。

    標準化した2変数の相関行列は `[[1, r], [r, 1]]` であり、第1主成分の固有ベクトルは
    `r > 0` のとき `(1/√2, 1/√2)`、`r < 0` のとき `(1/√2, -1/√2)`、寄与率は
    `(1 + |r|) / 2` になる。つまり主成分化は、2列が共有する変動を1本に束ねる操作で
    あり、2列の共線性を残さずに情報を保持する構成になる。

    **fitは分析サンプル全体で1回だけ行い、Spatial CVのfold内では行わない。**
    平均・尺度に由来するリークは既存パイプラインが既に除いており
    （`src.common.regression_models.fit_linear_regression` は学習側だけで
    `StandardScaler` をfitする）、全体fitのPC1が持ち込むfold依存は「2列の
    標準偏差の比」だけに限られる。この差による決定係数の変化は実測でモデル自身の
    数値的なばらつきより小さく、共通モジュールへfold内変換の仕組みを持ち込む
    コストに見合わないと判断した（判断の根拠は
    `docs/03_results/limited_analysis/limited_analysis_multicollinearity.md` 6.4.4節を正本とする）。

    **主成分の符号は実装依存で不定なため、`sign_reference_column` に対する寄与が
    正になる向きへ揃える。** 揃えないと合成列の向きが偶発的に反転し、標準化係数・
    SHAP値の符号解釈が反転する。単一主成分では `cov(PC1, z_j) = λ * loadings[j]`
    （`λ > 0`）であり、相関の符号と loadings の符号は一致するため、loadings の
    符号で判定する。

    Args:
        dataframe: `source_columns` を非NULLで含むデータフレーム
            （`build_filtered_sample` の戻り値 `sampled` を想定）。
        source_columns: 合成する2列の列名。
        output_column: 追加する合成列の列名。
        sign_reference_column: 符号の基準列（`source_columns` のいずれか）。
        label: 例外メッセージに使う、2列を指す名称（例: 「建物高さ」）。
        note_subject: 診断情報の note で縮退を説明する際の主語
            （例: 「高さ2列」）。
    Returns:
        `output_column` を追加したデータフレーム（入力は変更しない）と、
        主成分の診断情報（loadings・寄与率・標準化統計・元2列の相関・符号反転の
        有無）の辞書のタプル。**診断情報の数値が非有限（2列が定数に近く主成分が
        縮退した場合）なら `None` へ置き換え、該当項目名を `non_finite_items` に
        残す**（`_sanitize_finite_value` 参照）。
    Raises:
        ValueError: `source_columns` が2列でない場合、`sign_reference_column` が
            `source_columns` に含まれない場合、列が存在しない場合、または
            欠測が残っている場合。
    """
    source_columns = list(source_columns)
    if len(source_columns) != 2:
        raise ValueError(f"{label}の主成分化は2列を対象とします: {source_columns}")
    if sign_reference_column not in source_columns:
        raise ValueError(
            f"符号の基準列 {sign_reference_column} が合成対象の列に含まれていません: "
            f"{source_columns}"
        )

    missing_columns = [column for column in source_columns if column not in dataframe.columns]
    if missing_columns:
        raise ValueError(
            f"{label}の主成分化に必要な列がありません: {missing_columns}"
            f"（必要: {source_columns}）。"
        )

    values = dataframe[source_columns]
    if bool(values.isna().to_numpy().any()):
        raise ValueError(
            f"{label}列に欠測が残っているため主成分化できません。"
            "補完（建物高さは fill_missing_building_heights）とフィルタ（filter_valid_rows）を"
            "通した後のデータフレームを渡してください。"
        )

    scaler = StandardScaler()
    standardized = scaler.fit_transform(values.to_numpy(dtype=float))
    pca = PCA(n_components=1)
    scores = pca.fit_transform(standardized)[:, 0]
    loadings = pca.components_[0]

    reference_index = source_columns.index(sign_reference_column)
    sign_flipped = bool(loadings[reference_index] < 0)
    if sign_flipped:
        loadings = -loadings
        scores = -scores

    with_pc1 = dataframe.copy()
    with_pc1[output_column] = scores

    # 2列がともに定数の場合、標準化後が全て0になりPCAの寄与率・元2列の相関が
    # NaNになる。そのまま残すと save_summary（allow_nan=False）がフル実行の最終保存
    # 時に落ちるため、VIFと同じ方針で None へ落として項目名を別に残す。
    non_finite_keys: list[str] = []
    diagnostics: dict[str, object] = {
        "column": output_column,
        "source_columns": source_columns,
        # fit対象は分析サンプル（既定10万件）であり、フィルタ前の母集団ではない。
        # 記録する寄与率・loadingsもこのサンプル上の値である。
        "fit_row_count": int(len(dataframe)),
        "loadings": {
            column: _sanitize_finite_value(value, non_finite_keys, f"loadings.{column}")
            for column, value in zip(source_columns, loadings, strict=True)
        },
        "explained_variance_ratio": _sanitize_finite_value(
            pca.explained_variance_ratio_[0], non_finite_keys, "explained_variance_ratio"
        ),
        "source_correlation_pearson": _sanitize_finite_value(
            values[source_columns[0]].corr(values[source_columns[1]]),
            non_finite_keys,
            "source_correlation_pearson",
        ),
        "standardization": {
            "means": {
                column: _sanitize_finite_value(
                    value, non_finite_keys, f"standardization.means.{column}"
                )
                for column, value in zip(source_columns, scaler.mean_, strict=True)
            },
            "scales": {
                column: _sanitize_finite_value(
                    value, non_finite_keys, f"standardization.scales.{column}"
                )
                for column, value in zip(source_columns, scaler.scale_, strict=True)
            },
        },
        "sign_flipped": sign_flipped,
        "non_finite_items": non_finite_keys,
        "note": (
            "主成分は分析サンプル全体で1回fitしており、Spatial CVのfold内では"
            "fitし直していない。標準化はfitと同じサンプル上の平均・標準偏差による。"
            f"符号は{sign_reference_column}への寄与が正になる向きへ揃えてある。"
            f"non_finite_items が空でない場合、{note_subject}が定数に近く主成分が縮退している"
            "（該当項目の値は null に置き換えてある）。"
        ),
    }
    return with_pc1, diagnostics


def add_building_height_pc1(dataframe: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, object]]:
    """建物高さ2列を標準化し、第1主成分に合成した列を追加する。

    `BUILD_H_MEAN` と `BUILD_H_MAX` は正に相関する（r > 0）ため、第1主成分の
    固有ベクトルは `(1/√2, 1/√2)`・寄与率は `(1 + r) / 2` になり、「2列の平均的な
    高さ水準」を1本に束ねる操作になる。**`r < 0` では第1主成分が
    `(1/√2, -1/√2)` へ入れ替わるため、この形は無条件の恒等式ではない。**
    符号は `BUILD_H_MEAN` への寄与が正になる向きへ揃える（「PC1が大きいほど建物が
    高い」）。計算・fitの方針・診断情報の内容は `add_standardized_pc1` を参照する。

    Args:
        dataframe: 建物高さ2列を非NULLで含むデータフレーム
            （`build_filtered_sample` の戻り値 `sampled` を想定）。
    Returns:
        `BUILDING_HEIGHT_PC1_COLUMN` を追加したデータフレームと、主成分の診断情報の
        辞書のタプル（`add_standardized_pc1` の戻り値）。
    Raises:
        ValueError: 建物高さ列が存在しない場合、または欠測が残っている場合。
    """
    return add_standardized_pc1(
        dataframe,
        source_columns=BUILDING_HEIGHT_COLUMNS,
        output_column=BUILDING_HEIGHT_PC1_COLUMN,
        sign_reference_column=BUILDING_HEIGHT_MEAN_COLUMN,
        label="建物高さ",
        note_subject="高さ2列",
    )


def add_vegetation_water_pc1(dataframe: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, object]]:
    """NDVI と NDWI を標準化し、第1主成分に合成した列を追加する。

    NDVI と NDWI はどちらも NIR を含み符号が逆であるため、**負に相関する**
    （r < 0）。このため第1主成分の固有ベクトルは `(1/√2, -1/√2)` 側になり、
    合成列は「植生が多く、水・湿潤の信号が弱い」向きの1軸になる。符号は NDVI への
    寄与が正になる向きへ揃える（「PC1が大きいほど植生が多い」）。計算・fitの方針
    （fold内でfitし直さない判断を含む）・診断情報の内容は `add_standardized_pc1` を
    参照する。

    Args:
        dataframe: NDVI・NDWI を非NULLで含むデータフレーム
            （`build_filtered_sample` の戻り値 `sampled` を想定）。
    Returns:
        `VEGETATION_WATER_PC1_COLUMN` を追加したデータフレームと、主成分の診断情報の
        辞書のタプル（`add_standardized_pc1` の戻り値）。
    Raises:
        ValueError: NDVI・NDWI 列が存在しない場合、または欠測が残っている場合。
    """
    return add_standardized_pc1(
        dataframe,
        source_columns=[VEGETATION_INDEX_COLUMN, NDWI_COLUMN],
        output_column=VEGETATION_WATER_PC1_COLUMN,
        sign_reference_column=VEGETATION_INDEX_COLUMN,
        label="NDVI・NDWI",
        note_subject="NDVI・NDWI の2列",
    )


def build_candidate_correlation_frame(
    dataframe: pd.DataFrame,
) -> tuple[pd.DataFrame, list[str]]:
    """相関行列の対象となる全候補列を抜き出し、欠測を含む行を落とす。

    **相関行列はモデルへ投入した特徴量ではなく `ALL_CANDIDATE_FEATURE_COLUMNS`
    を対象とする。** 人口3版どうし・参照クラスを含む土地被覆7クラス全部のように、
    特定の変数セットには同時に入らない組み合わせも診断したいためである。

    欠測行を落とすのは、`compute_correlation_matrix` の欠測処理がペアワイズ削除
    であり、放置すると**セルごとに母数の異なる相関行列**になって係数どうしを
    比べられなくなるためである。落とした結果の行数は呼び出し側が記録する。

    Args:
        dataframe: フィルタ・サンプリング後のデータフレーム。
    Returns:
        （候補列のみを持つ欠測なしのデータフレーム, データセットに存在しなかった
        候補列名のリスト）のタプル。
    """
    available = [column for column in ALL_CANDIDATE_FEATURE_COLUMNS if column in dataframe.columns]
    missing = [
        column for column in ALL_CANDIDATE_FEATURE_COLUMNS if column not in dataframe.columns
    ]
    return dataframe[available].dropna(), missing


def save_correlation_outputs(
    candidate_frame: pd.DataFrame,
    output_dir: Path,
    output_stem: str,
    observation_label: str,
) -> dict[str, str]:
    """相関行列をCSVとヒートマップで保存する。

    Pearson を主とするが、被覆率型の変数は細かいスケールで0へ偏りやすく線形相関
    だけでは関係を取りこぼしうるため、Spearman も併せて出力する。方法ごとに図を
    分けるのは、1枚にまとめるとどちらの係数を描いた図か判別できなくなるためである。

    Args:
        candidate_frame: `build_candidate_correlation_frame` の戻り値の1つ目。
        output_dir: 出力先ディレクトリ。
        output_stem: 出力ファイル名の接頭辞。
        observation_label: 図タイトルに使うラベル（`build_plot_label` の戻り値）。
    Returns:
        出力パス（`PROJECT_ROOT` からの相対文字列）を方法ごとに格納した辞書。
    """
    outputs: dict[str, str] = {}
    for method in CORRELATION_METHODS:
        matrix = compute_correlation_matrix(candidate_frame, method=method)
        csv_path = output_dir / f"{output_stem}_correlation_{method}.csv"
        matrix.to_csv(csv_path)
        png_path = output_dir / f"{output_stem}_correlation_{method}.png"
        save_correlation_heatmap(png_path, matrix, method.capitalize(), observation_label)
        outputs[f"correlation_{method}_csv"] = to_project_relative_string(csv_path)
        outputs[f"correlation_{method}_png"] = to_project_relative_string(png_path)
    return outputs


def build_dataset_provenance(
    dataset_path: Path, extra_input_paths: Sequence[Path] = ()
) -> dict[str, object]:
    """データセットGeoPackageを入力とする来歴メタデータを組み立てる。

    results.json と `--diagnose-only` の診断JSONの両方へ、同じ内容の来歴を付与する
    ために使う。入力はデータセットGeoPackageと、評価セルを使う場合はその CSV・
    メタデータ JSON とする（本スクリプトが読むファイルはこれだけである。評価セルを
    作り直したときに陳腐化として検出されるようにする）。大容量のGeoPackageでは
    ハッシュ計算に数秒かかるため、進捗をログに残す。

    Args:
        dataset_path: 分析用データセットGeoPackageのパス。
        extra_input_paths: データセット以外の入力ファイル（`evaluation_input_paths`
            の戻り値）。既定は空。
    Returns:
        `src.common.summary.build_provenance` が返す来歴の辞書。
    Raises:
        FileNotFoundError: データセットが存在しない場合。
    """
    print("来歴メタデータ（入力ファイルのハッシュ等）を記録します。")
    return build_provenance(
        "src.analysis.analysis_rq3_limited",
        input_paths=[dataset_path, *extra_input_paths],
        packages=(*DEFAULT_PROVENANCE_PACKAGES, *MODEL_METRICS_EXTRA_PROVENANCE_PACKAGES),
    )


@dataclass(frozen=True)
class RunSetup:
    """prepare_run の戻り値（データを読む前に決まる、実行ごとの設定）。

    Attributes:
        feature_columns: 指定から組み立てた説明変数の列（分散0の列を除く前）。
        filter_columns: 非NULLを要求する列（`resolve_filter_columns` の戻り値）。
        required_mask_columns: `== 1` を要求する品質列（`resolve_required_mask_columns`
            の戻り値）。
        output_stem: 出力ファイル名の共通部分（評価セルを使う場合はその印を含む）。
        plot_label: 図に添えるラベル（`build_plot_label` の戻り値）。
        evaluation_set: 評価セル（使わない場合は None）。
    """

    feature_columns: list[str]
    filter_columns: list[str]
    required_mask_columns: tuple[str, ...]
    output_stem: str
    plot_label: str
    evaluation_set: EvaluationSet | None


def prepare_run(args: argparse.Namespace) -> RunSetup:
    """出力先を用意し、データを読む前に決まる列・出力名・評価セルを組み立てる。

    `args.dataset_path`・`args.output_dir` を絶対パスに置き換え、出力先を作る
    （`args` を書き換える副作用がある）。重いデータの読込より前に、スケールと
    データセットの一致・評価セルと引数の一致を確かめ、不一致なら早く失敗させる。

    Args:
        args: `parse_arguments` の戻り値。
    Returns:
        `RunSetup`。
    """
    args.dataset_path = args.dataset_path.resolve()
    args.output_dir = args.output_dir.resolve()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    validate_scale_matches_dataset(args.dataset_path, args.scale)
    feature_columns = resolve_feature_columns(
        args.variable_set, args.population_source, args.building_height, args.water_index
    )
    # フィルタ列は変数セット・建物高さ構成・水指数構成に依らず一定にして、構成間の
    # 母数を揃える（`resolve_filter_columns` の docstring に理由を記す）。
    filter_columns = resolve_filter_columns()
    output_stem = resolve_output_stem(
        args.dataset_path,
        args.variable_set,
        args.population_source,
        args.require_valid_gis_mask,
        args.building_height,
        args.water_index,
        args.analysis_area,
    )
    plot_label = build_plot_label(output_stem, args.analysis_area)
    # 評価セルを使う場合は、重い読込より前に引数とメタデータの一致を確かめる。
    evaluation_set = load_evaluation_set_for_run(args)
    if evaluation_set is not None:
        output_stem = resolve_evaluation_output_stem(output_stem, evaluation_set.cells_path)

    required_mask_columns = resolve_required_mask_columns(
        args.population_source, args.analysis_area, args.require_valid_gis_mask
    )
    return RunSetup(
        feature_columns=feature_columns,
        filter_columns=filter_columns,
        required_mask_columns=required_mask_columns,
        output_stem=output_stem,
        plot_label=plot_label,
        evaluation_set=evaluation_set,
    )


@dataclass(frozen=True)
class AnalysisSample:
    """build_analysis_sample の戻り値（学習・診断に使う分析サンプルと、その作り方の記録）。

    Attributes:
        filtered: `build_filtered_sample` の戻り値（母数・補完件数・フィルタ脱落）。
            `filtered.sampled` は主成分列を足す前のサンプルであり、学習・診断には
            `sampled` を使う。
        sampled: 分析サンプル（主成分列を足した後）。
        model_feature_columns: モデルへ投入する列（分散0の列を除いた後）。
        dropped_constant_features: 分散0のため除いた列。
        building_height_pc1: 建物高さの主成分の記録（主成分化しない場合は None）。
        vegetation_water_pc1: 植生・水指数の主成分の記録（主成分化しない場合は None）。
    """

    filtered: FilteredSampleResult
    sampled: pd.DataFrame
    model_feature_columns: list[str]
    dropped_constant_features: list[str]
    building_height_pc1: dict[str, object] | None
    vegetation_water_pc1: dict[str, object] | None


def build_analysis_sample(args: argparse.Namespace, setup: RunSetup) -> AnalysisSample:
    """データセットを読み、フィルタ・サンプリング・主成分列の追加・定数列の除外を行う。

    Args:
        args: `prepare_run` を通した後の CLI 引数。
        setup: `prepare_run` の戻り値。
    Returns:
        `AnalysisSample`。
    Raises:
        ValueError: フィルタ後の有効な行が無い場合、または分散0の列を除いた結果、
            説明変数が2列未満になった場合。
    """
    dataframe = load_scenario_dataset(args.dataset_path, args.population_source, args.analysis_area)

    filtered_sample_result = build_filtered_sample(
        dataframe,
        filter_columns=setup.filter_columns,
        lst_valid_ratio_threshold=args.lst_valid_ratio_threshold,
        sample_size=args.sample_size,
        random_state=args.random_state,
        required_mask_columns=setup.required_mask_columns,
        block_size_m=args.block_size_m,
        scale=args.scale,
        evaluation_cells=None if setup.evaluation_set is None else setup.evaluation_set.cells,
    )
    sampled = filtered_sample_result.sampled
    if sampled.empty:
        raise ValueError(
            f"フィルタ後の有効な行がありません: {args.dataset_path}"
            "（--lst-valid-ratio-thresholdの設定や対象日のデータ範囲を確認してください）。"
        )

    # 主成分列は分析サンプル（フィルタ・サンプリング後）を対象にfitするため、
    # VIF算出・モデル学習の前かつ標本が確定した後のここで追加する。定数列の除外
    # （drop_constant_features）より前に置き、合成後の列も同じ検査を通す。
    building_height_pc1 = None
    if args.building_height == BUILDING_HEIGHT_MODE_PC1:
        sampled, building_height_pc1 = add_building_height_pc1(sampled)
    vegetation_water_pc1 = None
    if args.water_index == WATER_INDEX_MODE_PC1:
        sampled, vegetation_water_pc1 = add_vegetation_water_pc1(sampled)

    # 分散0の列を残すと compute_vif が inf を返し、実体のある共線性と区別できなく
    # なるため、VIF算出・モデル学習の前に外す（drop_constant_features 参照）。
    model_feature_columns, dropped_constant_features = drop_constant_features(
        sampled, setup.feature_columns
    )
    if len(model_feature_columns) < 2:
        raise ValueError(
            "分散0の列を除外した結果、説明変数が2列未満になりました: "
            f"{model_feature_columns}（除外: {dropped_constant_features}）。"
        )
    return AnalysisSample(
        filtered=filtered_sample_result,
        sampled=sampled,
        model_feature_columns=model_feature_columns,
        dropped_constant_features=dropped_constant_features,
        building_height_pc1=building_height_pc1,
        vegetation_water_pc1=vegetation_water_pc1,
    )


def build_diagnostics_scope(
    sample: AnalysisSample, candidate_frame: pd.DataFrame, missing_candidate_columns: list[str]
) -> dict[str, object]:
    """VIF と相関行列が、それぞれどの列・何行を対象にしたかの記録を組み立てる。

    VIFと相関行列は対象範囲が異なる。後から結果を読む人が取り違えないよう、
    それぞれの対象列を明示的に記録する。

    Args:
        sample: `build_analysis_sample` の戻り値。
        candidate_frame: `build_candidate_correlation_frame` が返す相関行列の対象。
        missing_candidate_columns: 同じく、データセットに無かった候補列。
    Returns:
        結果JSON・診断JSONの `diagnostics_scope` に入れる辞書。
    """
    return {
        "vif_columns": sample.model_feature_columns,
        "correlation_columns": list(candidate_frame.columns),
        "correlation_row_count": int(len(candidate_frame)),
        "correlation_missing_columns": missing_candidate_columns,
        "sample_row_count": int(len(sample.sampled)),
        "note": (
            "VIFはモデルへ投入した特徴量列、相関行列は拡張後の全候補列を対象とする。"
            "相関行列は候補列に欠測を含む行を落として算出しているため、"
            "correlation_row_count は sample_row_count 以下になりうる。"
        ),
    }


def build_run_conditions(
    args: argparse.Namespace, setup: RunSetup, sample: AnalysisSample
) -> dict[str, object]:
    """結果JSONと診断JSONの両方へ展開する実行条件を組み立てる。

    Args:
        args: `prepare_run` を通した後の CLI 引数。
        setup: `prepare_run` の戻り値。
        sample: `build_analysis_sample` の戻り値。
    Returns:
        実行条件の辞書（キーの並びは結果JSONの並びになる）。
    """
    run_conditions: dict[str, object] = {
        "variable_set": args.variable_set,
        "building_height_mode": args.building_height,
        # 分光指数を投入しない coverage では None（水指数の構成を持たない）。
        "water_index_mode": args.water_index,
        "population_sources": list(args.population_source),
        "features": sample.model_feature_columns,
        "requested_features": setup.feature_columns,
        # フィルタ列は投入列と別で、変数セットに依らず一定にしている。構成間で
        # 母数が揃っていることを結果から検証できるよう、列そのものを記録する。
        "filter_columns": setup.filter_columns,
        "filter_columns_note": (
            "非NULLを要求する列は変数セットに依らず一定にし、spectral / coverage / both の"
            "母数を揃えている。投入列でフィルタすると coverage のときだけ衛星有効性の条件"
            "（分光指数の非NULL要求が VALID_SATELLITE_MASK を包含する前提）が外れる。"
        ),
        "dropped_constant_features": sample.dropped_constant_features,
        "lst_valid_ratio_threshold": args.lst_valid_ratio_threshold,
        "require_valid_gis_mask": args.require_valid_gis_mask,
        # 分析対象範囲。有効カバレッジ（測量GIS範囲等）をROI全体と同一視しないよう、
        # 結果JSONと診断JSONの両方に残す（run_conditions は両方へ展開される）。
        "analysis_area": args.analysis_area,
        "required_mask_columns": list(setup.required_mask_columns),
        # 評価セルを使ったランかどうかと、その評価セル・母数（使わない場合は null）。
        # 標本の出所に関わるため、診断JSONにも残す。
        "evaluation_cells": (
            None
            if setup.evaluation_set is None
            else build_evaluation_record(setup.evaluation_set, sample.filtered.population_size)
        ),
    }
    if sample.building_height_pc1 is not None:
        # 主成分の向き・寄与率は結果の解釈に直結するため、診断のみの実行でも
        # フル実行でも同じ内容を残す。
        run_conditions["building_height_pc1"] = sample.building_height_pc1
    if sample.vegetation_water_pc1 is not None:
        # 建物高さの主成分と同じ理由で、診断のみの実行でもフル実行でも残す。
        run_conditions["vegetation_water_pc1"] = sample.vegetation_water_pc1
    return run_conditions


def save_diagnose_only_result(
    args: argparse.Namespace,
    setup: RunSetup,
    sample: AnalysisSample,
    run_conditions: dict[str, object],
    diagnostics_scope: dict[str, object],
    vif: dict[str, float],
    correlation_outputs: dict[str, str],
) -> None:
    """`--diagnose-only` の診断結果（相関行列・VIF・フィルタ脱落）をJSONに保存する。

    Args:
        args: `prepare_run` を通した後の CLI 引数。
        setup: `prepare_run` の戻り値。
        sample: `build_analysis_sample` の戻り値。
        run_conditions: `build_run_conditions` の戻り値。
        diagnostics_scope: `build_diagnostics_scope` の戻り値。
        vif: `compute_vif` の戻り値。
        correlation_outputs: `save_correlation_outputs` の戻り値。
    """
    diagnostics = {
        "scenario": "Limited",
        "mode": "diagnose_only",
        "dataset_path": to_project_relative_string(args.dataset_path),
        **run_conditions,
        "population_size": sample.filtered.population_size,
        "sample_size": int(len(sample.sampled)),
        "diagnostics_scope": diagnostics_scope,
        "filter_dropout": sample.filtered.filter_dropout,
        **sanitize_vif_for_json(vif),
        "outputs": correlation_outputs,
    }
    # 診断JSONも相関行列・VIF・フィルタ脱落の数値の出典になるため、来歴を付与する
    # （実行パラメータの run_parameters はモデル学習の条件のため付与しない）。
    diagnostics["provenance"] = build_dataset_provenance(
        args.dataset_path, evaluation_input_paths(setup.evaluation_set)
    )
    diagnostics_path = args.output_dir / f"{setup.output_stem}_diagnostics.json"
    save_summary(diagnostics, diagnostics_path)
    print(json.dumps(diagnostics, ensure_ascii=False, indent=2))
    print(f"診断結果を保存しました: {diagnostics_path}")


@dataclass(frozen=True)
class ModelRunResult:
    """run_models の戻り値。

    Attributes:
        random_split: ランダム分割の学習・評価結果。
        spatial_cv_summary: Spatial CV の要約（`block_definition` を含む）。
        spatial_cv_folds: Spatial CV の fold ごとの評価指標。
    """

    random_split: RandomSplitResult
    spatial_cv_summary: dict[str, object]
    spatial_cv_folds: pd.DataFrame


def run_models(
    args: argparse.Namespace, sample: AnalysisSample, evaluation_set: EvaluationSet | None
) -> ModelRunResult:
    """空間ブロックを割り当て、ランダム分割と Spatial CV で線形回帰・RFを学習・評価する。

    Args:
        args: `prepare_run` を通した後の CLI 引数。
        sample: `build_analysis_sample` の戻り値。
        evaluation_set: 評価セル（使わない場合は None）。
    Returns:
        `ModelRunResult`。
    """
    sampled = sample.sampled
    model_feature_columns = sample.model_feature_columns
    # block_size_m/cv_splitsの設定検証を、高コストなモデル学習（run_random_split_models
    # 等）より前に行う。split_by_spatial_blocksの戻り値は後段のrun_spatial_cv_modelsで
    # 再計算するが、fold分割自体はインデックス操作のみで軽量なため、ここでの重複呼び出し
    # コストは無視できる。評価セルを使う場合は GroupKFold を行わず、評価セルの fold 列
    # から分割を作って同じ検証（fold数・テスト行数）を行う。
    block_ids, block_info = assign_canonical_blocks(
        sampled["cell_id"].to_numpy(), args.block_size_m, args.scale
    )
    if evaluation_set is None:
        fixed_folds = None
        split_by_spatial_blocks(block_ids, n_splits=args.cv_splits)
    else:
        fixed_folds = resolve_evaluation_folds(evaluation_set.cells, block_ids, args.cv_splits)

    random_split = run_random_split_models(
        sampled, model_feature_columns, TARGET_COLUMN, args.random_state, args.rf_trees
    )

    spatial_cv_summary, spatial_cv_folds = run_spatial_cv_models(
        sampled,
        model_feature_columns,
        TARGET_COLUMN,
        block_ids,
        args.cv_splits,
        args.random_state,
        args.rf_trees,
        folds=fixed_folds,
    )
    spatial_cv_summary["block_definition"] = {
        "block_size_m": args.block_size_m,
        "n_blocks": block_info["n_blocks"],
    }
    return ModelRunResult(
        random_split=random_split,
        spatial_cv_summary=spatial_cv_summary,
        spatial_cv_folds=spatial_cv_folds,
    )


@dataclass(frozen=True)
class ModelOutputPaths:
    """save_model_outputs が保存したファイルのパス。

    Attributes:
        feature_importance_csv: 特徴量重要度のCSV。
        spatial_cv_folds_csv: Spatial CV の fold ごとの評価指標のCSV。
        model_comparison_png: モデル比較の図。
        feature_importance_png: 特徴量重要度の図。
        spatial_cv_png: Spatial CV の図。
    """

    feature_importance_csv: Path
    spatial_cv_folds_csv: Path
    model_comparison_png: Path
    feature_importance_png: Path
    spatial_cv_png: Path


def save_model_outputs(
    args: argparse.Namespace,
    setup: RunSetup,
    model_feature_columns: list[str],
    model_run: ModelRunResult,
    vif: dict[str, float],
) -> ModelOutputPaths:
    """特徴量重要度・Spatial CV の fold 別指標をCSVに、モデル比較等を図に保存する。

    Args:
        args: `prepare_run` を通した後の CLI 引数。
        setup: `prepare_run` の戻り値。
        model_feature_columns: モデルへ投入した列。
        model_run: `run_models` の戻り値。
        vif: `compute_vif` の戻り値。
    Returns:
        `ModelOutputPaths`。
    """
    output_dir = args.output_dir
    output_stem = setup.output_stem
    random_split = model_run.random_split
    standardized_coefficients = random_split.linear_result["standardized_coefficients"]
    rf_importance = random_split.rf_result["feature_importance"]
    permutation_scores = random_split.rf_result["permutation_importance"]
    feature_importance_df = pd.DataFrame(
        {
            "feature": model_feature_columns,
            "linear_abs_standardized_coefficient": [
                abs(standardized_coefficients[feature]) for feature in model_feature_columns
            ],
            "random_forest_importance": [
                rf_importance[feature] for feature in model_feature_columns
            ],
            "permutation_importance": [
                permutation_scores[feature] for feature in model_feature_columns
            ],
            "vif": [vif[feature] for feature in model_feature_columns],
        }
    )
    feature_importance_path = output_dir / f"{output_stem}_feature_importance.csv"
    feature_importance_df.to_csv(feature_importance_path, index=False)

    spatial_cv_folds_path = output_dir / f"{output_stem}_spatial_cv_folds.csv"
    model_run.spatial_cv_folds.to_csv(spatial_cv_folds_path, index=False)

    comparison_plot_path = output_dir / f"{output_stem}_model_comparison.png"
    importance_plot_path = output_dir / f"{output_stem}_feature_importance.png"
    spatial_cv_plot_path = output_dir / f"{output_stem}_spatial_cv.png"
    save_model_comparison_plot(
        comparison_plot_path,
        random_split.linear_result["metrics"],
        random_split.rf_result["metrics"],
        model_run.spatial_cv_summary["linear_regression"],
        model_run.spatial_cv_summary["random_forest"],
        setup.plot_label,
    )
    save_feature_importance_plot(
        importance_plot_path,
        standardized_coefficients,
        rf_importance,
        setup.plot_label,
    )
    save_spatial_cv_plot(
        spatial_cv_plot_path,
        model_run.spatial_cv_folds,
        title_suffix=analysis_area_title_part(args.analysis_area),
    )
    return ModelOutputPaths(
        feature_importance_csv=feature_importance_path,
        spatial_cv_folds_csv=spatial_cv_folds_path,
        model_comparison_png=comparison_plot_path,
        feature_importance_png=importance_plot_path,
        spatial_cv_png=spatial_cv_plot_path,
    )


def run_shap_analysis(
    args: argparse.Namespace,
    setup: RunSetup,
    random_split: RandomSplitResult,
    model_feature_columns: list[str],
) -> dict[str, object]:
    """ランダム分割で学習したRFのSHAPを計算し、図・CSVを保存して要約を返す。

    Args:
        args: `prepare_run` を通した後の CLI 引数。
        setup: `prepare_run` の戻り値。
        random_split: ランダム分割の学習・評価結果。
        model_feature_columns: モデルへ投入した列。
    Returns:
        結果JSONの `shap` に入れる辞書（植生被覆の集計を持つ場合はそれを含む）。
    """
    shap_source = random_split.x_test.reset_index(drop=True)
    shap_sample_size = min(args.shap_sample_size, len(shap_source))
    background_size = min(args.shap_background_size, len(random_split.x_train))
    shap_features = shap_source.sample(n=shap_sample_size, random_state=args.random_state)
    background_features = random_split.x_train.sample(
        n=background_size, random_state=args.random_state
    )
    shap_result, _ = compute_shap_outputs(
        model=random_split.rf_model,
        shap_features=shap_features,
        background_features=background_features,
        output_dir=args.output_dir,
        output_stem=setup.output_stem,
        observation_label=setup.plot_label,
        random_state=args.random_state,
    )
    vegetation_shap = summarize_vegetation_shap(shap_result["mean_abs_shap"], model_feature_columns)
    if vegetation_shap is not None:
        shap_result["vegetation_coverage"] = vegetation_shap
    return shap_result


def build_limited_filter_dropout(filter_dropout: dict[str, object]) -> dict[str, object]:
    """フィルタ脱落診断に、Limited の結果JSONでのみ成り立つ対応関係の注記を足す。

    summarize_filter_dropout（src.common.analysis_dataset）はシナリオ非依存の
    共通関数のため、Limited固有のキー名（building_height_fill.population_size）
    への言及をnoteへ持たせない。この対応関係はLimitedの結果JSONでのみ成立する
    事実であるため、ここで追記する（diagnose_onlyのJSONはbuilding_height_fill
    を持たないため追記しない）。
    summarize_filter_dropoutが返すnoteは句点で終わる前提で、区切りを挟まず
    そのまま連結している（`src.common.analysis_dataset.summarize_filter_dropout`
    の実装を参照）。共通側のnoteが句点で終わらない形へ変わると、ここで文が
    途中結合されて読みにくくなる点に注意する。

    Args:
        filter_dropout: `FilteredSampleResult.filter_dropout`。
    Returns:
        `note` に注記を足した新しい辞書（引数は書き換えない）。
    """
    return {
        **filter_dropout,
        "note": (
            filter_dropout["note"]
            + "stages.feature_completeは、building_height_fill.population_sizeと"
            "同値になる（本キー: filter_dropoutは診断のみ・building_height_fillは"
            "既存の互換キーであり、両方に同じ値が残る）。"
        ),
    }


def build_result(
    args: argparse.Namespace,
    sample: AnalysisSample,
    sampled_path: Path,
    run_conditions: dict[str, object],
    diagnostics_scope: dict[str, object],
    model_run: ModelRunResult,
    model_outputs: ModelOutputPaths,
    vif: dict[str, float],
    shap_result: dict[str, object],
    correlation_outputs: dict[str, str],
) -> dict[str, object]:
    """フル実行の結果JSONの中身（来歴を除く）を組み立てる。

    Args:
        args: `prepare_run` を通した後の CLI 引数。
        sample: `build_analysis_sample` の戻り値。
        sampled_path: 分析サンプルを保存したCSVのパス。
        run_conditions: `build_run_conditions` の戻り値。
        diagnostics_scope: `build_diagnostics_scope` の戻り値。
        model_run: `run_models` の戻り値。
        model_outputs: `save_model_outputs` の戻り値。
        vif: `compute_vif` の戻り値。
        shap_result: `run_shap_analysis` の戻り値。
        correlation_outputs: `save_correlation_outputs` の戻り値。
    Returns:
        結果JSONの辞書（キーの並びは保存される並びになる）。
    """
    filtered = sample.filtered
    random_split = model_run.random_split
    return {
        "scenario": "Limited",
        "dataset_path": to_project_relative_string(args.dataset_path),
        "sample_path": to_project_relative_string(sampled_path),
        "sample_size": int(len(sample.sampled)),
        "train_size": int(len(random_split.x_train)),
        "test_size": int(len(random_split.x_test)),
        **run_conditions,
        # 結果ファイルの他のキーから読めない実行条件（乱数シード・RF本数・固定値等）。
        # 記録範囲の判断は `src.common.run_parameters` のmodule docstringを参照する。
        "run_parameters": build_run_parameters_from_args(args),
        "diagnostics_scope": diagnostics_scope,
        "building_height_fill": {
            "columns": BUILDING_HEIGHT_COLUMNS,
            # dataset_filled_cell_count: フィルタ・サンプリング前のデータセット全体
            # （ROI全体で数百万セル規模）での補完件数。
            # population_size / population_filled_cell_count: 品質列フィルタ後・
            # サンプリング前の母数（有効域のセル数）と、そのうちの補完件数。
            # sample_filled_cell_count: 実際に学習・評価に使った sample_size 件の
            # 分析サンプルに残った補完件数（sample_size/train_size/test_sizeと同じ
            # 母集団）。3者は一致しない（フィルタ・サンプリングで補完セルの一部が
            # 脱落するため）。
            "dataset_filled_cell_count": filtered.dataset_filled_cell_count,
            "population_size": filtered.population_size,
            "population_filled_cell_count": filtered.population_filled_cell_count,
            "sample_filled_cell_count": filtered.sample_filled_cell_count,
        },
        "filter_dropout": build_limited_filter_dropout(filtered.filter_dropout),
        "random_split": {
            "linear_regression": random_split.linear_result,
            "random_forest": random_split.rf_result,
        },
        "spatial_cv": {
            **model_run.spatial_cv_summary,
            "outputs": {
                "fold_metrics_csv": to_project_relative_string(model_outputs.spatial_cv_folds_csv),
                "spatial_cv_png": to_project_relative_string(model_outputs.spatial_cv_png),
            },
        },
        **sanitize_vif_for_json(vif),
        "shap": shap_result,
        "outputs": {
            "feature_importance_csv": to_project_relative_string(
                model_outputs.feature_importance_csv
            ),
            "model_comparison_png": to_project_relative_string(model_outputs.model_comparison_png),
            "feature_importance_png": to_project_relative_string(
                model_outputs.feature_importance_png
            ),
            **correlation_outputs,
        },
    }


def main() -> None:
    """Limitedシナリオの分析（cell_id結合の新経路）を実行して結果を保存する。

    Returns:
        None
    """
    # 画面の無い環境でも図を保存できるよう、描画のバックエンドを Agg にする
    matplotlib.use("Agg")
    args = parse_arguments()
    setup = prepare_run(args)
    sample = build_analysis_sample(args, setup)

    candidate_frame, missing_candidate_columns = build_candidate_correlation_frame(sample.sampled)
    correlation_outputs = save_correlation_outputs(
        candidate_frame, args.output_dir, setup.output_stem, setup.plot_label
    )
    vif = compute_vif(sample.sampled[sample.model_feature_columns])
    diagnostics_scope = build_diagnostics_scope(sample, candidate_frame, missing_candidate_columns)
    run_conditions = build_run_conditions(args, setup, sample)

    if args.diagnose_only:
        save_diagnose_only_result(
            args, setup, sample, run_conditions, diagnostics_scope, vif, correlation_outputs
        )
        return

    sampled_path = args.output_dir / f"{setup.output_stem}_sample_{args.sample_size}.csv"
    sample.sampled.to_csv(sampled_path, index=False)

    model_run = run_models(args, sample, setup.evaluation_set)
    model_outputs = save_model_outputs(args, setup, sample.model_feature_columns, model_run, vif)
    shap_result = run_shap_analysis(
        args, setup, model_run.random_split, sample.model_feature_columns
    )
    result = build_result(
        args,
        sample,
        sampled_path,
        run_conditions,
        diagnostics_scope,
        model_run,
        model_outputs,
        vif,
        shap_result,
        correlation_outputs,
    )

    # どのコード・環境・入力から生成したかを追跡できるよう、保存直前に来歴を付与する。
    result["provenance"] = build_dataset_provenance(
        args.dataset_path, evaluation_input_paths(setup.evaluation_set)
    )

    result_path = args.output_dir / f"{setup.output_stem}_results.json"
    save_summary(result, result_path)
    # 長時間処理の事後診断ができるよう、保存内容をそのままログにも残す。
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print(f"結果を保存しました: {result_path}")


if __name__ == "__main__":
    main()
