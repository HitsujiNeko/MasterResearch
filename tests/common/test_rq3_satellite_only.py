"""`rq3_satellite_only` のテスト。"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from src.common.analysis_dataset import (
    ANALYSIS_AREA_ROI,
    ANALYSIS_AREA_SURVEY,
    DEFAULT_REQUIRED_MASK_COLUMNS,
    IN_ANALYSIS_AREA_COLUMN,
    IN_ANALYSIS_AREA_SURVEY_COLUMN,
)
from src.common.rq3_satellite_only import (
    FEATURE_COLUMNS,
    load_scenario_dataset,
    resolve_output_stem,
    resolve_required_mask_columns,
)
from tests.helpers_rq3_satellite_only import _quality_dataframe


class TestResolveOutputStem:
    """resolve_output_stem のテスト。"""

    def test_uses_dataset_filename_stem(self) -> None:
        """データセットファイル名（拡張子を除く）を出力接頭辞として使う。"""
        path = Path("data/output/datasets/dataset_satellite_only_20230707_032305_hanoi_30m.gpkg")

        assert resolve_output_stem(path) == "dataset_satellite_only_20230707_032305_hanoi_30m"


class TestResolveRequiredMaskColumns:
    """resolve_required_mask_columns のテスト（有効母集団の品質列の組み立て）。"""

    def test_roi_requires_only_default_mask_columns(self) -> None:
        """ROI 全域では既定の品質列（IN_ANALYSIS_AREA）だけを要求する。"""
        assert resolve_required_mask_columns(ANALYSIS_AREA_ROI) == DEFAULT_REQUIRED_MASK_COLUMNS

    def test_survey_appends_survey_flag_after_default(self) -> None:
        """測量GIS範囲では、既定の品質列の後ろに測量GISフラグを加える。"""
        assert resolve_required_mask_columns(ANALYSIS_AREA_SURVEY) == (
            *DEFAULT_REQUIRED_MASK_COLUMNS,
            IN_ANALYSIS_AREA_SURVEY_COLUMN,
        )


class TestLoadScenarioDataset:
    """load_scenario_dataset のテスト（読込列と分析対象範囲の品質列の検査）。

    読込関数は「指定された列のうち存在する列だけを返す」偽物へ差し替える
    （`TestMainAnalysisArea` と同じ方針）。
    """

    def _install_loader(
        self, monkeypatch: pytest.MonkeyPatch, dataframe: pd.DataFrame
    ) -> dict[str, list[str]]:
        """列選択を模した読込関数へ差し替え、要求された列を控える。"""
        captured: dict[str, list[str]] = {}

        def fake_loader(dataset_path: Path, columns: list[str] | None = None) -> pd.DataFrame:
            captured["columns"] = list(columns or [])
            available = [column for column in captured["columns"] if column in dataframe.columns]
            return dataframe[available].copy()

        monkeypatch.setattr("src.common.rq3_satellite_only.load_analysis_dataset", fake_loader)
        return captured

    def test_reads_columns_needed_for_valid_population(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """有効母集団の判定と分析に使う列を要求し、測量GISフラグはROIでは読まない。"""
        dataframe = _quality_dataframe(n=5)
        dataframe["lon"] = 0.0
        dataframe["lat"] = 0.0
        captured = self._install_loader(monkeypatch, dataframe)

        loaded = load_scenario_dataset(Path("dummy.gpkg"), ANALYSIS_AREA_ROI)

        assert {"cell_id", *FEATURE_COLUMNS, "LST", "LST_VALID_RATIO"}.issubset(loaded.columns)
        assert IN_ANALYSIS_AREA_COLUMN in captured["columns"]
        assert IN_ANALYSIS_AREA_SURVEY_COLUMN not in captured["columns"]

    def test_survey_without_flag_column_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """測量GIS範囲を指定し、データセットにフラグ列が無ければ停止する。"""
        self._install_loader(monkeypatch, _quality_dataframe(n=5))

        with pytest.raises(ValueError, match="mask_survey"):
            load_scenario_dataset(Path("dummy.gpkg"), ANALYSIS_AREA_SURVEY)
