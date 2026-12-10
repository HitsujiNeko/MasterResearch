"""fetch_gba_buildings_hanoi.py（GlobalBuildingAtlas の建物取得スクリプト）のテスト。

WFS へのアクセス（`fetch_tile_records`）は差し替え、ROI の読み込み・タイル分割・
GeoPackage への書き込み・サマリー JSON の保存までを、小さな ROI で通して確かめる。
ROI の読み込みとサマリーの保存は共通モジュール（`src.common.roi`・`src.common.summary`）を
使うので、その異常系（CRS 未定義・NaN）で取得前・保存前に止まることも確かめる。
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import geopandas as gpd
import pytest
from shapely.geometry import box

from src.common import config, http_fetch, roi, summary
from src.preprocessing import fetch_gba_buildings_hanoi as target

# 小さな ROI（EPSG:4326）。タイルサイズ 0.01° で 2×2 タイルに分かれる
ROI_BOUNDS = (105.80, 21.00, 105.82, 21.02)
TILE_SIZE_DEG = 0.01


def _write_roi(path: Path, crs: str | None = "EPSG:4326") -> Path:
    """矩形 1 つの ROI を Shapefile に書き出す。

    Args:
        path: 出力パス。
        crs: ROI の CRS。None なら CRS を持たない（.prj の無い）ファイルにする。

    Returns:
        書き出したパス。
    """
    gpd.GeoDataFrame(geometry=[box(*ROI_BOUNDS)], crs=crs).to_file(path)
    return path


def _fake_fetch_tile_records(
    called_bboxes: list[tuple[float, float, float, float]],
) -> Any:
    """WFS へアクセスせず、タイルの中心に小さな建物を 1 件返す差し替え関数を作る。

    Args:
        called_bboxes: 呼び出されたタイルの BBOX を記録するリスト。

    Returns:
        `fetch_tile_records` と同じ引数を取る関数。
    """

    def fake(
        tile_bbox_4326: tuple[float, float, float, float],
        tile_index: int,
        max_count: int,
        roi_union: Any,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        called_bboxes.append(tile_bbox_4326)
        min_lon, min_lat, max_lon, max_lat = tile_bbox_4326
        center_lon = (min_lon + max_lon) / 2
        center_lat = (min_lat + max_lat) / 2
        record = {
            "ogc_fid": tile_index,
            "source": "test",
            "gba_id": f"b{tile_index}",
            "height": 10.0,
            "var": 0.0,
            "region": "test",
            "geometry": box(center_lon, center_lat, center_lon + 0.0001, center_lat + 0.0001),
        }
        tile_summary = {"tile_index": tile_index, "record_count": 1}
        return [record], tile_summary

    return fake


@pytest.fixture
def paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """一時ディレクトリをプロジェクトルートとみなし、入出力パスを用意する。"""
    monkeypatch.setattr(target, "PROJECT_ROOT", tmp_path)
    return {
        "roi_path": tmp_path / "roi.shp",
        "output_path": tmp_path / "out" / "buildings.gpkg",
        "summary_path": tmp_path / "out" / "summary.json",
    }


def _run(paths: dict[str, Path], overwrite: bool = False, start_tile_index: int = 1) -> None:
    """テスト用の引数で `run` を呼ぶ。"""
    target.run(
        roi_path=paths["roi_path"],
        output_path=paths["output_path"],
        summary_path=paths["summary_path"],
        layer_name="buildings",
        tile_size_deg=TILE_SIZE_DEG,
        max_count=100,
        limit_tiles=None,
        overwrite=overwrite,
        start_tile_index=start_tile_index,
    )


class TestCommonModuleUsage:
    """共通モジュールの関数・定数を使っていることの確認。"""

    def test_uses_common_functions(self) -> None:
        """ROI の読み込みとサマリーの保存に共通モジュールの関数を使う。"""
        assert target.load_roi_geometry is roi.load_roi_geometry
        assert target.save_summary is summary.save_summary
        assert target.fetch_json_with_retry is http_fetch.fetch_json_with_retry

    def test_uses_common_constants(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """UTM の CRS と ROI の既定パスに共通設定の値を使う。"""
        # 同じ文字列の再定義でも通ってしまわないよう、同一オブジェクトかを確かめる
        assert target.HANOI_UTM_CRS is config.HANOI_UTM_CRS
        monkeypatch.setattr(sys, "argv", ["fetch_gba_buildings_hanoi.py"])
        assert target.parse_arguments().roi_path == config.DEFAULT_HANOI_ROI_PATH


class TestBuildWfsUrl:
    """build_wfs_url のテスト。"""

    def test_requests_wgs84_output_with_native_crs_bbox(self) -> None:
        """BBOX は引数の値のまま渡し、応答の座標は EPSG:4326 を指定する。"""
        url = target.build_wfs_url((11777000.123, 2391000.0, 11778000.0, 2392000.456), 500)

        parsed = urlsplit(url)
        assert url.startswith(f"{target.WFS_ENDPOINT}?")
        query = parse_qs(parsed.query)
        assert query["srsName"] == ["EPSG:4326"]
        assert query["bbox"] == ["11777000.12,2391000.00,11778000.00,2392000.46"]
        assert query["count"] == ["500"]
        assert query["typeNames"] == [target.WFS_LAYER]


class TestFetchWfsPage:
    """fetch_wfs_page のテスト（HTTP 取得は差し替える）。"""

    def test_returns_features_and_number_matched(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """応答の地物と総件数を取り出し、URL とタイムアウトをそのまま渡す。"""
        calls: list[tuple[str, int]] = []

        def fake_fetch(url: str, timeout: int) -> dict[str, Any]:
            calls.append((url, timeout))
            return {"features": [{"id": 1}, {"id": 2}], "numberMatched": 2}

        monkeypatch.setattr(target, "fetch_json_with_retry", fake_fetch)

        features, number_matched = target.fetch_wfs_page("https://example.invalid/wfs", 30)

        assert features == [{"id": 1}, {"id": 2}]
        assert number_matched == 2
        assert calls == [("https://example.invalid/wfs", 30)]

    def test_missing_fields_fall_back_to_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """features が null・numberMatched が無い応答は、空リストと -1（不明）にする。"""
        monkeypatch.setattr(
            target, "fetch_json_with_retry", lambda url, timeout: {"features": None}
        )

        assert target.fetch_wfs_page("https://example.invalid/wfs", 30) == ([], -1)


def _square_feature(minx: float, miny: float) -> dict[str, Any]:
    """一辺 0.1 度の正方形の建物 Feature を作る。"""
    ring = [
        [minx, miny],
        [minx + 0.1, miny],
        [minx + 0.1, miny + 0.1],
        [minx, miny + 0.1],
        [minx, miny],
    ]
    return {"geometry": {"type": "Polygon", "coordinates": [ring]}, "properties": {}}


class _UnclippableGeometry:
    """ROI との交差の計算に失敗する形状。"""

    is_valid = True
    is_empty = False

    def intersects(self, other: Any) -> bool:
        """交差の判定で例外を送出する。"""
        raise RuntimeError("意図的な失敗")


class TestDroppedBuildingsLog:
    """形状を処理できず除外した建物の件数ログのテスト。"""

    def test_counts_conversion_failures_per_tile(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """変換に失敗した件数をタイルにつき1回警告し、ROI 外の除外は数えない。"""
        features = [
            _square_feature(0.0, 0.0),
            {"geometry": {"type": "NotAGeometry"}},
            _square_feature(5.0, 5.0),
            {"geometry": {"type": "NotAGeometry"}},
        ]
        monkeypatch.setattr(target, "fetch_wfs_page", lambda url, timeout: (features, 4))

        with caplog.at_level(logging.WARNING, logger=target.logger.name):
            records, summary_row = target.fetch_tile_records(
                (0.0, 0.0, 1.0, 1.0), 7, 100, box(0.0, 0.0, 1.0, 1.0)
            )

        assert len(records) == 1
        assert summary_row["record_count"] == 1
        assert [record.getMessage() for record in caplog.records] == [
            "タイル 7: 形状を処理できない建物を除外しました: 計 2 件（変換 2 件）"
        ]

    def test_counts_clip_failures(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """クリップの計算に失敗した建物は「クリップ」に数える。"""
        features = [_square_feature(0.0, 0.0)]
        monkeypatch.setattr(target, "fetch_wfs_page", lambda url, timeout: (features, 1))
        monkeypatch.setattr(target, "shape", lambda geometry: _UnclippableGeometry())

        with caplog.at_level(logging.WARNING, logger=target.logger.name):
            records, _ = target.fetch_tile_records(
                (0.0, 0.0, 1.0, 1.0), 1, 100, box(0.0, 0.0, 1.0, 1.0)
            )

        assert records == []
        assert "計 1 件（クリップ 1 件）" in caplog.text

    def test_no_log_when_nothing_fails(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """失敗が無ければ警告を出さない。"""
        features = [_square_feature(0.0, 0.0), _square_feature(5.0, 5.0)]
        monkeypatch.setattr(target, "fetch_wfs_page", lambda url, timeout: (features, 2))

        with caplog.at_level(logging.WARNING, logger=target.logger.name):
            target.fetch_tile_records((0.0, 0.0, 1.0, 1.0), 1, 100, box(0.0, 0.0, 1.0, 1.0))

        assert caplog.records == []


class TestRun:
    """取得処理全体（WFS を差し替えて実行）。"""

    def test_writes_summary_with_roi_bounds(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """ROI の範囲で建物を取得し、その範囲をサマリーに書く。"""
        _write_roi(paths["roi_path"])
        called_bboxes: list[tuple[float, float, float, float]] = []
        monkeypatch.setattr(target, "fetch_tile_records", _fake_fetch_tile_records(called_bboxes))

        _run(paths)

        saved = json.loads(paths["summary_path"].read_text(encoding="utf-8"))
        assert saved["roi_bbox"] == pytest.approx(list(ROI_BOUNDS))
        # タイル分割は ROI の BBOX から始まる
        assert called_bboxes[0][:2] == pytest.approx(ROI_BOUNDS[:2])
        assert saved["tile_count"] == len(called_bboxes) == 4
        assert saved["total_building_count"] == 4
        assert saved["session_building_count"] == 4
        # パスはプロジェクトルートからの相対パス（区切り文字は OS によらず `/`）
        assert saved["roi_path"] == "roi.shp"
        assert saved["output_path"] == "out/buildings.gpkg"
        assert saved["summary_path"] == "out/summary.json"
        # ROI は Microsoft 欠落域（105.29–105.47°E）の外にある
        assert saved["microsoft_missing_area_coverage"]["building_count"] == 0

        buildings = gpd.read_file(paths["output_path"], layer="buildings")
        assert buildings.crs.to_epsg() == 4326
        assert len(buildings) == 4

    # CRS の無い ROI をわざと書き出すため、書き出し時の警告は想定どおり
    @pytest.mark.filterwarnings("ignore:'crs' was not provided")
    def test_roi_without_crs_stops_before_fetch(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """CRS の無い ROI は、WFS の取得に進まず例外にする。"""
        _write_roi(paths["roi_path"], crs=None)

        def fail_if_called(*args: Any, **kwargs: Any) -> None:
            raise AssertionError("CRS 未定義の ROI で WFS へアクセスしてはいけない")

        monkeypatch.setattr(target, "fetch_tile_records", fail_if_called)

        with pytest.raises(ValueError, match="CRSが未定義"):
            _run(paths)
        assert not paths["output_path"].exists()

    # CRS の無い ROI をわざと書き出すため、書き出し時の警告は想定どおり
    @pytest.mark.filterwarnings("ignore:'crs' was not provided")
    def test_roi_without_crs_keeps_existing_output_on_overwrite(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """--overwrite でも、ROI の検査で止まるときは既存の出力を削除しない。"""
        _write_roi(paths["roi_path"], crs=None)
        paths["output_path"].parent.mkdir(parents=True)
        paths["output_path"].write_bytes(b"existing")
        monkeypatch.setattr(target, "fetch_tile_records", _fake_fetch_tile_records([]))

        with pytest.raises(ValueError, match="CRSが未定義"):
            _run(paths, overwrite=True)
        assert paths["output_path"].read_bytes() == b"existing"

    def test_nan_in_summary_stops_without_saving(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """サマリーに NaN があれば、保存せずに例外にする。"""
        _write_roi(paths["roi_path"])
        monkeypatch.setattr(target, "fetch_tile_records", _fake_fetch_tile_records([]))
        monkeypatch.setattr(
            target,
            "compute_missing_area_stats",
            lambda **kwargs: {"building_count": 0, "building_area_ratio": float("nan")},
        )

        with pytest.raises(ValueError, match="NaN"):
            _run(paths)
        assert not paths["summary_path"].exists()
        assert not paths["output_path"].exists()
        # 全タイルを取得済みの一時 GeoPackage は、集計だけやり直せるよう残す
        assert _staged_files(paths) == ["buildings.tmp.gpkg"]


EXISTING_GPKG = b"existing gpkg"
EXISTING_SUMMARY = '{"existing": true}'
# ROI_BOUNDS を TILE_SIZE_DEG で分けたタイル数
TILE_COUNT = 4


def _write_existing_outputs(paths: dict[str, Path]) -> None:
    """取得済みの出力（GeoPackage・サマリー）に見立てたファイルを置く。"""
    paths["output_path"].parent.mkdir(parents=True, exist_ok=True)
    paths["output_path"].write_bytes(EXISTING_GPKG)
    paths["summary_path"].write_text(EXISTING_SUMMARY, encoding="utf-8")


def _assert_existing_outputs_kept(paths: dict[str, Path]) -> None:
    """既存の出力が中身ごと残っていることを確かめる。"""
    assert paths["output_path"].read_bytes() == EXISTING_GPKG
    assert paths["summary_path"].read_text(encoding="utf-8") == EXISTING_SUMMARY


def _staged_files(paths: dict[str, Path]) -> list[str]:
    """出力ディレクトリに残っている一時ファイル（*.tmp.* とその付随ファイル）の名前。"""
    output_dir = paths["output_path"].parent
    if not output_dir.exists():
        return []
    return sorted(path.name for path in output_dir.glob("*.tmp.*"))


def _fail_at_tile(failing_tile_index: int) -> Any:
    """指定のタイルで WFS の取得に失敗し、それより前は建物を 1 件ずつ返す差し替え関数を作る。"""
    fetch_ok = _fake_fetch_tile_records([])

    def fake(
        tile_bbox_4326: tuple[float, float, float, float],
        tile_index: int,
        max_count: int,
        roi_union: Any,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        if tile_index == failing_tile_index:
            raise RuntimeError("WFS の取得に失敗")
        return fetch_ok(tile_bbox_4326, tile_index, max_count, roi_union)

    return fake


def _nan_missing_stats(**kwargs: Any) -> dict[str, Any]:
    """欠落域の統計が NaN になる状況を模す。"""
    return {"building_count": 0, "building_area_ratio": float("nan")}


class TestOverwriteKeepsExistingOutputs:
    """--overwrite の取得が途中で失敗しても、既存の出力が残ることの確認。"""

    def test_fetch_failure_keeps_existing_outputs_and_resumes_to_completion(
        self,
        paths: dict[str, Path],
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """取得の途中で失敗しても既存の出力が残り、一時ファイルから再開して完成させると置き換わる。"""
        _write_roi(paths["roi_path"])
        _write_existing_outputs(paths)
        monkeypatch.setattr(target, "fetch_tile_records", _fail_at_tile(3))

        with caplog.at_level("ERROR"), pytest.raises(RuntimeError, match="WFS"):
            _run(paths, overwrite=True)

        _assert_existing_outputs_kept(paths)
        # 取得済みのタイル 1・2 の建物は、再開用に一時 GeoPackage に残る
        temp_path = target.staging_path(paths["output_path"])
        assert len(gpd.read_file(temp_path, layer="buildings")) == 2
        assert "--start-tile-index 3" in caplog.text

        # 失敗したタイルから再開すると、一時ファイルに追記してから置き換える
        monkeypatch.setattr(target, "fetch_tile_records", _fake_fetch_tile_records([]))
        _run(paths, overwrite=True, start_tile_index=3)

        buildings = gpd.read_file(paths["output_path"], layer="buildings")
        assert sorted(buildings["ogc_fid"]) == list(range(1, TILE_COUNT + 1))
        saved = json.loads(paths["summary_path"].read_text(encoding="utf-8"))
        assert saved["total_building_count"] == TILE_COUNT
        assert saved["session_building_count"] == 2
        assert saved["output_path"] == "out/buildings.gpkg"
        assert _staged_files(paths) == []

    def test_write_failure_before_first_write_keeps_existing_outputs(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """最初のタイルの書き込みで失敗したら、既存の出力が残り、一時ファイルも作られない。"""
        _write_roi(paths["roi_path"])
        _write_existing_outputs(paths)
        monkeypatch.setattr(target, "fetch_tile_records", _fake_fetch_tile_records([]))

        def failing_write(*args: Any, **kwargs: Any) -> None:
            raise OSError("ディスクに書き込めません")

        monkeypatch.setattr(target, "write_records_to_gpkg", failing_write)

        with pytest.raises(OSError, match="ディスク"):
            _run(paths, overwrite=True)

        _assert_existing_outputs_kept(paths)
        assert _staged_files(paths) == []

    def test_summary_failure_keeps_existing_outputs_and_resumes_without_refetch(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """集計で失敗しても既存の出力が残り、最後のタイルの次から再開すれば集計だけやり直せる。"""
        _write_roi(paths["roi_path"])
        _write_existing_outputs(paths)
        monkeypatch.setattr(target, "fetch_tile_records", _fake_fetch_tile_records([]))
        original_stats = target.compute_missing_area_stats
        monkeypatch.setattr(target, "compute_missing_area_stats", _nan_missing_stats)

        with pytest.raises(ValueError, match="NaN"):
            _run(paths, overwrite=True)

        _assert_existing_outputs_kept(paths)
        assert _staged_files(paths) == ["buildings.tmp.gpkg"]

        called_bboxes: list[tuple[float, float, float, float]] = []
        monkeypatch.setattr(target, "fetch_tile_records", _fake_fetch_tile_records(called_bboxes))
        monkeypatch.setattr(target, "compute_missing_area_stats", original_stats)
        _run(paths, overwrite=True, start_tile_index=TILE_COUNT + 1)

        assert called_bboxes == []
        saved = json.loads(paths["summary_path"].read_text(encoding="utf-8"))
        assert saved["total_building_count"] == TILE_COUNT
        assert _staged_files(paths) == []

    def test_success_replaces_existing_outputs(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """成功したら新しい出力に置き換わり、一時ファイルは残らない。"""
        _write_roi(paths["roi_path"])
        _write_existing_outputs(paths)
        monkeypatch.setattr(target, "fetch_tile_records", _fake_fetch_tile_records([]))

        _run(paths, overwrite=True)

        assert len(gpd.read_file(paths["output_path"], layer="buildings")) == TILE_COUNT
        saved = json.loads(paths["summary_path"].read_text(encoding="utf-8"))
        assert saved["total_building_count"] == TILE_COUNT
        assert _staged_files(paths) == []

    def test_leftover_staged_file_stops_without_resume(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """再開用の一時ファイルが残っているのに --start-tile-index が無ければ、消さずに止める。

        付け忘れの 1 回の再実行で、取得済みのタイルを失わないようにする。
        """
        _write_roi(paths["roi_path"])
        _write_existing_outputs(paths)
        target.staging_path(paths["output_path"]).write_bytes(b"partial")
        called_bboxes: list[tuple[float, float, float, float]] = []
        monkeypatch.setattr(target, "fetch_tile_records", _fake_fetch_tile_records(called_bboxes))

        with pytest.raises(FileExistsError, match="再開用の一時ファイル"):
            _run(paths, overwrite=True)

        assert called_bboxes == []
        _assert_existing_outputs_kept(paths)
        assert target.staging_path(paths["output_path"]).read_bytes() == b"partial"

    def test_keyboard_interrupt_keeps_staged_file_for_resume(
        self,
        paths: dict[str, Path],
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Ctrl+C で中断しても、既存の出力と再開用の一時ファイルが残り、再開の仕方を出す。"""
        _write_roi(paths["roi_path"])
        _write_existing_outputs(paths)
        fetch_ok = _fake_fetch_tile_records([])

        def interrupt_at_tile_2(
            tile_bbox_4326: tuple[float, float, float, float],
            tile_index: int,
            max_count: int,
            roi_union: Any,
        ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
            if tile_index == 2:
                raise KeyboardInterrupt
            return fetch_ok(tile_bbox_4326, tile_index, max_count, roi_union)

        monkeypatch.setattr(target, "fetch_tile_records", interrupt_at_tile_2)

        with caplog.at_level("ERROR"), pytest.raises(KeyboardInterrupt):
            _run(paths, overwrite=True)

        _assert_existing_outputs_kept(paths)
        assert _staged_files(paths) == ["buildings.tmp.gpkg"]
        assert "タイルの取得に失敗しました" in caplog.text
        assert "--start-tile-index 2" in caplog.text

    def test_interrupt_after_tile_written_resumes_from_next_tile(
        self,
        paths: dict[str, Path],
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """タイルの書き込みが済んだ直後の中断では、次のタイルからの再開を案内する。

        書き込み済みのタイルから再開すると、同じ建物を二重に追記してしまう。
        """
        _write_roi(paths["roi_path"])
        _write_existing_outputs(paths)
        monkeypatch.setattr(target, "fetch_tile_records", _fake_fetch_tile_records([]))
        original_info = target.logger.info

        def interrupt_after_tile_2(message: str, *args: Any, **kwargs: Any) -> None:
            """タイル 2 の完了ログ（書き込みの後）で中断する。"""
            if message.lstrip().startswith("→ タイル") and args[0] == 2:
                raise KeyboardInterrupt
            original_info(message, *args, **kwargs)

        monkeypatch.setattr(target.logger, "info", interrupt_after_tile_2)

        with caplog.at_level("ERROR"), pytest.raises(KeyboardInterrupt):
            _run(paths, overwrite=True)

        assert "--start-tile-index 3" in caplog.text
        # 案内どおりに再開すると、建物は重複せずにタイル数と同じ件数になる
        monkeypatch.setattr(target.logger, "info", original_info)
        _run(paths, overwrite=True, start_tile_index=3)
        buildings = gpd.read_file(paths["output_path"], layer="buildings")
        assert sorted(buildings["ogc_fid"]) == list(range(1, TILE_COUNT + 1))

    def test_no_records_keeps_existing_outputs(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """建物が 1 件も取れなかったときは、既存の出力に触れずに終わる。"""
        _write_roi(paths["roi_path"])
        _write_existing_outputs(paths)
        monkeypatch.setattr(
            target,
            "fetch_tile_records",
            lambda tile_bbox, tile_index, max_count, roi_union: ([], {"tile_index": tile_index}),
        )

        _run(paths, overwrite=True)

        _assert_existing_outputs_kept(paths)
        assert _staged_files(paths) == []

    def test_resume_without_staged_file_stops(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """再開対象の一時ファイルが無ければ、既存の出力に追記せずに例外にする。"""
        _write_roi(paths["roi_path"])
        _write_existing_outputs(paths)
        monkeypatch.setattr(target, "fetch_tile_records", _fake_fetch_tile_records([]))

        with pytest.raises(FileNotFoundError, match="再開対象の一時ファイル"):
            _run(paths, overwrite=True, start_tile_index=3)

        _assert_existing_outputs_kept(paths)

    def test_resume_without_overwrite_stops_when_output_exists(
        self, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """再開でも最後に既存の出力を置き換えるため、--overwrite が無ければ例外にする。"""
        _write_roi(paths["roi_path"])
        _write_existing_outputs(paths)
        target.staging_path(paths["output_path"]).write_bytes(b"partial")
        monkeypatch.setattr(target, "fetch_tile_records", _fake_fetch_tile_records([]))

        with pytest.raises(FileExistsError, match="--overwrite"):
            _run(paths, start_tile_index=3)

        _assert_existing_outputs_kept(paths)
        assert target.staging_path(paths["output_path"]).read_bytes() == b"partial"

    def test_replace_failure_keeps_existing_outputs_and_staged_geopackage(
        self,
        paths: dict[str, Path],
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """GeoPackage の置き換えに失敗したら、既存の組を残し、一時 GeoPackage だけを残す。

        QGIS が GeoPackage を開いたままのときに起きる状況を模す。一時 GeoPackage を手で
        改名するとサマリーと食い違うため、集計と置き換えだけをやり直す再開の仕方を出す。
        """
        _write_roi(paths["roi_path"])
        _write_existing_outputs(paths)
        monkeypatch.setattr(target, "fetch_tile_records", _fake_fetch_tile_records([]))
        original_replace = Path.replace

        def replace_failing_for_geopackage(self: Path, target_path: Path) -> Path:
            """GeoPackage の置き換えだけを失敗させる。"""
            if Path(target_path).suffix == ".gpkg":
                raise PermissionError("使用中のファイルにアクセスできません")
            return original_replace(self, target_path)

        monkeypatch.setattr(Path, "replace", replace_failing_for_geopackage)

        with (
            caplog.at_level("ERROR"),
            pytest.raises(OSError, match="他のアプリケーションで開かれていないか"),
        ):
            _run(paths, overwrite=True)

        _assert_existing_outputs_kept(paths)
        assert _staged_files(paths) == ["buildings.tmp.gpkg"]
        assert "置き換えに失敗しました" in caplog.text
        assert f"--start-tile-index {TILE_COUNT + 1}" in caplog.text

    def test_summary_replace_failure_does_not_suggest_refetch(
        self,
        paths: dict[str, Path],
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """サマリーの置き換えだけが失敗したら、取り直しではなく一時サマリーの改名を案内する。

        GeoPackage は置き換え済みのため、「最初から再実行」と案内すると長時間の WFS 取得を
        やり直させてしまう。
        """
        _write_roi(paths["roi_path"])
        _write_existing_outputs(paths)
        monkeypatch.setattr(target, "fetch_tile_records", _fake_fetch_tile_records([]))
        original_replace = Path.replace

        def replace_failing_for_summary(self: Path, target_path: Path) -> Path:
            """サマリー JSON の置き換えだけを失敗させる。"""
            if Path(target_path).suffix == ".json":
                raise PermissionError("使用中のファイルにアクセスできません")
            return original_replace(self, target_path)

        monkeypatch.setattr(Path, "replace", replace_failing_for_summary)

        with caplog.at_level("ERROR"), pytest.raises(OSError, match="置き換えに失敗"):
            _run(paths, overwrite=True)

        assert len(gpd.read_file(paths["output_path"], layer="buildings")) == TILE_COUNT
        assert paths["summary_path"].read_text(encoding="utf-8") == EXISTING_SUMMARY
        assert _staged_files(paths) == ["summary.tmp.json"]
        assert "サマリーの置き換えに失敗しました" in caplog.text
        assert "最初から" not in caplog.text
        assert "--start-tile-index" not in caplog.text

    def test_sidecar_cleanup_failure_still_replaces_summary(
        self,
        paths: dict[str, Path],
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """本体の置き換え後に古い付随ファイルの削除で失敗しても、サマリーも置き換えて組をそろえる。

        付随ファイルだけが別のアプリケーションに開かれている状況を模す。
        """
        _write_roi(paths["roi_path"])
        _write_existing_outputs(paths)
        monkeypatch.setattr(target, "fetch_tile_records", _fake_fetch_tile_records([]))

        def replace_then_fail_sidecar_cleanup(temp_path: Path, output_path: Path) -> None:
            """本体を置き換えた後、付随ファイルの削除で失敗する。"""
            Path(temp_path).replace(output_path)
            raise PermissionError("付随ファイルを削除できません")

        monkeypatch.setattr(target, "replace_geopackage", replace_then_fail_sidecar_cleanup)

        with caplog.at_level("ERROR"), pytest.raises(PermissionError):
            _run(paths, overwrite=True)

        assert len(gpd.read_file(paths["output_path"], layer="buildings")) == TILE_COUNT
        saved = json.loads(paths["summary_path"].read_text(encoding="utf-8"))
        assert saved["total_building_count"] == TILE_COUNT
        assert _staged_files(paths) == []
        assert "付随ファイル" in caplog.text
        assert "--start-tile-index" not in caplog.text
