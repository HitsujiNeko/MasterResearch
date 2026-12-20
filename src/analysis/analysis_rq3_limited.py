"""RQ3のLimitedシナリオ（衛星データ + オープンGIS）を、cell_id結合の新経路で評価するスクリプト。

`analysis_rq3_satellite_only.py` と同じ「薄いエントリ」構成であり、実際の処理
（フィルタ・サンプリング・モデル学習・Spatial CV・SHAP・プロット）はすべて
`src.common` 配下の共通モジュールに委譲する。Limited固有の前処理（建物高さの
0補完）や列の構成は `src.common.rq3_limited` に置く（詳細は
`fill_missing_building_heights` を参照）。

説明変数はブロック単位で保持し、`--variable-set` で分光指数（NDVI/NDBI/NDWI）と
土地被覆クラス別面積率のどちらを投入するかを切り替える。建物高さブロック
（`BUILD_H_MEAN`/`BUILD_H_MAX`）は強い相関を持つため、既定では平均高さの1列のみを
投入し、`--building-height` で2列とも投入する構成・最大高さのみの構成・主成分へ
合成する構成へ切り替えられる。分光指数の水指数ブロック（NDVI と強く負相関する
`NDWI`）も同様に、`--water-index` で除外・主成分化・MNDWI への差し替えを選べる。
0補完した建物高さの寄与を「建物の有無」と「高さ」に分けて読むため、`--building-existence`
で建物の有無の2値列を説明変数に加える構成（flag）と、建物があるセルだけで学習・
評価する構成（stratify）を選べる。列を個別に除く感度分析には `--exclude-features` を
使う（非NULLを要求するフィルタ列は変えないため、除いても母数は変わらない）。
多重共線性の診断のみを行いたい場合は `--diagnose-only` を指定すると、モデル学習・
SHAPを実行せずに相関行列・VIF・フィルタ後母数だけを出力して終了する。
"""

from __future__ import annotations

import argparse
import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import matplotlib
import pandas as pd

