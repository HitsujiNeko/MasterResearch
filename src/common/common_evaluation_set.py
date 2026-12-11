"""シナリオ間で共通の評価セル集合の求め方と、評価セル CSV の保存先の規則。"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.analysis.urban_params.canonical_grid import assign_canonical_blocks
from src.common import rq3_limited as limited
from src.common import rq3_satellite_only as satellite_only
from src.common.analysis_dataset import ANALYSIS_AREA_ROI, analysis_area_output_part, sample_dataset
from src.common.analysis_runs import build_observation_label
from src.common.config import PROJECT_ROOT
from src.common.evaluation_cells import (
    CELL_ID_COLUMN,
    FOLD_COLUMN,
    build_evaluation_cells,
    build_fold_labels,
)
from src.common.rq3_defaults import DEFAULT_RANDOM_STATE
from src.common.spatial_cv import split_by_spatial_blocks

logger = logging.getLogger(__name__)

SATELLITE_ONLY_CONFIGURATION = "satellite_only"


# Limited で共通集合に含める人口ソース。構成を加える場合はここへ追加する。
LIMITED_POPULATION_SOURCES = ("worldpop2020", "landscan2020", "landscan2023")


# 共通セル上で2つのデータセットの値が一致することを検査する列。
CONSISTENCY_COLUMNS = ("LST", "NDVI", "NDBI")


# 脱落セルの性格として平均を記録する列（LST は平均・標準偏差を記録する）。
DROPOUT_MEAN_COLUMNS = ("NDVI", "BUILD_COV", "LULC_WATER_COV")


DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "data" / "output" / "common_evaluation"


# 来歴で生成スクリプトと既定の監視パス（`src/common/` 等）に加えて監視するコード。
# 有効母集団の定義（`build_valid_population`・`resolve_required_mask_columns`）と Limited の
# 構成は `src/common/` にあり既定の監視に含まれる。分析の構成を指定する両分析スクリプトも、
# 陳腐化の見逃しを避ける側で監視する。フィルタを広げても既存の評価セルは新しい母集団に
# 含まれ、分析時の停止条件では検出できないため、来歴の監視で陳腐化として検出する。
ANALYSIS_SCRIPT_WATCH_PATHS = (
    "src/analysis/analysis_rq3_satellite_only.py",
    "src/analysis/analysis_rq3_limited.py",
)


def resolve_default_output_dir(dataset_path: Path, analysis_area: str = ANALYSIS_AREA_ROI) -> Path:
    """データセット名に含まれる観測日時と分析対象範囲から、既定の出力先を求める。

    Args:
        dataset_path: Satellite Only のデータセットパス。
        analysis_area: 分析対象範囲（`ANALYSIS_AREAS` のいずれか）。既定は `roi`。
    Returns:
        `data/output/common_evaluation/{日付}_{時刻}`。日時が読めない場合は
        データセット名をそのまま使う。範囲が `roi` 以外なら末尾に `_area_{範囲}`
        を付ける（`analysis_area_output_part` の規則）。
    Raises:
        ValueError: `analysis_area` が対応外の場合。
    """
    stem = dataset_path.stem
    label = build_observation_label(stem)
    name = stem if label == stem else label.replace("-", "").replace(":", "").replace(" ", "_")
    area_part = analysis_area_output_part(analysis_area)
    return DEFAULT_OUTPUT_ROOT / (f"{name}_{area_part}" if area_part else name)


def resolve_cells_path(output_dir: Path, random_state: int) -> Path:
    """評価セル CSV の保存先を求める。

    比較・反復のスクリプトも同じ規則で既定の入力パスを求めるため、関数にしておく。

    Args:
        output_dir: 出力先ディレクトリ。
        random_state: 標本抽出の乱数シード。
    Returns:
        `{output_dir}/evaluation_cells_seed{random_state}.csv`。
    """
    return output_dir / f"evaluation_cells_seed{random_state}.csv"


def resolve_default_cells_path() -> Path:
    """既定の引数で生成したときの評価セル CSV のパスを求める。

    Returns:
        衛星データのみの既定のデータセットから決まる出力先と、既定の乱数シードによる
        `resolve_cells_path` の値。
    """
    output_dir = resolve_default_output_dir(satellite_only.DEFAULT_DATASET_PATH)
    return resolve_cells_path(output_dir, DEFAULT_RANDOM_STATE)


def build_configuration_populations(
    satellite_only_dataframe: pd.DataFrame,
    limited_dataframe: pd.DataFrame,
    lst_valid_ratio_threshold: float,
    analysis_area: str = ANALYSIS_AREA_ROI,
) -> dict[str, pd.DataFrame]:
    """4構成それぞれの有効母集団を、各分析スクリプトの関数で求める。

    戻り値の各データフレームは、共通集合の生成と脱落セルの集計に使う列だけを持つ。
    Satellite Only は建物被覆・水域被覆の列を持たないため、Limited のデータセット
    から `cell_id` で引いて付ける（`attach_limited_land_cover`）。

    Args:
        satellite_only_dataframe: `satellite_only.load_scenario_dataset` の戻り値。
        limited_dataframe: `limited.load_scenario_dataset`（人口3版を指定）の戻り値。
        lst_valid_ratio_threshold: `LST_VALID_RATIO` の下限。
        analysis_area: 分析対象範囲（`ANALYSIS_AREAS` のいずれか）。全構成に同じ範囲を
            課す。既定は `roi`。
    Returns:
        構成名をキー、有効母集団（`cell_id`・`CONSISTENCY_COLUMNS`・
        `DROPOUT_MEAN_COLUMNS` の列）を値とする辞書。並びは
        `build_configuration_names` の順。
    """
    value_columns = [CELL_ID_COLUMN, *dict.fromkeys([*CONSISTENCY_COLUMNS, *DROPOUT_MEAN_COLUMNS])]
    populations: dict[str, pd.DataFrame] = {}

    satellite_population = satellite_only.build_valid_population(
        satellite_only_dataframe,
        lst_valid_ratio_threshold=lst_valid_ratio_threshold,
        required_mask_columns=satellite_only.resolve_required_mask_columns(analysis_area),
    )
    populations[SATELLITE_ONLY_CONFIGURATION] = attach_limited_land_cover(
        satellite_population[[CELL_ID_COLUMN, *CONSISTENCY_COLUMNS]], limited_dataframe
    )[value_columns]

    filter_columns = limited.resolve_filter_columns()
    for source in LIMITED_POPULATION_SOURCES:
        logger.info("Limited（%s）の有効母集団を求めます。", source)
        result = limited.build_valid_population(
            limited_dataframe,
            filter_columns=filter_columns,
            lst_valid_ratio_threshold=lst_valid_ratio_threshold,
            required_mask_columns=limited.resolve_required_mask_columns([source], analysis_area),
        )
        # 補完後の全行（filled）は使わないため、母集団の必要な列だけを残す。
        populations[f"limited_{source}"] = result.population[value_columns].reset_index(drop=True)
    return populations


def attach_limited_land_cover(
    population: pd.DataFrame, limited_dataframe: pd.DataFrame
) -> pd.DataFrame:
    """Satellite Only の母集団へ、Limited のデータセットの建物被覆・水域被覆を付ける。

    Args:
        population: `cell_id` を持つデータフレーム。
        limited_dataframe: Limited のデータセット（`cell_id`・`BUILD_COV`・
            `LULC_WATER_COV` を持つ）。
    Returns:
        `population` の行順のまま、2列を左結合したデータフレーム。Limited 側に
        無いセルは欠測（NaN）になる。
    """
    land_cover_columns = [
        column for column in DROPOUT_MEAN_COLUMNS if column not in population.columns
    ]
    return population.merge(
        limited_dataframe[[CELL_ID_COLUMN, *land_cover_columns]],
        on=CELL_ID_COLUMN,
        how="left",
        validate="one_to_one",
    )


def intersect_cell_ids(populations: Mapping[str, pd.DataFrame]) -> np.ndarray:
    """全構成の有効母集団に共通する cell_id を、昇順で返す。

    Args:
        populations: `build_configuration_populations` の戻り値。
    Returns:
        共通する cell_id の昇順配列（int64）。
    Raises:
        ValueError: 構成が1つも無い場合。
    """
    if not populations:
        raise ValueError("共通集合を取る構成がありません。")
    common: np.ndarray | None = None
    for population in populations.values():
        cell_ids = population[CELL_ID_COLUMN].to_numpy(dtype=np.int64)
        common = cell_ids if common is None else np.intersect1d(common, cell_ids)
    return np.unique(common).astype(np.int64)


def draw_evaluation_cells(
    common_cell_ids: np.ndarray,
    sample_size: int,
    random_state: int,
    block_size_m: int,
    scale: int,
    cv_splits: int,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """共通集合から標本を抽出し、空間ブロックと fold を割り当てる。

    分析スクリプトと同じ順序（抽出 → 抽出後の標本へのブロック割り当て → GroupKFold）
    で行う。ブロック割り当てを抽出より先にすると各ブロックのセル数が不均等に減り、
    fold のサイズ均衡が崩れるため（分析スクリプトの `build_filtered_sample` 参照）。

    Args:
        common_cell_ids: 共通集合の cell_id（昇順）。
        sample_size: 標本サイズ（0で全件）。
        random_state: 乱数シード。
        block_size_m: ブロックの一辺の長さ（m）。
        scale: 正準グリッドの解像度（m/セル）。
        cv_splits: 分割数。
    Returns:
        評価セル（`build_evaluation_cells` の戻り値）と、標本の概要
        （行数・非空ブロック数・fold ごとの行数）の辞書のタプル。
    """
    common = pd.DataFrame({CELL_ID_COLUMN: np.sort(common_cell_ids)})
    sampled = sample_dataset(common, sample_size=sample_size, random_state=random_state)
    cell_ids = sampled[CELL_ID_COLUMN].to_numpy(dtype=np.int64)
    block_ids, block_info = assign_canonical_blocks(cell_ids, block_size_m, scale)
    folds = split_by_spatial_blocks(block_ids, n_splits=cv_splits)
    cells = build_evaluation_cells(cell_ids, block_ids, build_fold_labels(folds, len(cell_ids)))
    fold_sizes = cells[FOLD_COLUMN].value_counts().sort_index()
    summary = {
        "row_count": int(len(cells)),
        "n_blocks": int(block_info["n_blocks"]),
        "fold_sizes": {str(int(fold)): int(size) for fold, size in fold_sizes.items()},
    }
    return cells, summary
