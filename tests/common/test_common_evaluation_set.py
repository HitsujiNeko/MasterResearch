"""src/common/common_evaluation_set.py のテスト。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from src.analysis import analysis_rq3_limited as limited
from src.analysis import analysis_rq3_satellite_only as satellite_only
from src.analysis.build_common_evaluation_set import build_configuration_names
from src.common.analysis_dataset import IN_ANALYSIS_AREA_SURVEY_COLUMN
from src.common.common_evaluation_set import (
    ANALYSIS_SCRIPT_WATCH_PATHS,
    SATELLITE_ONLY_CONFIGURATION,
    build_configuration_populations,
    draw_evaluation_cells,
    intersect_cell_ids,
    resolve_default_output_dir,
)
from src.common.config import PROJECT_ROOT
from src.common.evaluation_cells import BLOCK_ID_COLUMN, CELL_ID_COLUMN, FOLD_COLUMN
from tests.helpers_common_evaluation_set import (
    CELL_IDS,
    N_CELLS,
    _limited_dataframe,
    _satellite_only_dataframe,
)


class TestPaths:
    """出力先・観測日時の検査のテスト。"""

    def test_default_output_dir_uses_observation(self) -> None:
        """出力先は観測日時（日付_時刻）のディレクトリになる。"""
        path = resolve_default_output_dir(Path("dataset_satellite_only_20220906_032358_x_30m.gpkg"))

        assert path.parts[-2:] == ("common_evaluation", "20220906_032358")

    def test_default_output_dir_appends_area_except_roi(self) -> None:
        """範囲が roi なら従来どおり、survey なら `_area_survey` を付ける。"""
        dataset = Path("dataset_satellite_only_masksurvey_20220906_032358_hanoi_30m.gpkg")

        assert resolve_default_output_dir(dataset, "roi").name == "20220906_032358"
        assert resolve_default_output_dir(dataset, "survey").name == "20220906_032358_area_survey"


class TestBuildConfigurationPopulations:
    """build_configuration_populations のテスト（各スクリプトの有効条件の利用）。"""

    def test_each_configuration_uses_its_own_conditions(self) -> None:
        """Satellite Only は分光指数の欠測、Limited は人口ソースの品質列で母集団が変わる。"""
        satellite = _satellite_only_dataframe()
        limited_dataframe = _limited_dataframe(satellite)
        satellite.loc[0, "NDWI"] = np.nan
        limited_dataframe.loc[1, "VALID_POP_LANDSCAN2020_MASK"] = 0
        limited_dataframe.loc[2, "LULC_TREE_COV"] = np.nan

        populations = build_configuration_populations(satellite, limited_dataframe, 0.5)

        cell_sets = {
            name: set(population[CELL_ID_COLUMN]) for name, population in populations.items()
        }
        assert list(populations) == build_configuration_names()
        assert CELL_IDS[0] not in cell_sets["satellite_only"]
        assert CELL_IDS[0] in cell_sets["limited_worldpop2020"]
        assert CELL_IDS[1] not in cell_sets["limited_landscan2020"]
        assert CELL_IDS[1] in cell_sets["limited_worldpop2020"]
        assert all(
            CELL_IDS[2] not in cell_sets[name] for name in cell_sets if name.startswith("limited")
        )
        assert CELL_IDS[2] in cell_sets["satellite_only"]

    def test_survey_area_applies_to_every_configuration(self) -> None:
        """survey では測量GIS範囲外のセルが全構成から外れ、roi ではその列を見ない。"""
        satellite = _satellite_only_dataframe()
        limited_dataframe = _limited_dataframe(satellite)
        satellite[IN_ANALYSIS_AREA_SURVEY_COLUMN] = 1
        limited_dataframe[IN_ANALYSIS_AREA_SURVEY_COLUMN] = 1
        satellite.loc[3, IN_ANALYSIS_AREA_SURVEY_COLUMN] = 0
        limited_dataframe.loc[3, IN_ANALYSIS_AREA_SURVEY_COLUMN] = 0

        survey = build_configuration_populations(satellite, limited_dataframe, 0.5, "survey")
        roi = build_configuration_populations(satellite, limited_dataframe, 0.5)

        for name in build_configuration_names():
            assert CELL_IDS[3] not in set(survey[name][CELL_ID_COLUMN]), name
            assert len(survey[name]) == N_CELLS - 1, name
            assert len(roi[name]) == N_CELLS, name

    def test_satellite_only_gets_land_cover_from_limited(self) -> None:
        """Satellite Only の母集団にも Limited の建物被覆・水域被覆が付く。"""
        satellite = _satellite_only_dataframe()
        limited_dataframe = _limited_dataframe(satellite)

        populations = build_configuration_populations(satellite, limited_dataframe, 0.5)
        satellite_population = populations[SATELLITE_ONLY_CONFIGURATION]

        np.testing.assert_allclose(
            satellite_population["LULC_WATER_COV"], limited_dataframe["LULC_WATER_COV"]
        )

    def test_limited_population_reflects_building_height_zero_fill(self) -> None:
        """建物が無いセルの高さ欠測は0補完で残る（Limited の関数をそのまま使う証拠）。"""
        satellite = _satellite_only_dataframe()
        limited_dataframe = _limited_dataframe(satellite)
        limited_dataframe.loc[3, ["BUILD_COV", "BUILD_DEN"]] = 0.0
        limited_dataframe.loc[3, ["BUILD_H_MEAN", "BUILD_H_MAX"]] = np.nan

        populations = build_configuration_populations(satellite, limited_dataframe, 0.5)

        assert CELL_IDS[3] in set(populations["limited_worldpop2020"][CELL_ID_COLUMN])


class TestCommonCells:
    """intersect_cell_ids・compare_common_values のテスト。"""

    def test_intersection_is_sorted_and_common_to_all(self) -> None:
        """全構成に共通する cell_id だけを昇順で返す。"""
        populations = {
            "a": pd.DataFrame({CELL_ID_COLUMN: [5, 3, 1, 9]}),
            "b": pd.DataFrame({CELL_ID_COLUMN: [9, 1, 3]}),
            "c": pd.DataFrame({CELL_ID_COLUMN: [3, 9, 7]}),
        }

        np.testing.assert_array_equal(intersect_cell_ids(populations), [3, 9])


class TestDrawEvaluationCells:
    """draw_evaluation_cells のテスト（標本抽出と fold 割り当て）。"""

    def test_folds_cover_every_row_and_follow_blocks(self) -> None:
        """全行に fold が付き、同じブロックのセルは同じ fold に入る。"""
        cells, summary = draw_evaluation_cells(CELL_IDS, 200, 42, 2_700, 30, 5)

        assert len(cells) == 200
        assert set(cells[FOLD_COLUMN]) == {1, 2, 3, 4, 5}
        assert cells.groupby(BLOCK_ID_COLUMN)[FOLD_COLUMN].nunique().max() == 1
        assert sum(summary["fold_sizes"].values()) == 200
        assert summary["n_blocks"] == cells[BLOCK_ID_COLUMN].nunique()

    def test_does_not_depend_on_input_order(self) -> None:
        """共通集合の並び順が違っても、同じシードなら同じ標本・同じ fold になる。"""
        shuffled = np.random.default_rng(seed=0).permutation(CELL_IDS)

        expected, _ = draw_evaluation_cells(CELL_IDS, 200, 42, 2_700, 30, 5)
        actual, _ = draw_evaluation_cells(shuffled, 200, 42, 2_700, 30, 5)

        pd.testing.assert_frame_equal(actual, expected)

    def test_seed_changes_the_sample(self) -> None:
        """シードを変えると標本が変わる。"""
        first, _ = draw_evaluation_cells(CELL_IDS, 200, 42, 2_700, 30, 5)
        second, _ = draw_evaluation_cells(CELL_IDS, 200, 43, 2_700, 30, 5)

        assert list(first[CELL_ID_COLUMN]) != list(second[CELL_ID_COLUMN])


def test_analysis_script_watch_paths_point_to_both_analysis_scripts() -> None:
    """来歴で監視する両分析スクリプトのパスは、実在するモジュールのファイルを指す。

    ファイル名の変更に追従し忘れると、監視が空振りして陳腐化を検出できなくなるため。
    """
    expected = {
        Path(module.__file__).resolve().relative_to(PROJECT_ROOT).as_posix()
        for module in (satellite_only, limited)
    }

    assert set(ANALYSIS_SCRIPT_WATCH_PATHS) == expected
