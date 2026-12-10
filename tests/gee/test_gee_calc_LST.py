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
from src.common import gee_landsat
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

    geojson = gee_landsat.load_roi_from_shapefile(str(shapefile_path))

    roi = shape(geojson)
    assert roi.geom_type == "Polygon"
    assert roi.symmetric_difference(box(105.0, 21.0, 105.3, 21.1)).area == pytest.approx(0.0)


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
