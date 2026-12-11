"""src/analysis/build_common_evaluation_set.py（共通評価セル集合の生成）のテスト。

有効条件そのものと共通集合の求め方・抽出は tests/common/（`test_rq3_*.py`・
`test_common_evaluation_set.py`）で検証するため、ここでは引数の解釈・値の一致検査・
脱落セルの集計・保存までの結線を対象とする。
データセットの読込は、列選択を模した偽物へ差し替える。
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.analysis import analysis_rq3_limited as limited
from src.analysis import analysis_rq3_satellite_only as satellite_only
from src.analysis.build_common_evaluation_set import (
    BLOCK_DROPOUT_RATIO_THRESHOLD,
    build_configuration_names,
    classify_water_cover,
    compare_common_values,
    main,
    parse_arguments,
    require_consistent_values,
    summarize_block_concentration,
    summarize_dropout,
    validate_same_observation,
)
from src.analysis.urban_params.canonical_grid import make_cell_id
from src.common import rq3_defaults, rq3_limited, rq3_satellite_only
from src.common.analysis_dataset import (
    IN_ANALYSIS_AREA_SURVEY_COLUMN,
)
from src.common.common_evaluation_set import (
    ANALYSIS_SCRIPT_WATCH_PATHS,
)
from src.common.evaluation_cells import (
    CELL_ID_COLUMN,
    load_evaluation_set,
)
from tests.helpers_common_evaluation_set import (
    CELL_IDS,
    N_CELLS,
    _limited_dataframe,
    _satellite_only_dataframe,
)


class TestDefaults:
    """既定値のテスト（分析スクリプトの既定値をそのまま使うこと）。"""

    def test_satellite_only_and_limited_share_defaults(self) -> None:
        """既定値は Satellite Only から読むため、Limited の既定値と一致している必要がある。"""
        satellite_defaults = satellite_only.parse_arguments([])
        limited_defaults = limited.parse_arguments([])

        for name in (
            "lst_valid_ratio_threshold",
            "sample_size",
            "random_state",
            "block_size_m",
            "cv_splits",
            "scale",
        ):
            assert getattr(satellite_defaults, name) == getattr(limited_defaults, name), name

    def test_defaults_follow_analysis_scripts(self) -> None:
        """引数の既定値・データセットは分析スクリプトの既定と同じになる。"""
        args = parse_arguments([])

        assert args.satellite_only_dataset == rq3_satellite_only.DEFAULT_DATASET_PATH
        assert args.limited_dataset == rq3_limited.DEFAULT_DATASET_PATH
        assert args.block_size_m == rq3_defaults.DEFAULT_BLOCK_SIZE_M
        assert args.analysis_area == "roi"
        assert args.output_dir.name == "20220906_032358"

    def test_survey_area_gets_its_own_default_output_dir(self) -> None:
        """survey を指定すると、既定の出力先の末尾に範囲が付く（ROI の出力を上書きしない）。"""
        args = parse_arguments(["--analysis-area", "survey"])

        assert args.analysis_area == "survey"
        assert args.output_dir.name == "20220906_032358_area_survey"

    def test_rejects_unknown_analysis_area(self) -> None:
        """対応外の範囲は引数の解析で止める。"""
        with pytest.raises(SystemExit):
            parse_arguments(["--analysis-area", "city"])

    def test_configuration_names(self) -> None:
        """構成は Satellite Only と Limited の人口3版の4つ。"""
        assert build_configuration_names() == [
            "satellite_only",
            "limited_worldpop2020",
            "limited_landscan2020",
            "limited_landscan2023",
        ]


class TestPaths:
    """出力先・観測日時の検査のテスト。"""

    def test_rejects_different_observations(self) -> None:
        """2つのデータセットの観測日時が違えば停止する。"""
        with pytest.raises(ValueError, match="観測日時"):
            validate_same_observation(
                Path("dataset_satellite_only_20220906_032358_hanoi_30m.gpkg"),
                Path("dataset_limited_20230707_032305_hanoi_30m.gpkg"),
            )

    def test_accepts_same_observation(self) -> None:
        """観測日時が同じなら通す。"""
        validate_same_observation(
            Path("dataset_satellite_only_20220906_032358_hanoi_30m.gpkg"),
            Path("dataset_limited_20220906_032358_hanoi_30m.gpkg"),
        )


class TestCommonCells:
    """intersect_cell_ids・compare_common_values のテスト。"""

    def test_value_mismatch_is_counted_and_stops(self) -> None:
        """共通セル上で値が1件でも違えば数え、停止する。丸め程度の差は一致とみなす。"""
        left = pd.DataFrame(
            {CELL_ID_COLUMN: [1, 2, 3], "LST": [30.0, 31.0, 32.0], "NDVI": 0.1, "NDBI": 0.2}
        )
        right = left.copy()
        right.loc[0, "LST"] = 30.0 + 1e-9
        right.loc[2, "NDVI"] = 0.15

        consistency = compare_common_values(left, right, np.array([1, 2, 3]))

        assert consistency["mismatch_counts"] == {"LST": 0, "NDVI": 1, "NDBI": 0}
        with pytest.raises(ValueError, match="一致しません"):
            require_consistent_values(consistency)

    def test_value_consistency_compares_only_common_cells(self) -> None:
        """共通集合の外のセルの値の違いは数えない。"""
        left = pd.DataFrame({CELL_ID_COLUMN: [1, 2], "LST": [30.0, 31.0], "NDVI": 0.1, "NDBI": 0.2})
        right = left.copy()
        right.loc[1, "LST"] = 99.0

        consistency = compare_common_values(left, right, np.array([1]))

        assert consistency["mismatch_counts"]["LST"] == 0
        require_consistent_values(consistency)


class TestDropoutSummary:
    """脱落セルの集計のテスト。"""

    def test_water_cover_classes_follow_results_document_bins(self) -> None:
        """水域被覆の階級は「なし（0）・わずか・部分・優勢・水域優位・欠測」に分かれる。"""
        values = pd.Series([0.0, 0.05, 0.1, 0.49, 0.5, 0.89, 0.9, 1.0, np.nan])

        assert classify_water_cover(values) == {
            "none": 1,
            "slight": 1,
            "partial": 2,
            "dominant": 2,
            "water": 2,
            "missing": 1,
        }

    def test_block_concentration_counts_blocks_over_threshold(self) -> None:
        """脱落率がブロック単位で50%を超えるブロックを数える（50%ちょうどは含めない）。"""
        # ブロック0: 4セル中3セル脱落（75%）、ブロック1: 4セル中2セル脱落（50%）、
        # ブロック2: 脱落なし。1ブロック＝90セル幅のため、列を90セルずつずらす。
        columns = np.array([0, 1, 2, 3, 90, 91, 92, 93, 180, 181])
        cell_ids = make_cell_id(np.zeros(len(columns), dtype=np.int64), columns)
        dropped = np.array([1, 1, 1, 0, 1, 1, 0, 0, 0, 0], dtype=bool)

        result = summarize_block_concentration(cell_ids, dropped, 2_700, 30)

        assert BLOCK_DROPOUT_RATIO_THRESHOLD == 0.5
        assert result == {"n_blocks": 3, "blocks_with_dropout": 2, "blocks_over_50pct": 1}

    def test_summarize_dropout_reports_dropped_cells_only(self) -> None:
        """共通集合から外れたセルだけを集計し、件数と割合を記録する。"""
        population = pd.DataFrame(
            {
                CELL_ID_COLUMN: CELL_IDS[:4],
                "LST": [30.0, 32.0, 35.0, 36.0],
                "NDVI": [0.5, 0.3, 0.2, 0.1],
                "NDBI": 0.0,
                "BUILD_COV": [0.0, 0.0, 0.4, 0.5],
                "LULC_WATER_COV": [1.0, np.nan, 0.0, 0.0],
            }
        )

        result = summarize_dropout(population, CELL_IDS[2:4], 2_700, 30)

        assert result["population_size"] == 4
        assert result["dropped_count"] == 2
        assert result["dropped_ratio"] == 0.5
        assert result["dropped"]["lst_mean_c"] == pytest.approx(31.0)
        assert result["dropped"]["means"]["LULC_WATER_COV"] == pytest.approx(1.0)
        assert result["dropped"]["missing_counts"]["LULC_WATER_COV"] == 1


class TestMain:
    """main() の結線のテスト（読込を偽物へ差し替え、保存物を検証する）。"""

    def _install_loaders(
        self, monkeypatch: pytest.MonkeyPatch, satellite: pd.DataFrame, limited_df: pd.DataFrame
    ) -> None:
        """両スクリプトの読込関数を、列選択を模した偽物へ差し替える。"""

        def _fake(source: pd.DataFrame):
            def loader(dataset_path: Path, columns: list[str] | None = None) -> pd.DataFrame:
                available = [column for column in columns or [] if column in source.columns]
                return source[available].copy()

            return loader

        monkeypatch.setattr("src.common.rq3_satellite_only.load_analysis_dataset", _fake(satellite))
        monkeypatch.setattr("src.common.rq3_limited.load_analysis_dataset", _fake(limited_df))

    def _argv(self, tmp_path: Path, *extra: str) -> list[str]:
        """ダミーのデータセットファイルを置き、main() の引数を組み立てる。"""
        satellite_path = tmp_path / "dataset_satellite_only_20220906_032358_hanoi_30m.gpkg"
        limited_path = tmp_path / "dataset_limited_20220906_032358_hanoi_30m.gpkg"
        satellite_path.write_bytes(b"satellite")
        limited_path.write_bytes(b"limited")
        return [
            "--satellite-only-dataset",
            str(satellite_path),
            "--limited-dataset",
            str(limited_path),
            "--output-dir",
            str(tmp_path / "out"),
            "--sample-size",
            "200",
            *extra,
        ]

    def test_saves_cells_within_every_population_and_metadata(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """評価セルは全構成の有効母集団に含まれ、メタデータに母数と脱落の集計が残る。"""
        satellite = _satellite_only_dataframe()
        limited_df = _limited_dataframe(satellite)
        satellite.loc[0, "NDVI"] = np.nan  # Satellite Only だけで落ちる
        limited_df.loc[1, "VALID_POP_LANDSCAN2023_MASK"] = 0  # LandScan2023 だけで落ちる
        self._install_loaders(monkeypatch, satellite, limited_df)

        main(self._argv(tmp_path))

        evaluation_set = load_evaluation_set(tmp_path / "out" / "evaluation_cells_seed42.csv")
        metadata = evaluation_set.metadata
        assert len(evaluation_set.cells) == 200
        assert not set(evaluation_set.cells[CELL_ID_COLUMN]) & {CELL_IDS[0], CELL_IDS[1]}
        assert metadata["common_size"] == N_CELLS - 2
        assert metadata["configurations"]["satellite_only"]["population_size"] == N_CELLS - 1
        assert metadata["configurations"]["limited_landscan2023"]["population_size"] == N_CELLS - 1
        assert metadata["dropout"]["limited_worldpop2020"]["dropped_count"] == 2
        assert metadata["dropout"]["satellite_only"]["dropped_count"] == 1
        assert metadata["value_consistency"]["mismatch_counts"] == {"LST": 0, "NDVI": 0, "NDBI": 0}
        assert metadata["provenance"]["inputs"][0]["path"].endswith(
            "dataset_satellite_only_20220906_032358_hanoi_30m.gpkg"
        )
        # 有効母集団の定義を持つ両分析スクリプトも来歴で監視し、ハッシュを記録する
        code = metadata["provenance"]["code"]
        assert set(ANALYSIS_SCRIPT_WATCH_PATHS) <= set(code["watch_paths"])
        assert set(ANALYSIS_SCRIPT_WATCH_PATHS) <= {entry["path"] for entry in code["files"]}
        assert metadata["analysis_area"] == "roi"
        assert all(
            IN_ANALYSIS_AREA_SURVEY_COLUMN not in configuration["required_mask_columns"]
            for configuration in metadata["configurations"].values()
        )
        json.dumps(metadata, allow_nan=False)

    def test_survey_area_is_recorded_in_metadata(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """survey では測量GIS範囲内のセルだけを抽出し、範囲と品質列をメタデータに残す。"""
        satellite = _satellite_only_dataframe()
        limited_df = _limited_dataframe(satellite)
        outside = np.arange(N_CELLS) >= 250  # 測量GIS範囲外の50セル
        satellite[IN_ANALYSIS_AREA_SURVEY_COLUMN] = np.where(outside, 0, 1)
        limited_df[IN_ANALYSIS_AREA_SURVEY_COLUMN] = np.where(outside, 0, 1)
        self._install_loaders(monkeypatch, satellite, limited_df)

        main(self._argv(tmp_path, "--analysis-area", "survey"))

        evaluation_set = load_evaluation_set(tmp_path / "out" / "evaluation_cells_seed42.csv")
        metadata = evaluation_set.metadata
        assert metadata["analysis_area"] == "survey"
        assert metadata["common_size"] == 250
        assert not set(evaluation_set.cells[CELL_ID_COLUMN]) & set(CELL_IDS[outside])
        for name, configuration in metadata["configurations"].items():
            assert IN_ANALYSIS_AREA_SURVEY_COLUMN in configuration["required_mask_columns"], name
            assert configuration["population_size"] == 250, name

    def test_survey_area_requires_survey_mask_column(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """mask_survey を結合していないデータセットで survey を指定すると停止する。"""
        satellite = _satellite_only_dataframe()
        self._install_loaders(monkeypatch, satellite, _limited_dataframe(satellite))

        with pytest.raises(ValueError, match=IN_ANALYSIS_AREA_SURVEY_COLUMN):
            main(self._argv(tmp_path, "--analysis-area", "survey"))
        assert not (tmp_path / "out").exists()

    def test_stops_when_values_differ_between_datasets(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """2つのデータセットで共通セルの LST が違えば、何も保存せずに停止する。"""
        satellite = _satellite_only_dataframe()
        limited_df = _limited_dataframe(satellite)
        limited_df.loc[5, "LST"] += 0.5
        self._install_loaders(monkeypatch, satellite, limited_df)

        with pytest.raises(ValueError, match="一致しません"):
            main(self._argv(tmp_path))
        assert not (tmp_path / "out").exists()
