"""`dataset_tables` のテスト。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.common.dataset_tables import (
    load_param_table,
    population_filled_flag_column,
    resolve_dataset_path,
)
from tests.helpers_dataset_tables import _write_table


def test_resolve_dataset_path_includes_city_and_scale(tmp_path: Path) -> None:
    """出力ファイル名に都市とスケールが含まれる。"""
    path = resolve_dataset_path("limited", "hanoi", 30, base_dir=tmp_path)

    assert path == tmp_path / "dataset_limited_hanoi_30m.gpkg"


def test_load_param_table_missing_file_suggests_calculation_command(tmp_path: Path) -> None:
    """テーブルが無い場合は、算出コマンドを案内するFileNotFoundErrorになる。"""
    with pytest.raises(FileNotFoundError, match="src.analysis.urban_params"):
        load_param_table("build_gba", "hanoi", 30, tmp_path)


def test_load_param_table_rejects_duplicated_cell_id(tmp_path: Path) -> None:
    """cell_id に重複があるテーブルはValueErrorになる（結合で行が増えるため）。"""
    table_path = tmp_path / "hanoi" / "30m" / "build_gba.gpkg"
    _write_table(
        table_path,
        "build_gba",
        pd.DataFrame(
            {
                "cell_id": np.array([1_000_001, 1_000_001], dtype=np.int64),
                "BUILD_COV": np.array([0.1, 0.2], dtype=np.float32),
            }
        ),
    )

    with pytest.raises(ValueError, match="重複"):
        load_param_table("build_gba", "hanoi", 30, tmp_path)


def test_load_param_table_rejects_table_without_key_column(tmp_path: Path) -> None:
    """cell_id 列を持たないテーブルはValueErrorになる。"""
    table_path = tmp_path / "hanoi" / "30m" / "build_gba.gpkg"
    _write_table(
        table_path,
        "build_gba",
        pd.DataFrame({"BUILD_COV": np.array([0.1, 0.2], dtype=np.float32)}),
    )

    with pytest.raises(ValueError, match="cell_id 列がありません"):
        load_param_table("build_gba", "hanoi", 30, tmp_path)


def test_population_filled_flag_column_builds_the_expected_name() -> None:
    """フラグ列名は POP_FILLED_<接尾辞> の形式になる。"""
    assert population_filled_flag_column("WORLDPOP2020") == "POP_FILLED_WORLDPOP2020"
