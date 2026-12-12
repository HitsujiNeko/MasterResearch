"""analyze_data_status.py（GIS データと LST データの整備状況の分析）のテスト。

`PROJECT_ROOT` を一時ディレクトリに差し替え、小さな GPKG・CSV・Shapefile を置いて
集計の分岐を確かめる。作業ディレクトリは別の場所にして、依存していないことも確かめる。
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import Point, box

# ハノイ付近の VN-2000（EPSG:5897）の座標（m）。座標範囲からの CRS 推定の対象になる
VN2000_BOX = (505_000.0, 2_320_000.0, 506_000.0, 2_321_000.0)


@pytest.fixture(scope="module")
def target() -> ModuleType:
    """対象モジュールを読み込む。"""
    return importlib.import_module("src.analysis.analyze_data_status")


@pytest.fixture()
def project_root(target: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """`PROJECT_ROOT` を一時ディレクトリに差し替え、作業ディレクトリは別の場所にする。"""
    root = tmp_path / "project"
    elsewhere = tmp_path / "elsewhere"
    root.mkdir()
    elsewhere.mkdir()
    monkeypatch.setattr(target, "PROJECT_ROOT", root)
    monkeypatch.chdir(elsewhere)
    return root


def _write_merge_gpkg(project_root: Path, suffix: str, crs: str | None, bounds: tuple) -> None:
    """測量 GIS と同じ名前の GPKG（面 2 つと点 1 つ）を書き出す。

    Args:
        project_root: データを置くルート。
        suffix: データ種類（DC 等）。
        crs: CRS。None なら CRS を付けない。
        bounds: 面の範囲 (minx, miny, maxx, maxy)。
    """
    path = project_root / "整備データ" / "merge" / f"merge_{suffix}.gpkg"
    path.parent.mkdir(parents=True, exist_ok=True)
    min_x, min_y, max_x, max_y = bounds
    gpd.GeoDataFrame(
        {"name": ["a", "b", "c"]},
        geometry=[
            box(min_x, min_y, (min_x + max_x) / 2, max_y),
            box((min_x + max_x) / 2, min_y, max_x, max_y),
            Point(min_x, min_y),
        ],
        crs=crs,
    ).to_file(path, driver="GPKG")


class TestAnalyzeGisData:
    """analyze_gis_data のテスト。"""

    def test_returns_empty_without_merge_files(
        self, target: ModuleType, project_root: Path
    ) -> None:
        """merge_*.gpkg が 1 つも無ければ空の辞書を返す。"""
        assert target.analyze_gis_data() == {}

    def test_summarizes_file_with_crs(self, target: ModuleType, project_root: Path) -> None:
        """CRS 付きの GPKG について、EPSG・地物数・型・範囲と WGS84 の範囲をまとめる。"""
        _write_merge_gpkg(project_root, "DC", "EPSG:5897", VN2000_BOX)

        result = target.analyze_gis_data()["DC"]

        assert result["file"] == "merge_DC.gpkg"
        assert result["crs_epsg"] == 5897
        assert result["crs_assumed"] is None
        assert result["feature_count"] == 3
        assert result["geometry_types"] == {"Polygon": 2, "Point": 1}
        assert result["bounds"] == pytest.approx(
            dict(zip(["minx", "miny", "maxx", "maxy"], VN2000_BOX, strict=True))
        )
        wgs84 = result["bounds_wgs84"]
        assert 105.0 < wgs84["lon_min"] < wgs84["lon_max"] < 107.0
        assert 20.0 < wgs84["lat_min"] < wgs84["lat_max"] < 22.0

    def test_assumes_vn2000_for_undefined_crs_in_its_range(
        self, target: ModuleType, project_root: Path
    ) -> None:
        """CRS が無く座標が VN-2000 の範囲なら EPSG:5897 と推定して WGS84 の範囲を出す。"""
        _write_merge_gpkg(project_root, "GT", None, VN2000_BOX)

        result = target.analyze_gis_data()["GT"]

        assert result["crs_epsg"] is None
        assert result["crs_assumed"] == "EPSG:5897"
        assert 105.0 < result["bounds_wgs84"]["lon_min"] < 107.0

    def test_does_not_assume_crs_outside_vn2000_range(
        self, target: ModuleType, project_root: Path
    ) -> None:
        """CRS が無く座標が VN-2000 の範囲外なら、CRS を推定せず WGS84 の範囲も出さない。"""
        _write_merge_gpkg(project_root, "TH", None, (0.0, 0.0, 10.0, 10.0))

        result = target.analyze_gis_data()["TH"]

        assert result["crs_assumed"] is None
        assert "bounds_wgs84" not in result

    def test_records_error_for_unreadable_file(
        self, target: ModuleType, project_root: Path
    ) -> None:
        """読めないファイルは処理を止めず、エラーとして記録する。"""
        path = project_root / "整備データ" / "merge" / "merge_CS.gpkg"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"not a geopackage")

        result = target.analyze_gis_data()

        assert set(result["CS"]) == {"error"}

    def test_error_message_has_no_absolute_project_path(
        self, target: ModuleType, project_root: Path
    ) -> None:
        """記録するエラーの文面に、プロジェクトルートの絶対パスを残さない。"""
        path = project_root / "整備データ" / "merge" / "merge_CS.gpkg"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"not a geopackage")

        error = target.analyze_gis_data()["CS"]["error"]

        # ファイル名が残っていれば、パスを含む文面を実際に処理できている
        assert "merge_CS.gpkg" in error
        assert str(project_root) not in error
        assert project_root.as_posix() not in error

    def test_skips_wgs84_bounds_for_wgs84_input(
        self, target: ModuleType, project_root: Path
    ) -> None:
        """元が WGS84 のファイルは、変換した範囲を重ねて記録しない。"""
        _write_merge_gpkg(project_root, "RG", "EPSG:4326", (105.3, 20.6, 106.0, 21.4))

        result = target.analyze_gis_data()["RG"]

        assert result["crs_epsg"] == 4326
        assert result["crs_assumed"] is None
        assert "bounds_wgs84" not in result

    def test_prints_assumed_crs_before_wgs84_bounds(
        self, target: ModuleType, project_root: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """CRS を推定した場合は、推定したことを示してから WGS84 の範囲を表示する。"""
        _write_merge_gpkg(project_root, "GT", None, VN2000_BOX)

        target.analyze_gis_data()

        printed = capsys.readouterr().out
        assert printed.index("空間範囲（投影座標）") < printed.index("と推定")
        assert printed.index("と推定") < printed.index("空間範囲（WGS84・推定）")


class TestStripProjectRoot:
    """strip_project_root: エラーの文面からルートの絶対パスを取り除く。"""

    @pytest.mark.parametrize("separator", ["\\", "\\\\", "/"])
    def test_removes_root_for_each_separator(
        self, target: ModuleType, project_root: Path, separator: str
    ) -> None:
        """区切りが `\\`・`\\\\`・`/` のどれでも、ルート以下がプロジェクト相対になる。"""
        root = str(project_root)
        if separator == "\\\\":
            root = root.replace("\\", "\\\\")
        elif separator == "/":
            root = project_root.as_posix()
        message = f"'{root}{separator}data{separator}a.gpkg' not recognized"

        result = target.strip_project_root(message)

        assert result == f"'data{separator}a.gpkg' not recognized"

    def test_keeps_message_without_root(self, target: ModuleType, project_root: Path) -> None:
        """ルートを含まない文面は、そのまま返す。"""
        assert target.strip_project_root("別の場所の x.gpkg が開けません") == (
            "別の場所の x.gpkg が開けません"
        )


class TestReadGisFile:
    """read_gis_file のテスト。"""

    @staticmethod
    def _decode_error() -> UnicodeDecodeError:
        """文字コードの変換に失敗したときの例外を作る。"""
        return UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    def test_retries_with_latin1_on_decode_error(
        self, target: ModuleType, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """UTF-8 で読めなければ latin1 で読み直す。"""
        encodings: list[str] = []
        expected = gpd.GeoDataFrame(geometry=[Point(0, 0)])

        def fake_read_file(path: str, **kwargs: Any) -> gpd.GeoDataFrame:
            """1 回目だけ文字コードの変換に失敗させる。"""
            encodings.append(kwargs["encoding"])
            if kwargs["encoding"] == "utf-8":
                raise self._decode_error()
            return expected

        monkeypatch.setattr(target.gpd, "read_file", fake_read_file)

        assert target.read_gis_file(Path("merge_DC.gpkg")) is expected
        assert encodings == ["utf-8", "latin1"]

    def test_falls_back_to_fiona_when_latin1_also_fails(
        self, target: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """latin1 でも読めなければ、fiona で直接読み込む。"""
        _write_merge_gpkg(tmp_path, "DC", "EPSG:5897", VN2000_BOX)

        def failing_read_file(path: str, **kwargs: Any) -> gpd.GeoDataFrame:
            """どの文字コードでも失敗させる。"""
            raise self._decode_error()

        monkeypatch.setattr(target.gpd, "read_file", failing_read_file)

        gdf = target.read_gis_file(tmp_path / "整備データ" / "merge" / "merge_DC.gpkg")

        assert len(gdf) == 3
        assert list(gdf.total_bounds) == pytest.approx(list(VN2000_BOX))


class TestAnalyzeLstData:
    """analyze_lst_data のテスト。"""

    def test_returns_empty_without_inputs(self, target: ModuleType, project_root: Path) -> None:
        """設定・結果・ROI がどれも無ければ空の辞書を返す。"""
        assert target.analyze_lst_data() == {}

    def test_summarizes_config_results_and_roi(
        self, target: ModuleType, project_root: Path
    ) -> None:
        """設定の一覧・結果の件数（出力済み・有効画素 50% 超）・ROI の範囲をまとめる。"""
        (project_root / "data" / "input").mkdir(parents=True)
        pd.DataFrame(
            {
                "roi_shapefile_path": ["roi.shp"],
                "start_date": ["2023-01-01"],
                "end_date": ["2023-12-31"],
                "output_epsg": [4326],
                "lst_method": ["SMW"],
            }
        ).to_csv(
            project_root / "data" / "input" / "gee_calc_LST_info.csv", index=False, encoding="utf-8"
        )
        (project_root / "data" / "output").mkdir(parents=True)
        pd.DataFrame(
            {
                "date": ["2023-01-01", "2023-02-01", "2023-03-01"],
                "exported": [True, False, True],
                "valid_pixel_ratio": [80.0, 50.0, 20.0],
                "mean_temp_c": [30.0, 31.0, 32.0],
                "min_temp_c": [20.0, 21.0, 22.0],
                "max_temp_c": [40.0, 41.0, 42.0],
            }
        ).to_csv(
            project_root / "data" / "output" / "gee_calc_LST_results.csv",
            index=False,
            encoding="utf-8",
        )
        roi_path = project_root / "data" / "gis" / "boundaries" / "hanoi" / "roi.shp"
        roi_path.parent.mkdir(parents=True)
        gpd.GeoDataFrame(geometry=[box(105.3, 20.6, 106.0, 21.4)], crs="EPSG:4326").to_file(
            roi_path
        )

        result = target.analyze_lst_data()

        assert result["config"][0]["lst_method"] == "SMW"
        assert result["results_summary"] == {
            "record_count": 3,
            "exported_count": 2,
            "valid_count": 1,
        }
        roi = result["roi"]["roi"]
        assert roi["crs_epsg"] == 4326
        assert roi["bounds_wgs84"] == pytest.approx(
            {"lon_min": 105.3, "lat_min": 20.6, "lon_max": 106.0, "lat_max": 21.4}
        )


def test_main_writes_combined_json(target: ModuleType, project_root: Path) -> None:
    """main が GIS と LST の分析結果をまとめた JSON を書き出す。"""
    target.main()

    output = project_root / "data" / "output" / "data_preparation_analysis.json"
    assert json.loads(output.read_text(encoding="utf-8")) == {"gis_data": {}, "lst_data": {}}
