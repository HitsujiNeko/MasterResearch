"""`lst_emissivity_plan` のテスト。"""

from __future__ import annotations

import pytest

from src.common import lst_emissivity_plan


def test_parse_observation_datetime_rejects_invalid_format() -> None:
    """秒まで含む ISO 形式以外は受け付けない（観測を 1 つに特定できないため）。"""
    with pytest.raises(ValueError, match="YYYY-MM-DDTHH:MM:SS"):
        lst_emissivity_plan.parse_observation_datetime("2022-09-06 03:23")


@pytest.mark.parametrize("text", ["2022-9-6T03:23:58", "2022-09-06T3:23:58"])
def test_parse_observation_datetime_rejects_missing_zero_padding(text: str) -> None:
    """ゼロ埋めを省略した日時は拒否する（フォルダ名とファイル名が食い違うため）。"""
    with pytest.raises(ValueError, match="YYYY-MM-DDTHH:MM:SS"):
        lst_emissivity_plan.parse_observation_datetime(text)


def test_build_observation_token() -> None:
    """出力名用の `YYYYMMDD_HHMMSS` を作る。"""
    assert lst_emissivity_plan.build_observation_token("2022-09-06T03:23:58") == "20220906_032358"


def test_build_variant_drive_folder_separates_variants() -> None:
    """同じファイル名で出力するため、放射率ごとにフォルダ名が異なる。"""
    ndvi_folder = lst_emissivity_plan.build_variant_drive_folder("2022-09-06T03:23:58", "ndvi")
    em0_folder = lst_emissivity_plan.build_variant_drive_folder("2022-09-06T03:23:58", "em0")

    assert ndvi_folder == "MasterResearch_Data_LST_emissivity_ndvi_20220906_032358"
    assert em0_folder == "MasterResearch_Data_LST_emissivity_em0_20220906_032358"


def test_build_variant_drive_folder_rejects_unknown_variant() -> None:
    """未定義の放射率の種類はエラーにする。"""
    with pytest.raises(ValueError, match="未定義の放射率"):
        lst_emissivity_plan.build_variant_drive_folder("2022-09-06T03:23:58", "aster")


def test_build_export_plan_keeps_existing_file_name_format() -> None:
    """LST のファイル名は既存と同じ形式で、配置先は既存の data/satellite/lst/ と分ける。"""
    plan = lst_emissivity_plan.build_export_plan("2022-09-06T03:23:58", "L8")

    assert [entry["variant"] for entry in plan] == ["ndvi", "em0"]
    assert [entry["use_ndvi"] for entry in plan] == [True, False]
    assert {entry["lst_file_prefix"] for entry in plan} == {"LST_Landsat8_20220906_032358Z"}
    assert {entry["emissivity_file_prefix"] for entry in plan} == {"EMIS_Landsat8_20220906_032358Z"}
    assert plan[0]["local_lst_path"] == (
        "data/satellite/lst_emissivity_sensitivity/ndvi/2022/LST_Landsat8_20220906_032358Z.tif"
    )
    assert plan[1]["local_emissivity_path"] == (
        "data/satellite/lst_emissivity_sensitivity/em0/2022/EMIS_Landsat8_20220906_032358Z.tif"
    )
    assert all(not entry["local_lst_path"].startswith("data/satellite/lst/") for entry in plan)


def test_build_export_plan_uses_sensor_label() -> None:
    """Landsat 9 の観測ではファイル名のセンサ表記が Landsat9 になる。"""
    plan = lst_emissivity_plan.build_export_plan("2023-07-07T03:23:05", "L9")

    assert plan[0]["lst_file_prefix"] == "LST_Landsat9_20230707_032305Z"


def test_build_export_plan_rejects_unknown_sensor() -> None:
    """未定義のセンサは GEE に接続する前にエラーにする。"""
    with pytest.raises(ValueError):
        lst_emissivity_plan.build_export_plan("2022-09-06T03:23:58", "L7")


def test_build_export_plan_separates_drive_folder_for_native_grid() -> None:
    """本来の格子では Drive のフォルダ名だけを分け、配置先は既定と同じにする。"""
    default_plan = lst_emissivity_plan.build_export_plan("2022-09-06T03:23:58", "L8")
    native_plan = lst_emissivity_plan.build_export_plan(
        "2022-09-06T03:23:58", "L8", native_grid=True
    )

    assert [entry["drive_folder"] for entry in native_plan] == [
        "MasterResearch_Data_LST_emissivity_ndvi_20220906_032358_native_grid",
        "MasterResearch_Data_LST_emissivity_em0_20220906_032358_native_grid",
    ]
    for default_entry, native_entry in zip(default_plan, native_plan, strict=True):
        assert native_entry["local_lst_path"] == default_entry["local_lst_path"]
        assert native_entry["local_emissivity_path"] == default_entry["local_emissivity_path"]
