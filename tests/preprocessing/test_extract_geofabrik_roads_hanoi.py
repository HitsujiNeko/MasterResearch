"""extract_geofabrik_roads_hanoi.py（Geofabrik の OSM PBF から道路を抽出するスクリプト）のテスト。

`ogr2ogr` / `ogrinfo` の実行（外部コマンド）は差し替え、コマンドの組み立て・既存出力の扱い・
件数の読み取り・サマリー JSON の保存を確かめる。サマリーの保存は共通モジュール
（`src.common.summary`）を使うので、NaN を含むときに保存前に止まることも確かめる。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import geopandas as gpd
import pytest
from shapely.geometry import box

from src.common import config, roi, summary
from src.preprocessing import extract_geofabrik_roads_hanoi as target

# ハノイ中心部付近の小さな矩形（min_lon, min_lat, max_lon, max_lat）
ROI_BOUNDS = (105.80, 21.00, 105.82, 21.02)


@pytest.fixture
def paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """一時ディレクトリをプロジェクトルートとみなし、入出力パスを用意する。"""
    monkeypatch.setattr(target, "PROJECT_ROOT", tmp_path)
    input_pbf = tmp_path / "raw" / "vietnam.osm.pbf"
    roi_path = tmp_path / "roi.shp"
    input_pbf.parent.mkdir(parents=True)
    input_pbf.write_bytes(b"pbf")
    # 抽出の前に ROI の中身を検査するため、読み込める Shapefile を用意する
    gpd.GeoDataFrame(geometry=[box(*ROI_BOUNDS)], crs="EPSG:4326").to_file(roi_path)
    return {
        "input_pbf": input_pbf,
        "roi_path": roi_path,
        "output_path": tmp_path / "roads" / "roads.gpkg",
        "summary_path": tmp_path / "out" / "summary.json",
    }


def _patch_gdal(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, feature_count: int) -> list:
    """GDAL の探索・抽出・件数取得を差し替える。

    抽出の差し替えは、コマンドに含まれる出力パスへ中身のあるファイルを書き出す。

    Args:
        monkeypatch: pytest の monkeypatch。
        tmp_path: GDAL_DATA に見立てるディレクトリの親。
        feature_count: 件数取得が返す値。

    Returns:
        実行された抽出コマンドを記録するリスト。
    """
    executed: list[list[str]] = []

    def fake_run_extract_command(command: list[str], environment: dict[str, str]) -> None:
        executed.append(command)
        output_path = Path(command[command.index("GPKG") + 1])
        output_path.write_bytes(b"x" * 1024)

    monkeypatch.setattr(
        target,
        "find_gdal_toolset",
        lambda: (Path("ogr2ogr"), Path("ogrinfo"), tmp_path / "gdal_data"),
    )
    monkeypatch.setattr(target, "run_extract_command", fake_run_extract_command)
    monkeypatch.setattr(target, "extract_feature_count", lambda *args: feature_count)
    return executed


def _run(paths: dict[str, Path], overwrite: bool = False) -> None:
    """テスト用の引数で `run` を呼ぶ。"""
    target.run(
        input_pbf=paths["input_pbf"],
        roi_path=paths["roi_path"],
        output_path=paths["output_path"],
        summary_path=paths["summary_path"],
        layer_name="roads",
        overwrite=overwrite,
    )


class TestCommonModuleUsage:
    """共通モジュールの関数・定数を使っていることの確認。"""

    def test_uses_common_functions(self) -> None:
        """ROI の検査とサマリーの保存に共通モジュールの関数を使う。"""
        assert target.load_roi_geometry is roi.load_roi_geometry
        assert target.save_summary is summary.save_summary

    def test_default_roi_path_is_common(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """ROI の既定パスに共通設定の値を使う。"""
        monkeypatch.setattr(sys, "argv", ["extract_geofabrik_roads_hanoi.py"])
        assert target.parse_arguments().roi_path == config.DEFAULT_HANOI_ROI_PATH


class TestBuildExtractCommand:
    """ogr2ogr コマンドの組み立て。"""

    def test_filters_highway_and_clips_to_roi(self, tmp_path: Path) -> None:
        """ogr2ogr のコマンドで lines の highway だけを選び、ROI でクリップしてレイヤ名を付ける。"""
        command = target.build_extract_command(
            ogr2ogr_path=Path("ogr2ogr"),
            input_pbf=tmp_path / "in.osm.pbf",
            roi_path=tmp_path / "roi.shp",
            output_path=tmp_path / "out.gpkg",
            layer_name="roads",
        )
        assert command[command.index("-where") + 1] == "highway IS NOT NULL"
        assert command[command.index("-clipsrc") + 1] == str(tmp_path / "roi.shp")
        assert command[command.index("-nln") + 1] == "roads"
        assert command[command.index("GPKG") + 1] == str(tmp_path / "out.gpkg")
        assert "lines" in command


class TestCheckExistingOutput:
    """既存の出力ファイルの扱い。"""

    def test_does_nothing_when_absent(self, tmp_path: Path) -> None:
        """出力が無ければ何もしない。"""
        target.check_existing_output(tmp_path / "missing.gpkg", overwrite=False)

    def test_refuses_without_overwrite(self, tmp_path: Path) -> None:
        """出力があり上書き指定が無ければ、消さずに例外にする。"""
        output_path = tmp_path / "out.gpkg"
        output_path.write_bytes(b"x")
        with pytest.raises(FileExistsError):
            target.check_existing_output(output_path, overwrite=False)
        assert output_path.exists()

    def test_keeps_existing_output_with_overwrite(self, tmp_path: Path) -> None:
        """上書き指定があっても、この段階では既存の出力を消さない（置き換えは最後に行う）。"""
        output_path = tmp_path / "out.gpkg"
        output_path.write_bytes(b"x")
        target.check_existing_output(output_path, overwrite=True)
        assert output_path.read_bytes() == b"x"


class TestExtractFeatureCount:
    """ogrinfo の出力からの件数の読み取り。"""

    def _patch_ogrinfo(self, monkeypatch: pytest.MonkeyPatch, stdout: str) -> None:
        """ogrinfo の実行を、指定した標準出力を返すものに差し替える。"""

        def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
            return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

        monkeypatch.setattr(target.subprocess, "run", fake_run)

    def test_reads_feature_count(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        """ogrinfo の出力から地物数を読む。"""
        self._patch_ogrinfo(monkeypatch, "Layer name: roads\nFeature Count: 123\n")
        count = target.extract_feature_count(Path("ogrinfo"), tmp_path / "out.gpkg", "roads", {})
        assert count == 123

    def test_raises_without_feature_count(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """ogrinfo の出力に地物数が無ければ例外にする。"""
        self._patch_ogrinfo(monkeypatch, "Layer name: roads\n")
        with pytest.raises(ValueError, match="Feature Count"):
            target.extract_feature_count(Path("ogrinfo"), tmp_path / "out.gpkg", "roads", {})


class TestRun:
    """抽出処理全体（外部コマンドを差し替えて実行）。"""

    def test_writes_summary(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """抽出を 1 回実行し、プロジェクトルートからの相対パスと地物数をサマリーに書く。"""
        executed = _patch_gdal(monkeypatch, tmp_path, feature_count=42)

        _run(paths)

        assert len(executed) == 1
        saved = json.loads(paths["summary_path"].read_text(encoding="utf-8"))
        # パスはプロジェクトルートからの相対パス（区切り文字は OS によらず `/`）
        assert saved == {
            "input_pbf": "raw/vietnam.osm.pbf",
            "roi_path": "roi.shp",
            "output_path": "roads/roads.gpkg",
            "summary_path": "out/summary.json",
            "layer_name": "roads",
            "feature_count": 42,
            "file_size_mb": 0.0,
        }

    def test_missing_input_stops_before_extract(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """入力の OSM PBF が無ければ、抽出に進まず例外にする。"""
        executed = _patch_gdal(monkeypatch, tmp_path, feature_count=42)
        paths["input_pbf"].unlink()

        with pytest.raises(FileNotFoundError, match="OSM PBF"):
            _run(paths)
        assert executed == []

    # CRS の無い ROI をわざと書き出すため、書き出し時の警告は想定どおり
    @pytest.mark.filterwarnings("ignore:'crs' was not provided")
    def test_roi_without_crs_keeps_existing_output_on_overwrite(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """--overwrite でも、ROI の検査で止まるときは抽出に進まず既存の出力を削除しない。"""
        executed = _patch_gdal(monkeypatch, tmp_path, feature_count=42)
        # フィクスチャの ROI（.prj あり）を上書きすると .prj が残りうるため、別名で書く
        roi_without_crs = tmp_path / "roi_without_crs.shp"
        gpd.GeoDataFrame(geometry=[box(*ROI_BOUNDS)], crs=None).to_file(roi_without_crs)
        paths["roi_path"] = roi_without_crs
        paths["output_path"].parent.mkdir(parents=True)
        paths["output_path"].write_bytes(b"existing")

        with pytest.raises(ValueError, match="CRSが未定義"):
            _run(paths, overwrite=True)
        assert executed == []
        assert paths["output_path"].read_bytes() == b"existing"

    def test_nan_in_summary_stops_without_saving(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """サマリーに NaN があれば、保存せずに例外にする。"""
        _patch_gdal(monkeypatch, tmp_path, feature_count=42)
        monkeypatch.setattr(
            target, "build_summary", lambda **kwargs: {"file_size_mb": float("nan")}
        )

        with pytest.raises(ValueError, match="NaN"):
            _run(paths)
        assert not paths["summary_path"].exists()
        # GeoPackage も一時ファイルのまま消され、出力先には何も残らない
        assert not paths["output_path"].exists()
        assert _staged_files(paths) == []


EXISTING_GPKG = b"existing gpkg"
EXISTING_SUMMARY = '{"existing": true}'


def _write_existing_outputs(paths: dict[str, Path]) -> None:
    """抽出済みの出力（GeoPackage・サマリー）に見立てたファイルを置く。"""
    paths["output_path"].parent.mkdir(parents=True, exist_ok=True)
    paths["output_path"].write_bytes(EXISTING_GPKG)
    paths["summary_path"].parent.mkdir(parents=True, exist_ok=True)
    paths["summary_path"].write_text(EXISTING_SUMMARY, encoding="utf-8")


def _assert_existing_outputs_kept(paths: dict[str, Path]) -> None:
    """既存の出力が中身ごと残っていることを確かめる。"""
    assert paths["output_path"].read_bytes() == EXISTING_GPKG
    assert paths["summary_path"].read_text(encoding="utf-8") == EXISTING_SUMMARY


def _staged_files(paths: dict[str, Path]) -> list[str]:
    """出力・サマリーのディレクトリに残っている一時ファイル（*.tmp.* とその付随ファイル）の名前。"""
    names: list[str] = []
    for directory in {paths["output_path"].parent, paths["summary_path"].parent}:
        if directory.exists():
            names.extend(path.name for path in directory.glob("*.tmp.*"))
    return sorted(names)


def _extract_then_fail(command: list[str], environment: dict[str, str]) -> None:
    """ogr2ogr が出力を途中まで書いたところで失敗する状況を模す。"""
    output_path = Path(command[command.index("GPKG") + 1])
    output_path.write_bytes(b"partial")
    Path(f"{output_path}-journal").write_bytes(b"journal")
    raise subprocess.CalledProcessError(1, command)


def _count_fails(*args: Any) -> int:
    """ogrinfo で地物数を取れない状況を模す。"""
    raise ValueError("Feature Count を取得できませんでした")


class TestOverwriteKeepsExistingOutputs:
    """--overwrite の抽出が途中で失敗しても、既存の出力が残ることの確認。"""

    @pytest.mark.parametrize(
        ("function_name", "replacement", "error_type"),
        [
            ("run_extract_command", _extract_then_fail, subprocess.CalledProcessError),
            ("extract_feature_count", _count_fails, ValueError),
            ("build_summary", lambda **kwargs: {"file_size_mb": float("nan")}, ValueError),
        ],
        ids=["ogr2ogr", "feature_count", "summary_nan"],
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
        """抽出・件数の取得・サマリーの保存のどこで失敗しても、既存の出力が残る。"""
        _patch_gdal(monkeypatch, tmp_path, feature_count=42)
        monkeypatch.setattr(target, function_name, replacement)
        _write_existing_outputs(paths)

        with pytest.raises(error_type):
            _run(paths, overwrite=True)

        _assert_existing_outputs_kept(paths)
        assert _staged_files(paths) == []

    def test_success_replaces_existing_outputs(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """成功したら新しい出力に置き換わり、サマリーには最終の出力パスと一時ファイルのサイズを書く。"""
        executed = _patch_gdal(monkeypatch, tmp_path, feature_count=42)
        _write_existing_outputs(paths)
        # 前回の中断で残った一時ファイルがあっても、片付けてから抽出する
        target.staging_path(paths["output_path"]).write_bytes(b"stale")

        _run(paths, overwrite=True)

        # ogr2ogr には一時ファイルを渡す
        assert executed[0][executed[0].index("GPKG") + 1].endswith("roads.tmp.gpkg")
        assert paths["output_path"].read_bytes() == b"x" * 1024
        saved = json.loads(paths["summary_path"].read_text(encoding="utf-8"))
        assert saved["output_path"] == "roads/roads.gpkg"
        assert saved["feature_count"] == 42
        assert _staged_files(paths) == []

    def test_replace_failure_keeps_existing_outputs_and_staged_geopackage(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """GeoPackage の置き換えに失敗したら、既存の組を残し、一時 GeoPackage だけを残す。

        QGIS が GeoPackage を開いたままのときに起きる状況を模す。一時サマリーは
        git の追跡対象のディレクトリに置かれるため消す。
        """
        _patch_gdal(monkeypatch, tmp_path, feature_count=42)
        _write_existing_outputs(paths)
        original_replace = Path.replace

        def replace_failing_for_geopackage(self: Path, target_path: Path) -> Path:
            """GeoPackage の置き換えだけを失敗させる。"""
            if Path(target_path).suffix == ".gpkg":
                raise PermissionError("使用中のファイルにアクセスできません")
            return original_replace(self, target_path)

        monkeypatch.setattr(Path, "replace", replace_failing_for_geopackage)

        with pytest.raises(OSError, match="他のアプリケーションで開かれていないか"):
            _run(paths, overwrite=True)

        _assert_existing_outputs_kept(paths)
        assert _staged_files(paths) == ["roads.tmp.gpkg"]
