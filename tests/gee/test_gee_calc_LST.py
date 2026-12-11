"""gee_calc_LST.py（LST の算出・出力の CLI）のテスト。

GEE への接続を伴わない範囲として、プロジェクト ID が無い場合に認証の前で止まることを確かめる。
"""

from __future__ import annotations

from pathlib import Path

import pytest

import src.gee.gee_calc_LST as calc_lst
from tests.helpers import INVALID_GEE_PROJECT_IDS, forbid_authenticate_gee, write_gee_config_csv


@pytest.mark.parametrize("gee_project_id", INVALID_GEE_PROJECT_IDS)
def test_main_stops_before_authentication_without_project_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gee_project_id: str
) -> None:
    """設定 CSV のプロジェクト ID が空欄（NaN）・プレースホルダなら、認証の前に止まる。"""
    # main は設定 CSV を作業ディレクトリ基準の固定パスで読むため、同じ表記で置く
    monkeypatch.chdir(tmp_path)
    write_gee_config_csv(Path(r"data\input\gee_calc_LST_info.csv"), gee_project_id)
    forbid_authenticate_gee(monkeypatch, calc_lst)

    with pytest.raises(ValueError, match="GEEプロジェクトID"):
        calc_lst.main()
