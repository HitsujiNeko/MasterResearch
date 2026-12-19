"""測量GIS（merge_*.gpkg）の読み込み。

測量GISは CAD（DGN）由来で、ファイルに CRS が無く、`Text` に UTF-8 として読めない
バイト列がある。この 2 点を補って読む処理を、測量GISを使うスクリプトで共有する。
"""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import pyogrio

from src.common.config import HANOI_VN2000_CRS

# ファイルに CRS が無いため付与する座標系（研究者が確認済みの正本）
SURVEY_CRS = HANOI_VN2000_CRS
# 文字列列を読む文字コード。すべてのバイトが 1 文字に対応するため、元のバイト列を失わない
TEXT_READ_ENCODING = "latin-1"


def read_survey_layer(path: Path) -> gpd.GeoDataFrame:
    """測量GISの merge_*.gpkg を読み、EPSG:5897 を付与する。

    文字列列は latin-1 で読む（UTF-8 として不正なバイト列があっても失わないため）。

    Args:
        path: merge_*.gpkg のパス。

    Returns:
        CRS に EPSG:5897 を付与した GeoDataFrame。

    Raises:
        ValueError: ファイルが CRS を持っている場合（前提と違うため、付与で上書きしない）。
    """
    # 環境変数 PYOGRIO_USE_ARROW=1 でも Arrow 経路（UTF-8 として解釈し不正なバイトで失敗する）に
    # 切り替わらないよう、latin-1 の指定が効く従来の経路を明示する
    gdf = pyogrio.read_dataframe(path, encoding=TEXT_READ_ENCODING, use_arrow=False)
    if gdf.crs is not None:
        raise ValueError(
            f"{path.name} は CRS（{gdf.crs.to_string()}）を持っています。"
            f"CRS の無いファイルに {SURVEY_CRS} を付与する前提と違うため、中身を確認してください"
        )
    return gdf.set_crs(SURVEY_CRS)