from src.analysis.urban_params.canonical_grid import assign_canonical_blocks
from src.common.analysis_dataset import (
    ANALYSIS_AREA_ROI,
    ANALYSIS_AREAS,
    DEFAULT_REQUIRED_MASK_COLUMNS,
    analysis_area_title_part,
    sample_dataset,
    summarize_filter_dropout,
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
from src.common.log_setup import configure_logging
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
from src.common.rq3_defaults import (
    DEFAULT_BLOCK_SIZE_M,
    DEFAULT_CV_SPLITS,
    DEFAULT_LST_VALID_RATIO_THRESHOLD,
    DEFAULT_RANDOM_STATE,
    DEFAULT_RF_TREES,
    DEFAULT_SAMPLE_SIZE,
    DEFAULT_SCALE_M,
    DEFAULT_SHAP_BACKGROUND_SIZE,
    DEFAULT_SHAP_SAMPLE_SIZE,
)
from src.common.rq3_limited import (
    ALL_CANDIDATE_FEATURE_COLUMNS,
    BUILD_EXISTS_COLUMN,
    BUILDING_EXISTENCE_MODE_FLAG,
    BUILDING_EXISTENCE_MODE_STRATIFY,
    BUILDING_EXISTENCE_MODES,
    BUILDING_HEIGHT_COLUMNS,
    BUILDING_HEIGHT_FILLED_COLUMN,
    BUILDING_HEIGHT_MODE_PC1,
    BUILDING_HEIGHT_MODES,
    DEFAULT_BUILDING_EXISTENCE_MODE,
    DEFAULT_BUILDING_HEIGHT_MODE,
    DEFAULT_DATASET_PATH,
    DEFAULT_OUTPUT_DIR,
    DEFAULT_POPULATION_SOURCES,
    DEFAULT_REQUIRE_VALID_GIS_MASK,
    DEFAULT_VARIABLE_SET,
    DEFAULT_WATER_INDEX_MODE,
    NIGHTLIGHT_FEATURE_COLUMNS,
    POPULATION_SOURCE_COLUMNS,
    POPULATION_SOURCE_NONE,
    TARGET_COLUMN,
    VARIABLE_SET_COVERAGE,
    VARIABLE_SETS,
    WATER_INDEX_MODE_PC1,
    WATER_INDEX_MODES,
    add_building_height_pc1,
    add_vegetation_water_pc1,
    build_valid_population,
    drop_constant_features,
    load_scenario_dataset,
    resolve_feature_columns,
    resolve_filter_columns,
    resolve_output_stem,
    resolve_required_mask_columns,
    select_building_existence_stratum,
    summarize_building_existence,
)
from src.common.run_parameters import build_run_parameters_from_args
from src.common.shap_report import compute_shap_outputs
from src.common.spatial_cv import split_by_spatial_blocks
from src.common.summary import (
    DEFAULT_PROVENANCE_PACKAGES,
    build_provenance,
    save_summary,
)

logger = logging.getLogger(__name__)

# 植生被覆率（樹林＋草地低木）は独立した説明変数として投入せず、SHAP値を事後に
# 合算して読む。独立列にすると植生クラスの合計が土地被覆構成比に対して完全な線形
# 従属となり、本スクリプトが診断しようとしている多重共線性が形を変えて再発する
# （同 §2.2）。合算は平均絶対SHAP値どうしの和であり、グループ寄与の**上限**を
# 与える（行ごとに符号が逆のセルでは打ち消しが起こるため、符号付きSHAP値を先に
# 合算した場合の値以上になる）。順位の目安として読む。
VEGETATION_COVERAGE_COLUMNS = ["LULC_TREE_COV", "LULC_RANGE_COV"]


def order_excluded_features(
    candidate_columns: Sequence[str], excluded_features: Sequence[str]
) -> list[str]:
    """`--exclude-features` の指定を検査し、投入列の順に並べ直す。

    指定の順序で出力名・記録が変わらないよう、常に投入列の順にそろえる。

    Args:
        candidate_columns: 除く前の説明変数の列（`resolve_feature_columns` の戻り値）。
        excluded_features: 除く列名。
    Returns:
        投入列の順に並べた、除く列名のリスト。
    Raises:
        ValueError: 重複した指定・投入列に無い列名がある場合、または除いた後の説明変数が
            2列未満になる場合。
    """
    duplicated = sorted({name for name in excluded_features if excluded_features.count(name) > 1})
    if duplicated:
        raise ValueError(f"重複した指定があります: {duplicated}")
    unknown = [name for name in excluded_features if name not in candidate_columns]
    if unknown:
        raise ValueError(
            f"この構成で投入しない列が指定されています: {unknown}"
            f"（投入列: {', '.join(candidate_columns)}）"
        )
    ordered = [column for column in candidate_columns if column in excluded_features]
    if len(candidate_columns) - len(ordered) < 2:
        raise ValueError(f"除いた後の説明変数が2列未満になります: {ordered}")
    return ordered


def append_excluded_features_part(output_stem: str, excluded_features: Sequence[str]) -> str:
    """除いた説明変数の印を、出力ファイル名の接頭辞の末尾に付ける。

    Args:
        output_stem: `resolve_output_stem` の戻り値。
        excluded_features: 除いた列名（`order_excluded_features` の戻り値）。
    Returns:
        `{output_stem}_ex_{列名の小文字}...`（例: `..._ex_ndbi_lulc_built_cov`）。
        除く列が無い場合は `output_stem` のまま（既存の出力名を動かさない）。
    """
    if not excluded_features:
        return output_stem
    return "_".join([output_stem, "ex", *(name.lower() for name in excluded_features)])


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
        default=DEFAULT_LST_VALID_RATIO_THRESHOLD,
        help="LST_VALID_RATIOの下限（この値以上のセルを残す）",
    )
    parser.add_argument(
        "--require-valid-gis-mask",
        action="store_true",
        default=DEFAULT_REQUIRE_VALID_GIS_MASK,
        help=(
            "指定すると VALID_GIS_MASK == 1 のセルに限定する感度分析として実行する"
            "（既定は VALID_GIS_MASK を課さず有効域全体を対象にする）。"
        ),
    )
    parser.add_argument(
        "--sample-size", type=int, default=DEFAULT_SAMPLE_SIZE, help="抽出するサンプル数（0で全件）"
    )
    parser.add_argument("--random-state", type=int, default=DEFAULT_RANDOM_STATE, help="乱数シード")
    parser.add_argument(
        "--cv-splits", type=int, default=DEFAULT_CV_SPLITS, help="Spatial CVの分割数（2以上）"
    )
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
    parser.add_argument(
        "--shap-sample-size", type=int, default=DEFAULT_SHAP_SAMPLE_SIZE, help="SHAP評価サンプル数"
    )
    parser.add_argument(
        "--shap-background-size",
        type=int,
        default=DEFAULT_SHAP_BACKGROUND_SIZE,
        help="SHAP背景データ数",
    )
    parser.add_argument(
        "--rf-trees", type=int, default=DEFAULT_RF_TREES, help="ランダムフォレストの決定木本数"
    )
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
        "--building-existence",
        choices=BUILDING_EXISTENCE_MODES,
        default=DEFAULT_BUILDING_EXISTENCE_MODE,
        help=(
            "建物の有無（BUILD_COV > 0 OR BUILD_DEN > 0 から分析時に導出する BUILD_EXISTS）"
            "の扱い。none は従来どおり（建物高さの0補完のみ）、flag は BUILD_EXISTS を"
            "説明変数に加える、stratify は BUILD_EXISTS == 1 のセルだけで学習・評価する。"
            "stratify は母集団が変わるため --evaluation-cells とは併用できない。"
        ),
    )
    parser.add_argument(
        "--exclude-features",
        nargs="+",
        default=[],
        metavar="COLUMN",
        help=(
            "モデルへ投入する説明変数から除く列名（複数指定可。感度分析用）。他の引数で"
            "決まる投入列に無い列名はエラーにする。非NULLを要求するフィルタ列は変えない"
            "ため、除いても分析サンプルは同一になる。"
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

    # 水指数の構成が決まった後に、投入列との照合をデータを読む前に行う。
    try:
        args.exclude_features = order_excluded_features(
            resolve_feature_columns(
                args.variable_set,
                args.population_source,
                args.building_height,
                args.water_index,
                args.building_existence,
            ),
            args.exclude_features,
        )
    except ValueError as error:
        parser.error(f"--exclude-features: {error}")

    # 共通の評価セルは建物なしのセル（0補完のセル）を含むため、建物があるセルに
    # 絞る stratify では評価セルの一部が母集団から外れる（select_evaluation_rows が
    # 停止する）。原因の分かる形で、データを読む前に拒否する。
    if (
        args.building_existence == BUILDING_EXISTENCE_MODE_STRATIFY
        and args.evaluation_cells is not None
    ):
        parser.error(
            "--building-existence stratify は --evaluation-cells と併用できません"
            "（共通の評価セルは建物なしのセルを含むため）。"
        )
    return args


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
        building_existence: 建物の有無の記録（`build_building_existence_record` の
            戻り値）。stratify でも `population_size` は層に絞る前の母数のままで、
            層の大きさはこちらに残す。
    """

    sampled: pd.DataFrame
    dataset_filled_cell_count: int
    population_size: int
    population_filled_cell_count: int
    sample_filled_cell_count: int
    filter_dropout: dict[str, object]
    building_existence: dict[str, object]


def build_building_existence_record(
    building_existence_mode: str,
    filled: pd.DataFrame,
    population: pd.DataFrame,
    analysis_population_size: int,
    sampled: pd.DataFrame,
) -> dict[str, object]:
    """建物の有無の構成と、段階ごとの建物があるセルの数・平均建物高さの要約を組み立てる。

    構成（none・flag・stratify）の間で結果を並べるとき、標本に建物があるセルが
    どれだけ入り、そのセルの高さがどう分布するかを結果JSONから読めるようにする。

    Args:
        building_existence_mode: `BUILDING_EXISTENCE_MODES` のいずれか。
        filled: 建物高さ0補完の後・品質列フィルタの前の全行。
        population: 有効母集団（層に絞る前）。
        analysis_population_size: 標本を抽出した母集団の行数（stratify では層の行数、
            それ以外は `population` の行数）。
        sampled: 分析サンプル。
    Returns:
        結果JSON・診断JSONの `building_existence` に入れる辞書。
    """
    return {
        "mode": building_existence_mode,
        "definition": f"{BUILD_EXISTS_COLUMN} = 1 if BUILD_COV > 0 OR BUILD_DEN > 0 else 0",
        "dataset_exists_cell_count": int((filled[BUILD_EXISTS_COLUMN] == 1.0).sum()),
        "population": summarize_building_existence(population),
        "stratified": building_existence_mode == BUILDING_EXISTENCE_MODE_STRATIFY,
        "analysis_population_size": analysis_population_size,
        "sample": summarize_building_existence(sampled),
        "note": (
            "population は非NULL要求・品質列フィルタの後で、stratify の層に絞る前の"
            "有効母集団。analysis_population_size は標本を抽出した母集団の行数"
            "（stratify では BUILD_EXISTS = 1 の層の行数）。height_mean_summary は"
            "BUILD_EXISTS = 1 のセルでの BUILD_H_MEAN（0補完を含まない）。"
        ),
    }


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
    building_existence_mode: str = DEFAULT_BUILDING_EXISTENCE_MODE,
) -> FilteredSampleResult:
    """建物高さの補完→品質列フィルタ→（層別）→サンプリング→フィルタ脱落診断の順に適用する。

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
        building_existence_mode: `BUILDING_EXISTENCE_MODES` のいずれか。stratify なら
            有効母集団を `BUILD_EXISTS == 1` の層に絞ってから抽出する（フィルタ脱落の
            診断と `population_size` は絞る前の母集団のまま）。`BUILD_EXISTS_COLUMN`
            は flag のときだけ分析サンプルに残し、それ以外では外す（none の分析
            サンプルを構成を足す前と同じ列にするため）。
    Returns:
        `FilteredSampleResult`。
    Raises:
        ValueError: stratify と `evaluation_cells` を併用した場合。
    """
    if building_existence_mode == BUILDING_EXISTENCE_MODE_STRATIFY and evaluation_cells is not None:
        raise ValueError(
            "建物の有無の stratify は共通の評価セルと併用できません"
            "（共通の評価セルは建物なしのセルを含むため）。"
        )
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

    # 層別では、非NULL要求・品質列フィルタの後の母集団を建物があるセルに絞り、
    # その層から標本を抽出する（層の中の分割は run_models の GroupKFold が行う）。
    analysis_population = (
        select_building_existence_stratum(filtered)
        if building_existence_mode == BUILDING_EXISTENCE_MODE_STRATIFY
        else filtered
    )

    if evaluation_cells is None:
        sampled = sample_dataset(
            analysis_population, sample_size=sample_size, random_state=random_state
        )
    else:
        sampled = select_evaluation_rows(analysis_population, evaluation_cells)
    sample_filled_cell_count = int(sampled[BUILDING_HEIGHT_FILLED_COLUMN].sum())
    building_existence = build_building_existence_record(
        building_existence_mode,
        filled,
        filtered,
        len(analysis_population),
        sampled,
    )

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

    internal_columns = [BUILDING_HEIGHT_FILLED_COLUMN]
    if building_existence_mode != BUILDING_EXISTENCE_MODE_FLAG:
        internal_columns.append(BUILD_EXISTS_COLUMN)
    sampled = sampled.drop(columns=internal_columns)
    return FilteredSampleResult(
        sampled=sampled,
        dataset_filled_cell_count=dataset_filled_cell_count,
        population_size=population_size,
        population_filled_cell_count=population_filled_cell_count,
        sample_filled_cell_count=sample_filled_cell_count,
        filter_dropout=filter_dropout,
        building_existence=building_existence,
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
        matrix.to_csv(csv_path, encoding="utf-8")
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
    logger.info("来歴メタデータ（入力ファイルのハッシュ等）を記録します。")
    return build_provenance(
        "src.analysis.analysis_rq3_limited",
        input_paths=[dataset_path, *extra_input_paths],
        packages=(*DEFAULT_PROVENANCE_PACKAGES, *MODEL_METRICS_EXTRA_PROVENANCE_PACKAGES),
    )


@dataclass(frozen=True)
class RunSetup:
    """prepare_run の戻り値（データを読む前に決まる、実行ごとの設定）。

    Attributes:
        feature_columns: 指定から組み立てた説明変数の列（`--exclude-features` の列を
            除いた後、分散0の列を除く前）。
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
    feature_columns = [
        column
        for column in resolve_feature_columns(
            args.variable_set,
            args.population_source,
            args.building_height,
            args.water_index,
            args.building_existence,
        )
        if column not in args.exclude_features
    ]
    # フィルタ列は変数セット・建物高さ構成・水指数構成・除いた列に依らず一定にして、
    # 構成間の母数を揃える（`resolve_filter_columns` の docstring に理由を記す）。
    filter_columns = resolve_filter_columns()
    output_stem = resolve_output_stem(
        args.dataset_path,
        args.variable_set,
        args.population_source,
        args.require_valid_gis_mask,
        args.building_height,
        args.water_index,
        args.analysis_area,
        args.building_existence,
    )
    output_stem = append_excluded_features_part(output_stem, args.exclude_features)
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
        building_existence_mode=args.building_existence,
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
        # 建物の有無の扱い（none・flag・stratify）。セル数・高さの要約は
        # building_existence キーに別に残す。
        "building_existence_mode": args.building_existence,
        # 分光指数を投入しない coverage では None（水指数の構成を持たない）。
        "water_index_mode": args.water_index,
        "population_sources": list(args.population_source),
        "features": sample.model_feature_columns,
        "requested_features": setup.feature_columns,
        # --exclude-features で除いた列（requested_features には含まれない）。分散0のため
        # 自動で除いた列は dropped_constant_features に分けて記録する。
        "excluded_features": list(args.exclude_features),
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
        "building_existence": sample.filtered.building_existence,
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
    feature_importance_df.to_csv(feature_importance_path, index=False, encoding="utf-8")

    spatial_cv_folds_path = output_dir / f"{output_stem}_spatial_cv_folds.csv"
    model_run.spatial_cv_folds.to_csv(spatial_cv_folds_path, index=False, encoding="utf-8")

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
        "building_existence": filtered.building_existence,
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


def main(argv: list[str] | None = None) -> None:
    """Limitedシナリオの分析（cell_id結合の新経路）を実行して結果を保存する。

    Args:
        argv: コマンドライン引数のリスト。None のときはコマンドラインの引数を使う。

    Returns:
        None
    """
    configure_logging()
    # 画面の無い環境でも図を保存できるよう、描画のバックエンドを Agg にする
    matplotlib.use("Agg")
    args = parse_arguments(argv)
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
    sample.sampled.to_csv(sampled_path, index=False, encoding="utf-8")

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
