"""src/common/survey_gis.py（測量GISの読み込み）のテスト。"""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import pyogrio
import pytest
from shapely.geometry import LineString, Point, box

from src.common.survey_gis import TEXT_READ_ENCODING, read_survey_layer
from tests.helpers_survey_gis import (
    NON_UTF8_PLACEHOLDER,
    NON_UTF8_TEXT_BYTES,
    write_survey_gpkg,
)


@pytest.fixture
def survey_path(tmp_path: Path) -> Path:
    """面・点・線が混在し、点の Text が UTF-8 でない合成の merge_DC.gpkg。"""
    frame = gpd.GeoDataFrame(
        {"Level": [5, 5, 7], "Text": [None, NON_UTF8_PLACEHOLDER, "28"]},
        geometry=[
            box(585_000, 2_330_000, 585_010, 2_330_010),
            Point(585_005, 2_330_005),
            LineString([(585_000, 2_330_050), (585_030, 2_330_050)]),
        ],
        crs=None,
    )
    path = tmp_path / "merge_DC.gpkg"
    write_survey_gpkg(path, frame)
    return path


def test_read_survey_layer_assigns_crs_and_keeps_bytes(survey_path: Path) -> None:
    """CRS の無いファイルに EPSG:5897 を付け、UTF-8 でない文字列もバイト列を保って読む。"""
    survey_layer = read_survey_layer(survey_path)

    assert survey_layer.crs.to_epsg() == 5897
    # 不正なバイト列が失われず、latin-1 から元のバイト列に戻せる
    assert survey_layer.loc[1, "Text"].encode(TEXT_READ_ENCODING) == NON_UTF8_TEXT_BYTES
    # 型の混在がそのまま読める
    assert set(survey_layer.geometry.geom_type) == {"Polygon", "Point", "LineString"}


def test_read_survey_layer_rejects_file_with_crs(tmp_path: Path) -> None:
    """CRS が付いているファイルは前提と違うため例外にする。"""
    path = tmp_path / "merge_DC.gpkg"
    frame = gpd.GeoDataFrame({"Level": [5]}, geometry=[Point(585_005, 2_330_005)], crs="EPSG:5897")
    pyogrio.write_dataframe(frame, path, layer="elements")

    with pytest.raises(ValueError, match="CRS"):
        read_survey_layer(path)


def test_read_survey_layer_ignores_arrow_env(
    survey_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """環境変数で Arrow 読み込みを指定されても、UTF-8 でない文字列を保って読む。"""
    monkeypatch.setenv("PYOGRIO_USE_ARROW", "1")

    survey_layer = read_survey_layer(survey_path)

    assert survey_layer.loc[1, "Text"].encode(TEXT_READ_ENCODING) == NON_UTF8_TEXT_BYTES
