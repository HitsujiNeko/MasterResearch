"""`tasks` のテスト。"""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from src.analysis.urban_params.tasks import (
    ParamTask,
    apply_column_suffix,
    build_param_tasks,
    validate_computed_columns,
)
from tests.analysis.conftest import (
    ANALYSIS_CRS,
    ANALYSIS_EPSG,
)


def _dummy_task(expected_columns: tuple[str, ...]) -> ParamTask:
    """列検証だけを試すためのタスクを作る。"""
    return ParamTask("dummy", lambda bbox, grid_spec: {}, expected_columns)


def test_validate_computed_columns_accepts_exact_match() -> None:
    """期待した列と一致すれば例外にならない。"""
    task = _dummy_task(("BUILD_COV", "BUILD_DEN"))

    validate_computed_columns(task, {"BUILD_DEN": np.zeros(1), "BUILD_COV": np.zeros(1)})


@pytest.mark.parametrize(
    ("actual_columns", "message"),
    [
        (("BUILD_COV",), "不足"),
        (("BUILD_COV", "BUILD_DEN", "BUILD_EXTRA"), "余分"),
    ],
)
def test_validate_computed_columns_reports_difference(
    actual_columns: tuple[str, ...], message: str
) -> None:
    """列が食い違う場合は不足・余分を示すValueErrorになる。"""
    task = _dummy_task(("BUILD_COV", "BUILD_DEN"))
    columns = {name: np.zeros(1) for name in actual_columns}

    with pytest.raises(ValueError, match=message):
        validate_computed_columns(task, columns)


def test_build_param_tasks_resolves_all_inputs_before_running(
    city_environment: dict[str, Any],
) -> None:
    """入力が解決できないパラメータセットがあれば、タスク組み立ての時点で失敗する。"""
    city_cfg = dict(city_environment["city_cfg"])
    city_cfg["layers"] = dict(city_cfg["layers"])
    city_cfg["layers"]["dc"] = {
        "path": "data/missing.gpkg",
        "layer": "data",
        "crs_epsg": ANALYSIS_EPSG,
    }

    with pytest.raises(FileNotFoundError):
        build_param_tasks(["build_gba", "build_dc"], city_cfg, ANALYSIS_CRS)


def test_build_param_tasks_rejects_non_polygon_mask_layer(
    city_environment: dict[str, Any],
) -> None:
    """面以外のジオメトリを持つレイヤを範囲レイヤに指定すると、タスク組み立てで失敗する。

    算出まで進めると全セル 0 のテーブルが黙って出力されるため、入力解決の段階で
    ``params/mask.py`` の ``validate_resource()`` が呼ばれることを確かめる。
    """
    city_cfg = dict(city_environment["city_cfg"])
    city_cfg["layers"] = dict(city_cfg["layers"])
    # 道路レイヤ（線）を測量GISの範囲として誤指定した状態を作る。
    city_cfg["layers"]["survey_extent"] = city_cfg["layers"]["open_roads"]

    with pytest.raises(ValueError, match="面ジオメトリ"):
        build_param_tasks(["mask_survey"], city_cfg, ANALYSIS_CRS)


def test_apply_column_suffix_renames_every_column() -> None:
    """接尾辞を指定すると、算出結果のすべての列名へ付与される。

    片方の列にしか付かないと、``POP_DEN`` だけが衝突を免れて ``POP_VALID_RATIO`` が
    衝突する、という半端な状態になる。
    """
    columns = {
        "POP_DEN": np.zeros((2, 2), dtype=np.float32),
        "POP_VALID_RATIO": np.ones((2, 2), dtype=np.float32),
    }

    renamed = apply_column_suffix(columns, "LANDSCAN2023")

    assert set(renamed) == {"POP_DEN_LANDSCAN2023", "POP_VALID_RATIO_LANDSCAN2023"}
    np.testing.assert_array_equal(
        renamed["POP_VALID_RATIO_LANDSCAN2023"], np.ones((2, 2), dtype=np.float32)
    )


def test_apply_column_suffix_keeps_columns_when_suffix_is_empty() -> None:
    """接尾辞を宣言しないパラメータセットでは列名を変えない。"""
    columns = {"ELEV_MEAN": np.zeros((2, 2), dtype=np.float32)}

    assert apply_column_suffix(columns, "") == columns


def test_build_param_tasks_validates_bands_before_computing(
    city_environment: dict[str, Any],
) -> None:
    """バンド番号の取り違えは、算出を始める前の入力解決の段階で警告する。

    ``compute()`` の中で確かめると、警告がスケールごとの進捗出力に紛れるうえ、
    最初のスケールを書き出したあとでしか誤りが分からない。他の入力検証と同じく
    まとめて先に報告することを、``build_param_tasks()`` の呼び出しだけで固定する
    （``compute()`` は一度も呼ばない）。
    """
    city_cfg = city_environment["city_cfg"]
    # 密度（band 2）ではなくカウント（band 1）を指す設定にする。
    city_cfg["rasters"]["worldpop2020"]["band"] = 1

    with pytest.warns(UserWarning, match="バンド番号の取り違え"):
        build_param_tasks(["pop_worldpop2020"], city_cfg, ANALYSIS_CRS)
