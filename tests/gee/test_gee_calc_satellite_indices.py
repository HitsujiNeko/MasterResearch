"""gee_calc_satellite_indices.py（正規化差分指標の算出・出力の CLI）のテスト。

GEE への接続を伴わない範囲として、プロジェクト ID が無い場合に認証の前で止まることを確かめる。
"""

from __future__ import annotations

from pathlib import Path

import pytest

import src.gee.gee_calc_satellite_indices as indices
from tests.helpers import INVALID_GEE_PROJECT_IDS, forbid_authenticate_gee, write_gee_config_csv


@pytest.mark.parametrize("gee_project_id", INVALID_GEE_PROJECT_IDS)
def test_run_stops_before_authentication_without_project_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gee_project_id: str
) -> None:
    """設定 CSV のプロジェクト ID が空欄（NaN）・プレースホルダなら、認証の前に止まる。"""
    config_path = write_gee_config_csv(tmp_path / "config.csv", gee_project_id)
    forbid_authenticate_gee(monkeypatch, indices)

    with pytest.raises(ValueError, match="GEEプロジェクトID"):
        indices.run(config_path=config_path, output_csv_path=tmp_path / "out.csv")
    assert not (tmp_path / "out.csv").exists()
