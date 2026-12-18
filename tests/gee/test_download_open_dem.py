"""download_open_dem.py（オープン DEM を GEE から取得するスクリプト）のテスト。

GEE の認証・画像の組み立て・ダウンロード（外部サービス）は差し替え、合成した小さな
GeoTIFF を「ダウンロード結果」として渡して、ROI でのクリップとメタデータ JSON の保存までを
通して確かめる。GEE プロジェクト ID・ROI の読み込み・メタデータの保存は共通モジュール
（`src.common.gee`・`src.common.roi`・`src.common.summary`）を使うので、その異常系
（CSV の NaN・CRS 未定義・メタデータの NaN）で止まることも確かめる。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pytest
import rasterio
from rasterio.crs import CRS
from rasterio.transform import from_origin
from shapely.geometry import box

from src.common import config, gee, http_fetch, roi, summary
from src.gee import download_open_dem as target
from tests.helpers import INVALID_GEE_PROJECT_IDS, write_test_raster

# 小さな ROI（EPSG:4326）と、それを覆う合成 DEM（0.001° 格子・30×30 画素）
ROI_BOUNDS = (105.80, 21.00, 105.82, 21.02)
RASTER_WEST = 105.795
RASTER_NORTH = 21.025
PIXEL_DEG = 0.001
RASTER_SIZE = 30
DATASET_KEY = "copernicus_glo30"


def _write_roi(path: Path, crs: str | None = "EPSG:4326") -> Path:
    """矩形 1 つの ROI を Shapefile に書き出す。

    Args:
        path: 出力パス。
        crs: 書き出す CRS。EPSG:4326 以外なら ROI を投影してから書く。
            None なら CRS を持たない（.prj の無い）ファイルにする。

    Returns:
        書き出したパス。
    """
    roi_gdf = gpd.GeoDataFrame(
        geometry=[box(*ROI_BOUNDS)], crs=None if crs is None else "EPSG:4326"
    )
    if crs is not None and crs != "EPSG:4326":
        roi_gdf = roi_gdf.to_crs(crs)
    roi_gdf.to_file(path)
    return path


def _make_geotiff_bytes(tmp_path: Path) -> bytes:
    """ROI を覆う合成 DEM（EPSG:4326・float32）の GeoTIFF をバイト列で返す。"""
    raster_path = tmp_path / "synthetic_dem.tif"
    values = np.arange(RASTER_SIZE * RASTER_SIZE, dtype=np.float32).reshape(
        1, RASTER_SIZE, RASTER_SIZE
    )
    write_test_raster(
        raster_path,
        values,
        transform=from_origin(RASTER_WEST, RASTER_NORTH, PIXEL_DEG, PIXEL_DEG),
        crs=CRS.from_epsg(4326),
    )
    return raster_path.read_bytes()


def _write_config(path: Path, project_id: str) -> Path:
    """GEE 設定 CSV を書き出す。project_id が空なら列は空欄（読み込むと NaN）になる。"""
    path.write_text(f"gee_project_id,city_name\n{project_id},hanoi\n", encoding="utf-8")
    return path


def _patch_gee(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    """GEE の認証・画像の組み立て・ダウンロードを差し替える。

    Args:
        monkeypatch: pytest の monkeypatch。
        tmp_path: 合成 GeoTIFF の作業ディレクトリ。

    Returns:
        認証に渡されたプロジェクト ID と、ROI ジオメトリの組み立てに渡された
        GeoDataFrame を記録する辞書。
    """
    calls: dict[str, Any] = {}
    content = _make_geotiff_bytes(tmp_path)

    def fake_build_roi_geometry(roi_gdf: gpd.GeoDataFrame) -> tuple[None, dict[str, Any]]:
        calls["roi_gdf"] = roi_gdf
        return None, roi_gdf.geometry.union_all().__geo_interface__

    monkeypatch.setattr(
        target, "authenticate_gee", lambda project_id: calls.setdefault("project_id", project_id)
    )
    monkeypatch.setattr(target, "build_roi_geometry", fake_build_roi_geometry)
    monkeypatch.setattr(target, "get_dem_image", lambda dataset_config: None)
    monkeypatch.setattr(
        target, "build_gee_download_url", lambda **kwargs: "https://example.invalid"
    )
    monkeypatch.setattr(target, "download_http_content", lambda download_url: content)
    return calls


@pytest.fixture
def paths(tmp_path: Path) -> dict[str, Path]:
    """入出力パスを用意する。"""
    return {
        "roi_path": tmp_path / "roi.shp",
        "config_path": tmp_path / "gee_config.csv",
        "output_path": tmp_path / "out" / "dem.tif",
        "metadata_path": tmp_path / "out" / "dem_metadata.json",
    }


def _run(paths: dict[str, Path], overwrite: bool = False) -> tuple[Path, Path]:
    """テスト用の引数で `run` を呼ぶ。"""
    return target.run(
        dataset_key=DATASET_KEY,
        roi_path=paths["roi_path"],
        output_path=paths["output_path"],
        metadata_path=paths["metadata_path"],
        config_path=paths["config_path"],
        gee_project_id="",
        output_crs="EPSG:4326",
        scale_m=None,
        overwrite=overwrite,
    )


class TestCommonModuleUsage:
    """共通モジュールの関数・定数を使っていることの確認。"""

    def test_uses_common_functions(self) -> None:
        """GEE 認証・プロジェクト ID・ROI・サマリーの処理に共通モジュールの関数を使う。"""
        assert target.authenticate_gee is gee.authenticate_gee
        assert target.load_gee_project_id is gee.load_gee_project_id
        assert target.load_roi_geometry is roi.load_roi_geometry
        assert target.save_summary is summary.save_summary
        assert target.fetch_bytes_with_retry is http_fetch.fetch_bytes_with_retry

    def test_download_http_content_uses_retrying_fetch(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """ダウンロード URL の取得を、タイムアウトを付けて共通のリトライ付き取得へ渡す。"""
        calls: list[tuple[str, int]] = []

        def fake_fetch(url: str, timeout: int) -> bytes:
            calls.append((url, timeout))
            return b"zip-bytes"

        monkeypatch.setattr(target, "fetch_bytes_with_retry", fake_fetch)

        assert target.download_http_content("https://example.invalid/dl") == b"zip-bytes"
        assert calls == [("https://example.invalid/dl", target.REQUEST_TIMEOUT_SECONDS)]

    def test_default_roi_path_is_common(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """ROI の既定パスに共通設定の値を使う。"""
        monkeypatch.setattr(sys, "argv", ["download_open_dem.py"])
        assert target.parse_arguments().roi_path == config.DEFAULT_HANOI_ROI_PATH


class TestRun:
    """取得処理全体（GEE とダウンロードを差し替えて実行）。"""

    def test_writes_clipped_geotiff_and_metadata(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """投影座標の ROI を EPSG:4326 にそろえて取得し、クリップした DEM とメタデータを書く。"""
        # ROI を UTM で書いておき、EPSG:4326 に直してから使われることも確かめる
        _write_roi(paths["roi_path"], crs=config.HANOI_UTM_CRS)
        _write_config(paths["config_path"], "test-project")
        calls = _patch_gee(monkeypatch, tmp_path)

        output_path, metadata_path = _run(paths)

        assert calls["project_id"] == "test-project"
        assert calls["roi_gdf"].crs.to_epsg() == 4326
        with rasterio.open(output_path) as src:
            assert src.crs.to_epsg() == 4326
            assert src.nodata == target.CLIP_NODATA
            # ROI（0.02° 四方）に合わせて切り出され、元の 30×30 画素より小さい
            assert src.width < RASTER_SIZE
            assert src.height < RASTER_SIZE

        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        assert metadata["dataset"]["dataset_key"] == DATASET_KEY
        assert metadata["requested_output_crs"] == "EPSG:4326"
        assert metadata["source_details"] == {"download_source": "Google Earth Engine"}
        raster_summary = metadata["raster_summary"]
        assert raster_summary["valid_pixel_count"] > 0
        assert raster_summary["clip_method"] == "polygon mask with crop=true"
        assert raster_summary["statistics"]["min"] >= 0

    def test_nan_project_id_stops_before_authentication(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """プロジェクト ID が空（NaN）なら、GEE の認証に進まず例外にする。"""
        _write_roi(paths["roi_path"])
        _write_config(paths["config_path"], "")
        _patch_gee(monkeypatch, tmp_path)

        def fail_if_called(project_id: str) -> None:
            raise AssertionError("プロジェクト ID が NaN のまま認証してはいけない")

        monkeypatch.setattr(target, "authenticate_gee", fail_if_called)

        with pytest.raises(ValueError, match="プロジェクトID"):
            _run(paths)
        assert not paths["output_path"].exists()

    @pytest.mark.parametrize("gee_project_id", INVALID_GEE_PROJECT_IDS)
    def test_invalid_project_id_keeps_existing_outputs_on_overwrite(
        self,
        paths: dict[str, Path],
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        gee_project_id: str,
    ) -> None:
        """--overwrite でも、プロジェクト ID の検査で止まるときは既存の出力を削除しない。

        空欄（NaN）・プレースホルダの両方を確かめる。
        """
        _write_roi(paths["roi_path"])
        _write_config(paths["config_path"], gee_project_id)
        _patch_gee(monkeypatch, tmp_path)
        paths["output_path"].parent.mkdir(parents=True)
        paths["output_path"].write_bytes(b"existing tif")
        paths["metadata_path"].write_text("{}", encoding="utf-8")

        with pytest.raises(ValueError, match="プロジェクトID"):
            _run(paths, overwrite=True)
        assert paths["output_path"].read_bytes() == b"existing tif"
        assert paths["metadata_path"].read_text(encoding="utf-8") == "{}"

    # CRS の無い ROI をわざと書き出すため、書き出し時の警告は想定どおり
    @pytest.mark.filterwarnings("ignore:'crs' was not provided")
    def test_roi_without_crs_stops_before_download(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """CRS の無い ROI は、取得に進まず例外にする。"""
        _write_roi(paths["roi_path"], crs=None)
        _write_config(paths["config_path"], "test-project")
        calls = _patch_gee(monkeypatch, tmp_path)

        with pytest.raises(ValueError, match="CRSが未定義"):
            _run(paths)
        assert "project_id" not in calls
        assert not paths["output_path"].exists()

    # CRS の無い ROI をわざと書き出すため、書き出し時の警告は想定どおり
    @pytest.mark.filterwarnings("ignore:'crs' was not provided")
    def test_roi_without_crs_keeps_existing_outputs_on_overwrite(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """--overwrite でも、ROI の検査で止まるときは既存の GeoTIFF・メタデータを削除しない。"""
        _write_roi(paths["roi_path"], crs=None)
        _write_config(paths["config_path"], "test-project")
        _patch_gee(monkeypatch, tmp_path)
        paths["output_path"].parent.mkdir(parents=True)
        paths["output_path"].write_bytes(b"existing tif")
        paths["metadata_path"].write_text("{}", encoding="utf-8")

        with pytest.raises(ValueError, match="CRSが未定義"):
            _run(paths, overwrite=True)
        assert paths["output_path"].read_bytes() == b"existing tif"
        assert paths["metadata_path"].read_text(encoding="utf-8") == "{}"

    def test_nan_in_metadata_stops_without_saving(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """メタデータに NaN があれば、保存せずに例外にする。"""
        _write_roi(paths["roi_path"])
        _write_config(paths["config_path"], "test-project")
        _patch_gee(monkeypatch, tmp_path)
        monkeypatch.setattr(
            target,
            "read_raster_summary",
            lambda *args, **kwargs: {"statistics": {"mean": np.nan}},
        )

        with pytest.raises(ValueError, match="NaN"):
            _run(paths)
        assert not paths["metadata_path"].exists()
        # GeoTIFF も一時ファイルのまま消され、出力先には何も残らない
        assert not paths["output_path"].exists()
        assert _staged_files(paths) == []


EXISTING_TIF = b"existing tif"
EXISTING_METADATA = '{"existing": true}'


def _write_existing_outputs(paths: dict[str, Path]) -> None:
    """取得済みの出力（GeoTIFF・メタデータ）に見立てたファイルを置く。"""
    paths["output_path"].parent.mkdir(parents=True, exist_ok=True)
    paths["output_path"].write_bytes(EXISTING_TIF)
    paths["metadata_path"].write_text(EXISTING_METADATA, encoding="utf-8")


def _assert_existing_outputs_kept(paths: dict[str, Path]) -> None:
    """既存の出力が中身ごと残っていることを確かめる。"""
    assert paths["output_path"].read_bytes() == EXISTING_TIF
    assert paths["metadata_path"].read_text(encoding="utf-8") == EXISTING_METADATA


def _staged_files(paths: dict[str, Path]) -> list[str]:
    """出力ディレクトリに残っている一時ファイル（*.tmp.*）の名前を返す。"""
    output_dir = paths["output_path"].parent
    if not output_dir.exists():
        return []
    return sorted(path.name for path in output_dir.glob("*.tmp.*"))


def _raise(error: BaseException) -> Any:
    """呼ばれたら指定の例外を投げる差し替え関数を作る。"""

    def fake(*args: Any, **kwargs: Any) -> None:
        raise error

    return fake


def _clip_then_fail(**kwargs: Any) -> None:
    """切り抜き結果を途中まで書いたところで失敗する状況を模す。"""
    kwargs["output_path"].write_bytes(b"partial")
    raise RuntimeError("切り抜きの途中で失敗")


class TestOverwriteKeepsExistingOutputs:
    """--overwrite の取得が途中で失敗しても、既存の出力が残ることの確認。"""

    @pytest.mark.parametrize(
        ("function_name", "replacement", "error_type"),
        [
            ("authenticate_gee", _raise(RuntimeError("GEE の認証に失敗")), RuntimeError),
            ("download_http_content", _raise(RuntimeError("ダウンロードに失敗")), RuntimeError),
            ("clip_raster_to_roi", _clip_then_fail, RuntimeError),
            (
                "read_raster_summary",
                lambda *args, **kwargs: {"statistics": {"mean": np.nan}},
                ValueError,
            ),
        ],
        ids=["authenticate", "download", "clip", "metadata_nan"],
    )
    def test_failure_keeps_existing_outputs_and_removes_staged_files(
        self,
        paths: dict[str, Path],
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        function_name: str,
        replacement: Any,
        error_type: type[BaseException],
    ) -> None:
        """認証・ダウンロード・切り抜き・メタデータ保存のどこで失敗しても、既存の出力が残る。"""
        _write_roi(paths["roi_path"])
        _write_config(paths["config_path"], "test-project")
        _patch_gee(monkeypatch, tmp_path)
        monkeypatch.setattr(target, function_name, replacement)
        _write_existing_outputs(paths)

        with pytest.raises(error_type):
            _run(paths, overwrite=True)

        _assert_existing_outputs_kept(paths)
        assert _staged_files(paths) == []

    def test_success_replaces_existing_outputs(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """成功したら新しい出力に置き換わり、メタデータには最終の出力パスを記録する。"""
        _write_roi(paths["roi_path"])
        _write_config(paths["config_path"], "test-project")
        _patch_gee(monkeypatch, tmp_path)
        _write_existing_outputs(paths)
        # 前回の中断で残った一時ファイルがあっても、片付けてから書く
        target.staging_path(paths["output_path"]).write_bytes(b"stale")

        _run(paths, overwrite=True)

        with rasterio.open(paths["output_path"]) as src:
            assert src.crs.to_epsg() == 4326
        metadata = json.loads(paths["metadata_path"].read_text(encoding="utf-8"))
        assert metadata["raster_summary"]["path"].endswith("dem.tif")
        assert ".tmp" not in metadata["raster_summary"]["path"]
        assert _staged_files(paths) == []

    def test_replace_failure_keeps_existing_outputs_and_staged_geotiff(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """GeoTIFF の置き換えに失敗したら、既存の組を残し、一時 GeoTIFF だけを回収用に残す。

        QGIS が GeoTIFF を開いたままのときに起きる状況を模す。
        """
        _write_roi(paths["roi_path"])
        _write_config(paths["config_path"], "test-project")
        _patch_gee(monkeypatch, tmp_path)
        _write_existing_outputs(paths)
        original_replace = Path.replace

        def replace_failing_for_geotiff(self: Path, target_path: Path) -> Path:
            """GeoTIFF の置き換えだけを失敗させる。"""
            if Path(target_path).suffix == ".tif":
                raise PermissionError("使用中のファイルにアクセスできません")
            return original_replace(self, target_path)

        monkeypatch.setattr(Path, "replace", replace_failing_for_geotiff)

        with pytest.raises(OSError, match="他のアプリケーションで開かれていないか"):
            _run(paths, overwrite=True)

        _assert_existing_outputs_kept(paths)
        assert _staged_files(paths) == ["dem.tmp.tif"]
