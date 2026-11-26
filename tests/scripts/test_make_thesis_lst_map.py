"""scripts/make_thesis_lst_map.py のテスト。

作図そのもの（``main``）は QGIS 同梱の Python でしか動かないため、ここでは QGIS に
依存しない部分（引数・座標系の確認）だけを検証する。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "make_thesis_lst_map.py"


def _load_target() -> ModuleType:
    """対象スクリプトをモジュールとして読み込む。"""
    spec = importlib.util.spec_from_file_location("make_thesis_lst_map", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


target = _load_target()


class _FakeCrs:
    """``QgsCoordinateReferenceSystem`` の代わり（authid と PROJ 文字列だけを持つ）。"""

    def __init__(self, authid: str = "", proj: str = "") -> None:
        self._authid = authid
        self._proj = proj

    def authid(self) -> str:
        """EPSG の識別子を返す。"""
        return self._authid

    def toProj(self) -> str:  # noqa: N802  # QGIS の API 名に合わせる
        """PROJ 文字列を返す。"""
        return self._proj


class _FakeLayer:
    """``QgsVectorLayer`` の代わり（座標系の取得と設定だけを持つ）。"""

    def __init__(self, crs: _FakeCrs) -> None:
        self._crs = crs
        self.assigned: _FakeCrs | None = None

    def crs(self) -> _FakeCrs:
        """座標系を返す。"""
        return self._crs

    def setCrs(self, crs: _FakeCrs) -> None:  # noqa: N802  # QGIS の API 名に合わせる
        """座標系を設定する。"""
        self.assigned = crs


class TestSetWgs84Crs:
    """座標系の明示を検証する。"""

    def test_keeps_layer_already_epsg4326(self) -> None:
        """EPSG:4326 と読めているレイヤはそのままにする。"""
        layer = _FakeLayer(_FakeCrs("EPSG:4326"))
        target.set_wgs84_crs(layer, _FakeCrs)
        assert layer.assigned is None

    def test_sets_epsg4326_for_unnamed_wgs84(self) -> None:
        """EPSG の番号なしで読まれた WGS84 の経緯度には EPSG:4326 を設定する。"""
        layer = _FakeLayer(_FakeCrs("", "+proj=longlat +datum=WGS84 +no_defs"))
        target.set_wgs84_crs(layer, _FakeCrs)
        assert layer.assigned is not None
        assert layer.assigned.authid() == "EPSG:4326"

    def test_rejects_projected_crs(self) -> None:
        """投影座標系（変換前の EPSG:5897 など）は取り違えとして止める。"""
        layer = _FakeLayer(_FakeCrs("", "+proj=tmerc +lat_0=0 +lon_0=105 +ellps=WGS84 +units=m"))
        with pytest.raises(ValueError, match="EPSG:4326 に変換"):
            target.set_wgs84_crs(layer, _FakeCrs)
        assert layer.assigned is None


class TestParseArguments:
    """引数の解析を検証する。"""

    def test_requires_survey_extent(self) -> None:
        """都心部の範囲は省略できない。"""
        with pytest.raises(SystemExit):
            target.parse_arguments(["repo"])

    def test_output_defaults_to_none(self) -> None:
        """出力先を省略すると既定（images/results/）に任せる。"""
        args = target.parse_arguments(["repo", "--survey-extent", "extent.gpkg"])
        assert args.output is None
        assert args.survey_extent == Path("extent.gpkg")


def test_default_output_is_under_images_results() -> None:
    """既定の出力先は論文の結果の図の置き場所である。"""
    assert target.OUTPUT_RELATIVE_PATH.parent == Path("images") / "results"
