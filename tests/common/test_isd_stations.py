"""`isd_stations` のテスト。"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from src.common import isd_stations


class TestBuildOutputPath:
    """保存先のファイル名。"""

    def test_name_has_station_and_date(self, tmp_path: Path) -> None:
        """`{観測所番号}_{YYYYMMDD}.csv` になる。"""
        path = isd_stations.build_output_path(tmp_path, "48825099999", date(2023, 7, 7))
        assert path == tmp_path / "48825099999_20230707.csv"
