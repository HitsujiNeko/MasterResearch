"""`dataset_tables` と元のスクリプトのテストで共有する補助。"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pyogrio


def _write_table(path: Path, layer_name: str, frame: pd.DataFrame) -> None:
    """属性のみのテーブルを書き出す。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    pyogrio.write_dataframe(frame, path, layer=layer_name, driver="GPKG")
