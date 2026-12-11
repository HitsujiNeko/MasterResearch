"""放射率の与え方を変えた LST の書き出し計画。"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from src.common.gee_landsat import (
    build_export_description,
)
from src.common.gee_scene_export import (
    build_native_grid_drive_folder,
)
from src.landsat.landsat_sensor import validate_sensor

DEFAULT_OUTPUT_ROOT = Path("data") / "output" / "lst_emissivity_sensitivity"


# ダウンロードした GeoTIFF の配置先（既存の data/satellite/lst/ を上書きしないよう分ける）
LOCAL_PLACEMENT_ROOT = Path("data") / "satellite" / "lst_emissivity_sensitivity"


DRIVE_FOLDER_PREFIX = "MasterResearch_Data_LST_emissivity"


OBSERVATION_DATETIME_FORMAT = "%Y-%m-%dT%H:%M:%S"


# 放射率の種類 -> `calculate_lst_smw` の use_ndvi。ndvi が分析に用いる LST の算出条件
EMISSIVITY_VARIANTS: dict[str, bool] = {"ndvi": True, "em0": False}


LST_FILE_PREFIX = "LST"


EMISSIVITY_FILE_PREFIX = "EMIS"


def parse_observation_datetime(observation_datetime_utc: str) -> dt.datetime:
    """観測日時の文字列を検証し、datetime に変換する。

    Args:
        observation_datetime_utc: UTC の観測日時（`YYYY-MM-DDTHH:MM:SS` 形式）。

    Returns:
        dt.datetime: タイムゾーンなしの datetime（UTC として扱う）。

    Raises:
        ValueError: 形式が `YYYY-MM-DDTHH:MM:SS` でない場合（ゼロ埋めの省略を含む）。
    """
    message = (
        f"観測日時は YYYY-MM-DDTHH:MM:SS 形式（UTC）で指定してください: {observation_datetime_utc}"
    )
    try:
        parsed = dt.datetime.strptime(observation_datetime_utc, OBSERVATION_DATETIME_FORMAT)
    except ValueError as error:
        raise ValueError(message) from error
    # strptime は月・日・時刻のゼロ埋めの省略（例: 2022-9-6）も受け付ける。そのまま通すと
    # フォルダ名（正規化後の日時）とファイル名（入力のまま）が食い違うため、正規形と照合する
    if parsed.strftime(OBSERVATION_DATETIME_FORMAT) != observation_datetime_utc:
        raise ValueError(message)
    return parsed


def build_observation_token(observation_datetime_utc: str) -> str:
    """観測日時から出力名に使う `YYYYMMDD_HHMMSS` を作る。

    Args:
        observation_datetime_utc: UTC の観測日時（`YYYY-MM-DDTHH:MM:SS` 形式）。

    Returns:
        str: `YYYYMMDD_HHMMSS` 形式の文字列。
    """
    return parse_observation_datetime(observation_datetime_utc).strftime("%Y%m%d_%H%M%S")


def build_variant_drive_folder(
    observation_datetime_utc: str, variant: str, native_grid: bool = False
) -> str:
    """放射率の種類ごとの Google Drive の出力先フォルダ名を作る。

    NDVI 版と EM0 版は同じファイル名で出力するため、フォルダで区別する。本来の格子で
    出力する場合も、既定の出力と同じファイル名になるためフォルダで区別する。

    Args:
        observation_datetime_utc: UTC の観測日時（`YYYY-MM-DDTHH:MM:SS` 形式）。
        variant: 放射率の種類（`EMISSIVITY_VARIANTS` のキー）。
        native_grid: 本来の格子で出力するか。

    Returns:
        str: Drive のフォルダ名。

    Raises:
        ValueError: 未定義の放射率の種類の場合。
    """
    validate_variant(variant)
    token = build_observation_token(observation_datetime_utc)
    folder_name = f"{DRIVE_FOLDER_PREFIX}_{variant}_{token}"
    if native_grid:
        return build_native_grid_drive_folder(folder_name)
    return folder_name


def validate_variant(variant: str) -> None:
    """放射率の種類が定義済みか確かめる。

    Args:
        variant: 放射率の種類。

    Raises:
        ValueError: `EMISSIVITY_VARIANTS` にない場合。
    """
    if variant not in EMISSIVITY_VARIANTS:
        raise ValueError(
            f"未定義の放射率の種類です: {variant}（定義済み: {', '.join(EMISSIVITY_VARIANTS)}）"
        )


def build_export_plan(
    observation_datetime_utc: str, sensor: str, native_grid: bool = False
) -> list[dict[str, Any]]:
    """放射率の種類ごとの出力先・ファイル名・ダウンロード後の配置先をまとめる。

    LST のファイル名は既存（`LST_Landsat8_YYYYMMDD_HHMMSSZ`）と同じ形式にし、
    配置先のディレクトリで放射率の種類を区別する。本来の格子で出力する場合も、
    配置先は既定と同じにする（旧版を退避したうえで置き換えるため）。

    Args:
        observation_datetime_utc: UTC の観測日時（`YYYY-MM-DDTHH:MM:SS` 形式）。
        sensor: センサ名（"L8" / "L9"）。
        native_grid: 本来の格子で出力するか（Drive のフォルダ名だけが変わる）。

    Returns:
        list[dict[str, Any]]: 放射率の種類ごとの辞書のリスト。各辞書は `variant`・
            `use_ndvi`・`drive_folder`・`lst_file_prefix`・`emissivity_file_prefix`・
            `local_lst_path`・`local_emissivity_path`（プロジェクト相対・`/` 区切り）を持つ。

    Raises:
        ValueError: 観測日時の形式が不正な場合、または未定義のセンサ名の場合。
    """
    validate_sensor(sensor)
    year = observation_datetime_utc[:4]
    lst_file_prefix = build_export_description(LST_FILE_PREFIX, observation_datetime_utc, sensor)
    emissivity_file_prefix = build_export_description(
        EMISSIVITY_FILE_PREFIX, observation_datetime_utc, sensor
    )
    plan: list[dict[str, Any]] = []
    for variant, use_ndvi in EMISSIVITY_VARIANTS.items():
        local_dir = LOCAL_PLACEMENT_ROOT / variant / year
        plan.append(
            {
                "variant": variant,
                "use_ndvi": use_ndvi,
                "drive_folder": build_variant_drive_folder(
                    observation_datetime_utc, variant, native_grid=native_grid
                ),
                "lst_file_prefix": lst_file_prefix,
                "emissivity_file_prefix": emissivity_file_prefix,
                "local_lst_path": (local_dir / f"{lst_file_prefix}.tif").as_posix(),
                "local_emissivity_path": (local_dir / f"{emissivity_file_prefix}.tif").as_posix(),
            }
        )
    return plan
