"""RQ3 の衛星データのみ（satellite_only）の定義（列・既定の入出力先・有効母集団）。"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from src.common.analysis_dataset import (
    ANALYSIS_AREA_ROI,
    DEFAULT_REQUIRED_MASK_COLUMNS,
    IN_ANALYSIS_AREA_COLUMN,
    LST_VALID_RATIO_COLUMN,
    analysis_area_output_part,
    filter_valid_rows,
    load_analysis_dataset,
    require_analysis_area_columns,
    resolve_analysis_area_mask_columns,
)
from src.common.config import PRIMARY_OBSERVATION_ID, PROJECT_ROOT

# 分析対象は30m・単一観測日（2022-09-06 03:23:58Z）に限定する
# （Limitedと同じ制約。他日時・他スケールの拡張は別途行う）。
DEFAULT_DATASET_PATH = (
    PROJECT_ROOT
    / "data"
    / "output"
    / "datasets"
    / f"dataset_satellite_only_{PRIMARY_OBSERVATION_ID}_hanoi_30m.gpkg"
)


# 旧経路（data/output/satellite_only/）とは集計単位・格子が異なる別物のため、
# 出力先ディレクトリを分ける。
DEFAULT_OUTPUT_DIR = (
    PROJECT_ROOT / "data" / "output" / "satellite_only_cellbased" / PRIMARY_OBSERVATION_ID
)


FEATURE_COLUMNS = ["NDVI", "NDBI", "NDWI"]


TARGET_COLUMN = "LST"


def resolve_output_stem(dataset_path: Path, analysis_area: str = ANALYSIS_AREA_ROI) -> str:
    """データセットパスと分析対象範囲から出力ファイル名の接頭辞を求める。

    分析対象範囲の部品（`roi` は付けず、それ以外は `area_{範囲}`）の規則は
    `analysis_area_output_part` に一本化しており、Limited と共有する。

    Args:
        dataset_path: 分析用データセットGeoPackageのパス。
        analysis_area: 分析対象範囲（`ANALYSIS_AREAS` のいずれか）。既定は `roi`。
    Returns:
        出力ファイル名の接頭辞（データセットファイル名の拡張子を除いた部分に、
        `roi` 以外なら範囲の印を `_` で連結したもの）。
    Raises:
        ValueError: `analysis_area` が対応外の場合。
    """
    area_part = analysis_area_output_part(analysis_area)
    if not area_part:
        return dataset_path.stem
    return f"{dataset_path.stem}_{area_part}"


def resolve_required_mask_columns(analysis_area: str = ANALYSIS_AREA_ROI) -> tuple[str, ...]:
    """`== 1` を要求する品質列名を、分析対象範囲に応じて組み立てる。

    有効母集団の定義の一部であり、`main()` と、シナリオ間で共通の評価セル集合を
    作る処理の両方がこの関数を呼ぶ（条件を呼び出し側で書き直さないため）。

    Args:
        analysis_area: 分析対象範囲（`ANALYSIS_AREAS` のいずれか）。既定は `roi`。
    Returns:
        `DEFAULT_REQUIRED_MASK_COLUMNS` に分析対象範囲の品質列を加えたタプル。
    Raises:
        ValueError: `analysis_area` が対応外の場合。
    """
    return (*DEFAULT_REQUIRED_MASK_COLUMNS, *resolve_analysis_area_mask_columns(analysis_area))


def load_scenario_dataset(
    dataset_path: Path, analysis_area: str = ANALYSIS_AREA_ROI
) -> pd.DataFrame:
    """Satellite Only の分析に使う列だけを読み込み、分析対象範囲の品質列を検査する。

    分析対象範囲の品質列は、フィルタ条件（`resolve_required_mask_columns`）だけで
    なく読込列にも加える。読込列に無いと列が読まれず、
    `require_analysis_area_columns` が常に停止する。

    Args:
        dataset_path: 分析用データセットGeoPackageのパス。
        analysis_area: 分析対象範囲（`ANALYSIS_AREAS` のいずれか）。既定は `roi`。
    Returns:
        読み込んだデータフレーム（フィルタ前の全行）。
    Raises:
        ValueError: `analysis_area` が対応外の場合、または分析対象範囲の品質列が
            データセットに無い場合。
    """
    # 実際に使う列だけを読み込み、他シナリオ用の品質列等の読込コストを避ける。
    required_columns = [
        "cell_id",
        "lon",
        "lat",
        *FEATURE_COLUMNS,
        TARGET_COLUMN,
        IN_ANALYSIS_AREA_COLUMN,
        LST_VALID_RATIO_COLUMN,
        *resolve_analysis_area_mask_columns(analysis_area),
    ]
    dataframe = load_analysis_dataset(dataset_path, columns=required_columns)
    # 存在しない列は読込時に黙って読み飛ばされるため、読込後に検査する。
    require_analysis_area_columns(dataframe, analysis_area, dataset_path)
    return dataframe


def build_valid_population(
    dataframe: pd.DataFrame,
    lst_valid_ratio_threshold: float,
    required_mask_columns: tuple[str, ...] = DEFAULT_REQUIRED_MASK_COLUMNS,
) -> pd.DataFrame:
    """品質列フィルタを適用し、サンプリング前の有効母集団を求める。

    有効母集団の定義（分光指数と LST が非NULL・品質列が1・`LST_VALID_RATIO` が
    下限以上）を1か所に置き、`build_filtered_sample` と、シナリオ間で共通の
    評価セル集合を作る処理の両方から呼ぶ。

    Args:
        dataframe: `load_scenario_dataset` の戻り値。
        lst_valid_ratio_threshold: `LST_VALID_RATIO` の下限。
        required_mask_columns: `== 1` を要求する品質列名
            （`resolve_required_mask_columns` の戻り値）。
    Returns:
        有効母集団のデータフレーム（行の並びは入力のまま）。
    """
    return filter_valid_rows(
        dataframe,
        feature_columns=FEATURE_COLUMNS,
        target_column=TARGET_COLUMN,
        lst_valid_ratio_threshold=lst_valid_ratio_threshold,
        required_mask_columns=required_mask_columns,
    )
