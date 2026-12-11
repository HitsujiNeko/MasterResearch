"""共通評価セルから標本を抽出し直す反復の、母集団と構成の組み立て。"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.common import rq3_limited as limited
from src.common import rq3_satellite_only as satellite_only
from src.common.common_evaluation_set import (
    ANALYSIS_SCRIPT_WATCH_PATHS,
    build_configuration_populations,
    intersect_cell_ids,
)
from src.common.config import PROJECT_ROOT
from src.common.cv_paired_comparison import FOLD_METRIC_COLUMNS
from src.common.evaluation_cells import EvaluationSet
from src.common.summary import compute_file_sha256

logger = logging.getLogger(__name__)

SCENARIOS = ("satellite_only", "limited")


SEED_COLUMN = "seed"


# シード間の差の分布で示すパーセンタイル。
DIFFERENCE_PERCENTILES = (2.5, 97.5)


# 来歴で生成スクリプトと既定の監視パスに加えて監視するコード。共通集合の求め方
# （`build_configuration_populations`）と抽出（`draw_evaluation_cells`）は `src/common/` に
# あり既定の監視に含まれる。両分析スクリプトと評価セル生成スクリプトも、陳腐化の見逃しを
# 避ける側で監視する。
REPEAT_WATCH_PATHS = (
    *ANALYSIS_SCRIPT_WATCH_PATHS,
    "src/analysis/build_common_evaluation_set.py",
)


# 出力名に水指数の接尾辞を付けない構成。`--water-index` を加える前の出力（採用構成 `none` で
# 生成済み）の名前を保つための値であり、Limited の既定値とは独立に固定する。既定値を基準に
# すると、既定を変えた瞬間に既存の出力と名前が入れ替わって上書きするためである
# （`rq3_limited.resolve_output_stem` と同じ考え方）。
UNSUFFIXED_WATER_INDEX_MODE = limited.WATER_INDEX_MODE_NONE


def resolve_output_suffix(water_index_mode: str) -> str:
    """水指数の構成から、出力名（結果・途中結果の保存先）の接尾辞を求める。

    `UNSUFFIXED_WATER_INDEX_MODE`（採用構成 `none`）のときは付けず、それ以外は
    `_wi_{構成}` を付ける。採用構成の既存の出力名を変えずに、感度分析の結果を
    同じディレクトリへ上書きせずに置くためである。

    Args:
        water_index_mode: `limited.WATER_INDEX_MODES` のいずれか。
    Returns:
        接尾辞（付けない場合は空文字列）。
    Raises:
        ValueError: `water_index_mode` が対応外の場合。
    """
    if water_index_mode not in limited.WATER_INDEX_MODES:
        raise ValueError(f"対応していない水指数の構成です: {water_index_mode}")
    if water_index_mode == UNSUFFIXED_WATER_INDEX_MODE:
        return ""
    return f"_wi_{water_index_mode}"


def resolve_limited_feature_columns(
    water_index_mode: str = limited.DEFAULT_WATER_INDEX_MODE,
) -> list[str]:
    """Limited で投入する説明変数の列名を求める。

    水指数以外の軸（変数セット・人口ソース・建物高さ）はスクリプトの既定値（採用構成）を使う。

    Args:
        water_index_mode: 水指数の構成。既定は Limited のスクリプトの既定値（採用構成）。
    Returns:
        `limited.resolve_feature_columns` の戻り値。
    """
    return limited.resolve_feature_columns(
        limited.DEFAULT_VARIABLE_SET,
        list(limited.DEFAULT_POPULATION_SOURCES),
        limited.DEFAULT_BUILDING_HEIGHT_MODE,
        water_index_mode,
    )


def prepare_limited_sample(
    sampled: pd.DataFrame,
    feature_columns: Sequence[str],
    water_index_mode: str = limited.DEFAULT_WATER_INDEX_MODE,
) -> tuple[pd.DataFrame, list[str], list[str]]:
    """Limited の標本に、分析スクリプトと同じ特徴量の処理を施す。

    主成分化（構成が主成分を使う場合）と分散0の列の除外を、Limited の
    スクリプトの関数で行う（`main()` と同じ順序）。

    Args:
        sampled: 有効母集団から選んだ標本。
        feature_columns: 投入候補の列（`resolve_limited_feature_columns`）。
        water_index_mode: 水指数の構成（`feature_columns` を求めたときと同じ値）。
    Returns:
        （処理後の標本, 投入した列, 除外した列）のタプル。
    Raises:
        ValueError: 除外の結果、説明変数が2列未満になった場合。
    """
    if limited.DEFAULT_BUILDING_HEIGHT_MODE == limited.BUILDING_HEIGHT_MODE_PC1:
        sampled, _ = limited.add_building_height_pc1(sampled)
    if water_index_mode == limited.WATER_INDEX_MODE_PC1:
        sampled, _ = limited.add_vegetation_water_pc1(sampled)
    kept, dropped = limited.drop_constant_features(sampled, feature_columns)
    if len(kept) < 2:
        raise ValueError(f"分散0の列を除外した結果、説明変数が2列未満になりました: {kept}")
    return sampled, kept, dropped


def build_limited_configuration(
    water_index_mode: str = limited.DEFAULT_WATER_INDEX_MODE,
) -> dict[str, Any]:
    """Limited の構成を、結果・実行条件に記録する形で返す。

    Args:
        water_index_mode: 水指数の構成。既定は Limited のスクリプトの既定値（採用構成）。
    Returns:
        変数セット・建物高さ構成・水指数構成・人口ソースの辞書。
    """
    return {
        "variable_set": limited.DEFAULT_VARIABLE_SET,
        "building_height_mode": limited.DEFAULT_BUILDING_HEIGHT_MODE,
        "water_index_mode": water_index_mode,
        "population_sources": list(limited.DEFAULT_POPULATION_SOURCES),
    }


def resolve_dataset_paths(metadata: Mapping[str, Any]) -> dict[str, Path]:
    """評価セルのメタデータに記録された両データセットのパスを求める。

    Args:
        metadata: 評価セルのメタデータ（`datasets` にシナリオ名 → プロジェクト相対パスを持つ）。
    Returns:
        `satellite_only`・`limited` をキーとする絶対パスの辞書。
    """
    return {scenario: PROJECT_ROOT / metadata["datasets"][scenario] for scenario in SCENARIOS}


def compute_dataset_hashes(metadata: Mapping[str, Any]) -> dict[str, str]:
    """評価セルのメタデータに記録された両データセットの SHA-256 を求める。

    データセットを作り直すと、セルの集合と fold が同じままでも値が変わりうる。標本の
    ダイジェストでは検出できないため、データセットの中身も実行条件で照合する。
    求めた値は来歴の入力のハッシュにもそのまま使う（約1GB のデータセットを二重に
    読まないため。データセットを読み込む直前の中身を表す）。

    Args:
        metadata: 評価セルのメタデータ（`datasets` にシナリオ名 → パスを持つ）。
    Returns:
        `satellite_only`・`limited` をキーとする SHA-256 の辞書。
    Raises:
        FileNotFoundError: データセットが無い場合。
    """
    return {
        scenario: compute_file_sha256(path)
        for scenario, path in resolve_dataset_paths(metadata).items()
    }


def summarize_seed_differences(differences: pd.DataFrame) -> dict[str, Any]:
    """シードごとの対応のある差（fold 平均どうしの差）の分布を求める。

    Args:
        differences: 全シードの fold ごとの差（`seed` 列と指標の列を持つ）。
    Returns:
        指標名 → 平均・sd・パーセンタイルの辞書。
    """
    per_seed = differences.groupby(SEED_COLUMN)[list(FOLD_METRIC_COLUMNS)].mean()
    summary: dict[str, Any] = {}
    for column in FOLD_METRIC_COLUMNS:
        values = per_seed[column].to_numpy()
        percentiles = np.percentile(values, DIFFERENCE_PERCENTILES)
        summary[column] = {
            "mean": float(values.mean()),
            "sd": float(values.std(ddof=1)),
            **{
                f"p{percentile:g}": float(value)
                for percentile, value in zip(DIFFERENCE_PERCENTILES, percentiles, strict=True)
            },
        }
    return summary


def build_populations(evaluation_set: EvaluationSet) -> tuple[np.ndarray, dict[str, pd.DataFrame]]:
    """評価セルのメタデータに記録された定義で、共通集合と両シナリオの有効母集団を求める。

    Args:
        evaluation_set: 主シードの評価セル。
    Returns:
        （共通集合の cell_id, `satellite_only`・`limited` をキーとする有効母集団）のタプル。
    Raises:
        ValueError: 分析対象範囲が対応外の場合、または求め直した共通集合の母数が
            メタデータの記録と一致しない場合。
    """
    metadata = evaluation_set.metadata
    # 評価セルを作ったときと同じ範囲で、読込・有効母集団を作り直す。
    analysis_area = metadata["analysis_area"]
    dataset_paths = resolve_dataset_paths(metadata)
    satellite_path = dataset_paths["satellite_only"]
    limited_path = dataset_paths["limited"]
    threshold = metadata["lst_valid_ratio_threshold"]

    logger.info("Satellite Only のデータセットを読み込みます: %s", satellite_path)
    satellite_dataframe = satellite_only.load_scenario_dataset(satellite_path, analysis_area)
    logger.info("Limited のデータセットを読み込みます: %s", limited_path)
    limited_dataframe = limited.load_scenario_dataset(
        limited_path,
        [
            source.removeprefix("limited_")
            for source in metadata["configurations"]
            if source.startswith("limited_")
        ],
        analysis_area,
    )
    common_cell_ids = intersect_cell_ids(
        build_configuration_populations(
            satellite_dataframe, limited_dataframe, threshold, analysis_area
        )
    )
    if len(common_cell_ids) != metadata["common_size"]:
        raise ValueError(
            f"求め直した共通集合の母数（{len(common_cell_ids):,}）がメタデータの記録"
            f"（{metadata['common_size']:,}）と一致しません。"
        )
    populations = {
        "satellite_only": satellite_only.build_valid_population(
            satellite_dataframe,
            lst_valid_ratio_threshold=threshold,
            required_mask_columns=satellite_only.resolve_required_mask_columns(analysis_area),
        ),
        "limited": limited.build_valid_population(
            limited_dataframe,
            filter_columns=limited.resolve_filter_columns(),
            lst_valid_ratio_threshold=threshold,
            required_mask_columns=limited.resolve_required_mask_columns(
                list(limited.DEFAULT_POPULATION_SOURCES), analysis_area
            ),
        ).population,
    }
    return common_cell_ids, populations
