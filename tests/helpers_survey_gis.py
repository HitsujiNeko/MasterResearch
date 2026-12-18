"""測量GIS（merge_*.gpkg）を読む処理のテストで共有する補助定義。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import geopandas as gpd
import pyogrio

# TCVN3 とみられるバイト列（実データの「H\xb5 N\xe9i」と同じ形）
NON_UTF8_TEXT_BYTES = b"H\xb5 N\xe9i"
# `Text` がこの値の行は、書き出し後に NON_UTF8_TEXT_BYTES へ置き換える
NON_UTF8_PLACEHOLDER = "PLACEHOLDER"


def write_survey_gpkg(path: Path, frame: gpd.GeoDataFrame) -> None:
    """合成レイヤを merge_*.gpkg と同じ形（型混在・CRS なし）で書き、Text を不正なバイト列にする。

    空間索引のトリガーは SQLite 単体に無い関数（ST_IsEmpty）を呼ぶため、索引なしで書く。
    """
    pyogrio.write_dataframe(
        frame,
        path,
        layer="elements",
        geometry_type="Unknown",
        promote_to_multi=False,
        layer_options={"SPATIAL_INDEX": "NO"},
    )
    # GDAL は UTF-8 で書くため、実データと同じ不正なバイト列は SQLite で直接書き込む
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE elements SET Text = CAST(? AS TEXT) WHERE Text = ?",
            (NON_UTF8_TEXT_BYTES, NON_UTF8_PLACEHOLDER),
        )
