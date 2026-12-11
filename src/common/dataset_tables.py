"""分析用データセットの出力先の規則と、パラメータテーブルの読み込み。"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pyogrio

from src.analysis.urban_params.config import DATASETS_OUTPUT_PARTS, PROJECT_ROOT, resolve_table_path
from src.analysis.urban_params.tables import CELL_ID_COLUMN

# 水域優位セルの人口密度欠測を0で補完する基準。``LULC_WATER_COV >= 0.9`` を
# 「水域優位」とみなす基準は、``diagnose_nodata_dropout.py``・結果ドキュメントが
# 水域セルの残存率を報告する際の基準と揃えている。
WATER_DOMINANT_THRESHOLD = 0.9


def population_filled_flag_column(column_suffix: str) -> str:
    """人口ソースの接尾辞から、水域優位0補完のフラグ列名を組み立てる。

    ``fill_missing_population_for_water_dominant_cells`` が付与する列であり、
    「データが無い（NULL）」と「水域優位につき0を補完した（実測ではない0）」を
    区別するために持つ。人口密度・有効画素率どうしと同じ理由（連続量であり
    0が実測値でありうる）で ``MISSING_REASON`` の値だけでは表現できない。

    Args:
        column_suffix: 列名へ付けるデータソース識別子（``ParamSet.column_suffix``。
            例: ``"WORLDPOP2020"``）。
    Returns:
        対応するフラグ列名（例: ``"POP_FILLED_WORLDPOP2020"``）。
    """
    return f"POP_FILLED_{column_suffix}"


def resolve_dataset_path(
    dataset_name: str,
    city: str,
    scale: int,
    base_dir: Path | None = None,
) -> Path:
    """分析用データセットの出力先パスを決める。

    Args:
        dataset_name: データセット名。
        city: 都市ID。
        scale: coarseグリッド解像度（m）。
        base_dir: 出力ルート。``None`` の場合は ``data/output/datasets`` を使う。

    Returns:
        ``{base_dir}/dataset_{name}_{city}_{scale}m.gpkg`` の絶対パス。
    """
    root = base_dir if base_dir is not None else PROJECT_ROOT.joinpath(*DATASETS_OUTPUT_PARTS)
    return root / f"dataset_{dataset_name}_{city}_{scale}m.gpkg"


def load_param_table(
    table_name: str,
    city: str,
    scale: int,
    params_dir: Path | None,
) -> pd.DataFrame:
    """パラメータテーブルを読み込む。

    Args:
        table_name: テーブル名。ファイル名・レイヤ名の双方に使う。
        city: 都市ID。
        scale: coarseグリッド解像度（m）。
        params_dir: パラメータテーブルの格納ルート。

    Returns:
        ``cell_id`` を含むテーブル。

    Raises:
        FileNotFoundError: テーブルが存在しない場合。
        ValueError: テーブルが ``cell_id`` 列を持たない場合、または ``cell_id`` に
            重複がある場合。
    """
    table_path = resolve_table_path(city, scale, table_name, params_dir)
    if not table_path.exists():
        raise FileNotFoundError(
            f"パラメータテーブルが見つかりません: {table_path}。"
            " 先に python -m src.analysis.urban_params で算出してください。"
        )

    table = pyogrio.read_dataframe(table_path, layer=table_name, read_geometry=False)
    if CELL_ID_COLUMN not in table.columns:
        raise ValueError(f"テーブルに {CELL_ID_COLUMN} 列がありません: {table_path}")
    # 重複があると結合で行が増える。値の誤りではなく行数の誤りとして現れ、
    # 気づくのが遅れるため、読み込みの時点で弾く。
    if table[CELL_ID_COLUMN].duplicated().any():
        raise ValueError(f"テーブルの {CELL_ID_COLUMN} に重複があります: {table_path}")
    return table
