"""gee_calc_LST.py（エクスポート名のセンサ別生成・雲マスクの QA ビット・ROI 読み込み）のテスト。

GEE への接続を伴わない範囲のみを対象とする。`cloud_mask` は、1 画素の QA_PIXEL 値を
持つ偽の `ee.Image` に適用し、残すか除外するかの判定を確認する。ROI の読み込みは
`ee.Geometry` を差し替え、GEE へ渡す GeoJSON を確認する。
"""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import pytest
from shapely.geometry import box, shape

import src.gee.gee_calc_LST as calc_lst
from tests.helpers import INVALID_GEE_PROJECT_IDS, forbid_authenticate_gee, write_gee_config_csv


def test_load_roi_from_shapefile_unions_multiple_features(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """複数地物の ROI は、重なりをまとめた 1 つのジオメトリとして GEE へ渡す。"""
    shapefile_path = tmp_path / "roi.shp"
    gpd.GeoDataFrame(
        geometry=[box(105.0, 21.0, 105.2, 21.1), box(105.1, 21.0, 105.3, 21.1)],
        crs="EPSG:4326",
    ).to_file(shapefile_path)
    monkeypatch.setattr(calc_lst.ee, "Geometry", lambda geojson: geojson)

    geojson = calc_lst.load_roi_from_shapefile(str(shapefile_path))

    roi = shape(geojson)
    assert roi.geom_type == "Polygon"
    assert roi.symmetric_difference(box(105.0, 21.0, 105.3, 21.1)).area == pytest.approx(0.0)


@pytest.mark.parametrize(
    ("prefix", "sensor", "expected"),
    [
        ("LST", "L8", "LST_Landsat8_20230707_032329Z"),
        ("LST", "L9", "LST_Landsat9_20230707_032329Z"),
        ("INDICES", "L8", "INDICES_Landsat8_20230707_032329Z"),
        ("INDICES", "L9", "INDICES_Landsat9_20230707_032329Z"),
    ],
)
def test_build_export_description_by_sensor(prefix: str, sensor: str, expected: str) -> None:
    """出力名はセンサのラベルを含み、L8 は既存運用と同じ形式を保つ。"""
    description = calc_lst.build_export_description(prefix, "2023-07-07T03:23:29", sensor)

    assert description == expected


def test_build_export_description_default_is_l8() -> None:
    """センサを省略した場合は既存の `Landsat8` 表記になる。"""
    assert (
        calc_lst.build_export_description("LST", "2024-11-30T03:23:36")
        == "LST_Landsat8_20241130_032336Z"
    )


def test_build_export_description_unknown_sensor_raises() -> None:
    """未定義のセンサ名は例外とし、誤ったラベルで出力しない。"""
    with pytest.raises(ValueError, match="未対応のセンサ"):
        calc_lst.build_export_description("LST", "2023-07-07T03:23:29", "L7")


class _FakePixel:
    """`ee.Image` の 1 画素を模し、整数値に対するビット演算・比較・論理積を再現する。"""

    def __init__(self, value: int) -> None:
        self.value = value

    def bitwiseAnd(self, other: int) -> _FakePixel:
        """ビット単位の論理積を返す。"""
        return _FakePixel(self.value & other)

    def eq(self, other: int) -> _FakePixel:
        """値が等しければ 1、異なれば 0 を返す。"""
        return _FakePixel(int(self.value == other))

    def And(self, other: _FakePixel) -> _FakePixel:
        """両方が真なら 1、それ以外は 0 を返す。"""
        return _FakePixel(int(bool(self.value) and bool(other.value)))


class _FakeImage:
    """QA_PIXEL のみを持つ 1 画素の `ee.Image` を模し、適用したマスクを記録する。"""

    def __init__(self, qa_value: int) -> None:
        self.qa_value = qa_value
        self.selected: list = []
        self.applied_mask = None

    def select(self, name: str) -> _FakePixel:
        """選択したバンド名を記録し、QA_PIXEL の値を持つ画素を返す。"""
        self.selected.append(name)
        return _FakePixel(self.qa_value)

    def updateMask(self, mask: _FakePixel) -> _FakeImage:
        """適用したマスクを記録し、自身を返す。"""
        self.applied_mask = mask
        return self


@pytest.mark.parametrize(
    ("qa_value", "kept"),
    [
        (0, True),
        (1 << 3, False),  # Cloud
        (1 << 4, False),  # Cloud Shadow
        ((1 << 3) | (1 << 4), False),
        (1 << 0, True),  # Fill は除外しない
        (1 << 1, True),  # Dilated Cloud は除外しない
        (1 << 2, False),  # Cirrus
        (1 << 5, False),  # Snow
        (1 << 7, True),  # Water は除外しない
        ((1 << 5) | (1 << 6), False),  # Clear が立っていても Snow があれば除外する
        # bit 6（Clear）＋各信頼度フィールド（bit 8〜15）がすべて 01（低）
        (21824, True),
        # bit 3（Cloud）＋雲の信頼度（bit 8・9）が 11（高）＋他の信頼度が 01（低）
        (22280, False),
    ],
)
def test_cloud_mask_excludes_cirrus_cloud_shadow_snow(qa_value: int, kept: bool) -> None:
    """QA_PIXEL の bit 2（Cirrus）・3（Cloud）・4（Cloud Shadow）・5（Snow）のいずれかが
    立つ画素だけを除外する。"""
    image = _FakeImage(qa_value)

    result = calc_lst.cloud_mask(image)

    assert result is image
    assert image.selected == ["QA_PIXEL"]
    assert bool(image.applied_mask.value) is kept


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
