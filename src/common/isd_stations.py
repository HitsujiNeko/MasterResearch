"""ハノイの ISD 気象観測点と、観測値の出力先の規則。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from src.common.config import PROJECT_ROOT

DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "data" / "input" / "air_temperature" / "isd"


@dataclass(frozen=True)
class IsdStation:
    """ISD の観測所の識別子と位置。

    Attributes:
        station_id: Access Data Service で指定する番号（USAF 6桁＋WBAN 5桁）。
        name: isd-history.csv の観測所名。
        latitude: 緯度（WGS84）。
        longitude: 経度（WGS84）。
    """

    station_id: str
    name: str
    latitude: float
    longitude: float


# isd-history.csv（2026-10-29 取得）の値を転記した（小数第3位まで）。毎時値の CSV の座標は
# NOIBAI INTL が 21.221192, 105.807178（転記値との差は約30m）、HA DONG が 20.9666666, 105.7666666
# （1分単位の丸めで、測器の位置の不確かさは約 ±900m）である
HANOI_ISD_STATIONS: tuple[IsdStation, ...] = (
    IsdStation(station_id="48820099999", name="NOIBAI INTL", latitude=21.221, longitude=105.807),
    IsdStation(station_id="48825099999", name="HA DONG", latitude=20.967, longitude=105.767),
)


# 採用観測（observation_selection.md 5章）の衛星通過時刻（UTC）
ADOPTED_OBSERVATION_DATETIMES: tuple[str, ...] = (
    "2022-09-06T03:23:58",
    "2023-07-07T03:23:05",
    "2024-11-30T03:23:36",
)


def build_output_path(output_dir: Path, station_id: str, target_date: date) -> Path:
    """保存先のファイルパス（`{観測所番号}_{YYYYMMDD}.csv`）を返す。

    Args:
        output_dir: 保存先ディレクトリ。
        station_id: 観測所の番号。
        target_date: 取得した日付（UTC）。

    Returns:
        保存先のパス。
    """
    return output_dir / f"{station_id}_{target_date:%Y%m%d}.csv"
