"""src/visualization/thesis_parameter_maps.py のテスト。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import geopandas as gpd
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import pytest
from pyproj import Transformer
from shapely.geometry import box

from src.common.config import PROJECT_ROOT
from src.visualization import thesis_parameter_maps as tpm
from src.visualization.thesis_results_figures import FEATURE_LABELS, LIMITED, SATELLITE_ONLY

# テスト用のセルの原点（EPSG:5897。ハノイ付近の 300 m の格子の角）
ORIGIN_X = 570_000.0
ORIGIN_Y = 2_320_200.0


def _cell_centers_lonlat(cols: list[int], rows: list[int]) -> tuple[np.ndarray, np.ndarray]:
    """格子の列・行の番号から、セル中心の経緯度を作る。

    Args:
        cols: 列の番号（西から東）。
        rows: 行の番号（南から北）。
    Returns:
        （経度, 緯度）の配列。
    """
    x = ORIGIN_X + tpm.CELL_SIZE_M * (np.asarray(cols) + 0.5)
    y = ORIGIN_Y + tpm.CELL_SIZE_M * (np.asarray(rows) + 0.5)
    transformer = Transformer.from_crs(tpm.GRID_CRS, "EPSG:4326", always_xy=True)
    lon, lat = transformer.transform(x, y)
    return np.asarray(lon), np.asarray(lat)


def _cells(features: list[str], n_side: int = 4) -> pd.DataFrame:
    """n_side × n_side のセルに、変数ごとの値を入れた有効セルの表を作る。

    Args:
        features: 列名。
        n_side: 1 辺のセルの数。
    Returns:
        ``lon``・``lat`` と変数の列を持つ表。
    """
    cols, rows = np.meshgrid(range(n_side), range(n_side))
    lon, lat = _cell_centers_lonlat(cols.ravel().tolist(), rows.ravel().tolist())
    table = pd.DataFrame({"lon": lon, "lat": lat})
    values = np.linspace(0.0, 1.0, n_side * n_side)
    for feature in features:
        table[feature] = values
    return table


def _roi(n_side: int = 4) -> gpd.GeoDataFrame:
    """テスト用のセルを覆う正方形の ROI（EPSG:5897）を作る。

    Args:
        n_side: 1 辺のセルの数。
    Returns:
        ROI の GeoDataFrame。
    """
    size = tpm.CELL_SIZE_M * n_side
    return gpd.GeoDataFrame(
        geometry=[box(ORIGIN_X, ORIGIN_Y, ORIGIN_X + size, ORIGIN_Y + size)], crs=tpm.GRID_CRS
    )


# ---- cells_to_grid ----


def test_cells_to_grid_places_values_north_up() -> None:
    """セルの値が、北の行から順に正しい位置へ並び、無いセルは NaN になる。"""
    # (列, 行) = (0, 0) 南西, (2, 0) 南東, (0, 1) 北西。(1, 0)・(1, 1)・(2, 1) は無い
    lon, lat = _cell_centers_lonlat([0, 2, 0], [0, 0, 1])
    grid = tpm.cells_to_grid(lon, lat, np.array([1.0, 2.0, 3.0]))
    assert grid.values.shape == (2, 3)
    # 配列の 0 行目は北の行
    np.testing.assert_array_equal(grid.values[0], [3.0, np.nan, np.nan])
    np.testing.assert_array_equal(grid.values[1], [1.0, np.nan, 2.0])
    west, east, south, north = grid.extent
    assert west == pytest.approx(ORIGIN_X, abs=1e-3)
    assert east == pytest.approx(ORIGIN_X + 3 * tpm.CELL_SIZE_M, abs=1e-3)
    assert south == pytest.approx(ORIGIN_Y, abs=1e-3)
    assert north == pytest.approx(ORIGIN_Y + 2 * tpm.CELL_SIZE_M, abs=1e-3)


def test_cells_to_grid_rejects_off_grid_center() -> None:
    """セル中心が格子から外れている（解像度の取り違えなど）と止まる。"""
    lon, lat = _cell_centers_lonlat([0, 1], [0, 0])
    transformer = Transformer.from_crs("EPSG:4326", tpm.GRID_CRS, always_xy=True)
    x, y = transformer.transform(lon, lat)
    back = Transformer.from_crs(tpm.GRID_CRS, "EPSG:4326", always_xy=True)
    shifted_lon, shifted_lat = back.transform(np.asarray(x) + np.array([0.0, 50.0]), np.asarray(y))
    with pytest.raises(ValueError, match="格子に乗りません"):
        tpm.cells_to_grid(np.asarray(shifted_lon), np.asarray(shifted_lat), np.array([1.0, 2.0]))


def test_cells_to_grid_rejects_duplicate_cell() -> None:
    """同じセルが 2 回あると止まる（後の値で黙って上書きしないため）。"""
    lon, lat = _cell_centers_lonlat([0, 0], [0, 0])
    with pytest.raises(ValueError, match="重複"):
        tpm.cells_to_grid(lon, lat, np.array([1.0, 2.0]))


def test_cells_to_grid_rejects_empty() -> None:
    """セルが無いと止まる。"""
    with pytest.raises(ValueError, match="セルがありません"):
        tpm.cells_to_grid(np.array([]), np.array([]), np.array([]))


# ---- color_scale ----


def test_color_scale_fixes_unit_interval_for_fractions() -> None:
    """割合の変数は値によらず 0〜1 で、範囲の外が無ければ矢印を付けない。"""
    scale = tpm.color_scale("LULC_BUILT_COV", np.array([0.0, 0.2, 0.3]))
    assert (scale.vmin, scale.vmax, scale.extend) == (0.0, 1.0, "neither")


def test_color_scale_clips_by_percentiles() -> None:
    """割合以外の変数は 2〜98 パーセンタイルで切り、両側の外を矢印で示す。"""
    values = np.arange(101, dtype=float)
    scale = tpm.color_scale("POP_DEN_WORLDPOP2020", values)
    assert scale.vmin == pytest.approx(2.0)
    assert scale.vmax == pytest.approx(98.0)
    assert scale.extend == "both"


def test_color_scale_ignores_nan_and_marks_one_side() -> None:
    """NaN を除いて範囲を決め、片側だけ外にある場合はその側の矢印にする。"""
    values = np.array([np.nan, *([0.0] * 50), *np.linspace(0.0, 10.0, 50)])
    scale = tpm.color_scale("ROAD_DEN", values)
    assert scale.vmin == 0.0
    assert scale.extend == "max"


@pytest.mark.parametrize("values", [np.array([np.nan, np.nan]), np.array([5.0, 5.0, 5.0])])
def test_color_scale_rejects_no_range(values: np.ndarray) -> None:
    """値が無い・すべて同じ値で色の範囲を作れない場合は止まる。"""
    with pytest.raises(ValueError):
        tpm.color_scale("ELEV_MEAN", values)


# ---- 題目・変数の一覧 ----


def test_panel_title_adds_unit_only_when_present() -> None:
    """単位のある変数は日本語名に単位を添え、無い変数は日本語名だけにする。"""
    assert tpm.panel_title("ROAD_DEN") == "道路密度（m/ha）"
    assert tpm.panel_title("NDVI") == "NDVI"


def test_panel_title_rejects_unknown_column() -> None:
    """対応表に無い列名は図に残さず止める。"""
    with pytest.raises(KeyError):
        tpm.panel_title("UNKNOWN")


def test_feature_lists_cover_all_labels() -> None:
    """付録の図は日本語名の対応表の全変数を 1 回ずつ含み、本文の 6 変数はその一部である。"""
    all_features = [feature for feature, _ in tpm.ALL_FEATURES]
    assert sorted(all_features) == sorted(FEATURE_LABELS)
    assert set(tpm.FEATURE_UNITS) == set(FEATURE_LABELS)
    assert len(tpm.MAIN_FEATURES) == 6
    scenarios = dict(tpm.ALL_FEATURES)
    # 本文の図は衛星＋公開GISデータの有効セルから描くため、その変数に限る
    assert all(scenarios[feature] == LIMITED for feature in tpm.MAIN_FEATURES)
    # NDWI だけは衛星データのみの有効セルから描く
    assert [f for f, s in tpm.ALL_FEATURES if s == SATELLITE_ONLY] == ["NDWI"]


def test_default_results_match_reproducibility_targets() -> None:
    """既定の結果 JSON が、再現性チェックの RQ2（300 m・全域）の対象と同じランを指す。"""
    targets_path = PROJECT_ROOT / "scripts" / "reproducibility_targets.json"
    targets = json.loads(targets_path.read_text(encoding="utf-8"))["targets"]
    references = {target["name"]: target["reference_results"] for target in targets}
    assert (
        tpm.DEFAULT_RESULTS_JSONS[SATELLITE_ONLY].as_posix()
        == (references["rq2_satellite_only_roi_300m"])
    )
    assert tpm.DEFAULT_RESULTS_JSONS[LIMITED].as_posix() == references["rq2_limited_roi_300m"]
    assert tpm.DEFAULT_RQ1_RESULTS_JSON.as_posix() == references["rq1_limited_roi_30m"]


# ---- 保存済み結果との照合・有効セルの読み込み ----


def test_expected_population_size_reads_feature_complete_stage() -> None:
    """有効セルの数は、抽出前の段階（feature_complete）の値を使う。"""
    results = {"filter_dropout": {"stages": {"feature_complete": 120, "sampled": 100}}}
    assert tpm.expected_population_size(results, Path("r.json")) == 120


def test_expected_population_size_rejects_missing_record() -> None:
    """記録が無い結果 JSON では止まる。"""
    with pytest.raises(ValueError, match="記録がありません"):
        tpm.expected_population_size({}, Path("r.json"))


def test_check_population_size_rejects_mismatch() -> None:
    """選んだ有効セルの数が保存済み結果と違うと止まる。"""
    tpm.check_population_size(pd.DataFrame({"a": [1, 2]}), 2, Path("r.json"))
    with pytest.raises(ValueError, match="一致しません"):
        tpm.check_population_size(pd.DataFrame({"a": [1, 2]}), 3, Path("r.json"))


DUMMY_DATASET = "data/output/datasets/dummy.gpkg"


def _write_results(
    path: Path,
    extra: dict[str, object],
    population_size: int,
    recorded_sha256: str | None = None,
) -> Path:
    """テスト用の結果 JSON と、その入力のデータセット（中身はダミー）を書く。

    データセットは結果 JSON と同じフォルダを ``data_root`` とみなした位置に置く。

    Args:
        path: 結果 JSON の書き出し先。
        extra: シナリオに固有の項目。
        population_size: 有効セルの数。
        recorded_sha256: 来歴に記録する SHA-256。``None`` ならダミーのデータセットの値。
    Returns:
        書き出したパス。
    """
    dataset = path.parent / DUMMY_DATASET
    dataset.parent.mkdir(parents=True, exist_ok=True)
    dataset.write_bytes(b"dummy dataset")
    sha256 = hashlib.sha256(b"dummy dataset").hexdigest()
    results = {
        "dataset_path": DUMMY_DATASET,
        "analysis_area": "roi",
        "lst_valid_ratio_threshold": 0.5,
        "required_mask_columns": ["IN_ANALYSIS_AREA", "VALID_SATELLITE_MASK"],
        "filter_dropout": {"stages": {"feature_complete": population_size}},
        "provenance": {
            "inputs": [{"path": DUMMY_DATASET, "sha256": recorded_sha256 or sha256}],
        },
        **extra,
    }
    path.write_text(json.dumps(results), encoding="utf-8")
    return path


def test_check_dataset_hash_accepts_recorded_input(tmp_path: Path) -> None:
    """来歴の SHA-256 と同じデータセットなら通る。"""
    results_path = _write_results(tmp_path / "r.json", {}, population_size=0)
    results = json.loads(results_path.read_text(encoding="utf-8"))
    tpm.check_dataset_hash(tmp_path / DUMMY_DATASET, results, results_path)


def test_check_dataset_hash_rejects_rebuilt_dataset(tmp_path: Path) -> None:
    """結果を出した後に作り直された（SHA-256 が違う）データセットでは止まる。"""
    results_path = _write_results(
        tmp_path / "r.json", {}, population_size=0, recorded_sha256="0" * 64
    )
    results = json.loads(results_path.read_text(encoding="utf-8"))
    with pytest.raises(ValueError, match="SHA-256 が異なる"):
        tpm.check_dataset_hash(tmp_path / DUMMY_DATASET, results, results_path)


def test_check_dataset_hash_rejects_missing_record(tmp_path: Path) -> None:
    """来歴にデータセットの記録が無い結果 JSON では止まる。"""
    results = {"dataset_path": DUMMY_DATASET, "provenance": {"inputs": []}}
    with pytest.raises(ValueError, match="記録がありません"):
        tpm.check_dataset_hash(tmp_path / DUMMY_DATASET, results, Path("r.json"))


def _rq1_results(order: list[str]) -> dict[str, object]:
    """平均絶対 SHAP を、与えた順に大きい値として持つ RQ1 の結果を作る。

    Args:
        order: 寄与の大きい順の列名。
    Returns:
        結果の辞書。
    """
    values = {feature: float(len(order) - rank) for rank, feature in enumerate(order)}
    return {"shap": {"mean_abs_shap": values}}


def test_check_main_features_accepts_same_members_in_other_order() -> None:
    """上位 6 変数の顔ぶれが同じなら、順が違っても通る（3 位と 4 位の入れ替わりなど）。"""
    order = [*reversed(tpm.MAIN_FEATURES), "BUILD_COV", "ROAD_DEN"]
    tpm.check_main_features(_rq1_results(order), Path("rq1.json"))


def test_check_main_features_rejects_changed_members() -> None:
    """上位 6 変数の顔ぶれが変わったら止まる。"""
    order = ["BUILD_COV", *tpm.MAIN_FEATURES]
    with pytest.raises(ValueError, match="一致しません"):
        tpm.check_main_features(_rq1_results(order), Path("rq1.json"))


def test_check_main_features_rejects_missing_record() -> None:
    """平均絶対 SHAP の記録が無い結果では止まる。"""
    with pytest.raises(ValueError, match="記録がありません"):
        tpm.check_main_features({}, Path("rq1.json"))


def test_load_valid_cells_passes_recorded_conditions_limited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """衛星＋公開GISデータでは、結果 JSON の条件で分析の関数を呼び、features の列を返す。"""
    calls: dict[str, object] = {}
    population = pd.DataFrame(
        {"lon": [1.0, 2.0], "lat": [3.0, 4.0], "NDVI": [0.1, 0.2], "LULC_BARE_COV": [0.0, 0.0]}
    )

    def fake_load(dataset_path: Path, population_sources: list[str], area: str) -> pd.DataFrame:
        calls["load"] = (dataset_path, population_sources, area)
        return population

    def fake_build(dataframe, filter_columns, threshold, mask_columns):  # noqa: ANN001, ANN202
        calls["build"] = (list(filter_columns), threshold, mask_columns)
        return type("Result", (), {"population": dataframe})()

    monkeypatch.setattr(tpm.analysis_rq3_limited, "load_scenario_dataset", fake_load)
    monkeypatch.setattr(tpm.analysis_rq3_limited, "build_valid_population", fake_build)
    results_path = _write_results(
        tmp_path / "limited.json",
        {
            "features": ["NDVI"],
            "population_sources": ["worldpop2020"],
            "filter_columns": ["NDVI", "LST"],
        },
        population_size=2,
    )
    cells = tpm.load_valid_cells(LIMITED, results_path, tmp_path)
    assert calls["load"] == (tmp_path / DUMMY_DATASET, ["worldpop2020"], "roi")
    assert calls["build"] == (["NDVI", "LST"], 0.5, ("IN_ANALYSIS_AREA", "VALID_SATELLITE_MASK"))
    # モデルに入れなかった列（定数で除いた裸地）は返さない
    assert list(cells.columns) == ["lon", "lat", "NDVI"]


def test_load_valid_cells_satellite_only_and_count_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """衛星データのみでも結果 JSON の条件を渡し、数が合わなければ止まる。"""
    calls: dict[str, object] = {}
    population = pd.DataFrame({"lon": [1.0], "lat": [3.0], "NDWI": [0.1]})

    def fake_load(dataset_path: Path, area: str) -> pd.DataFrame:
        calls["load"] = (dataset_path, area)
        return population

    def fake_build(dataframe, threshold, mask_columns):  # noqa: ANN001, ANN202
        calls["build"] = (threshold, mask_columns)
        return dataframe

    monkeypatch.setattr(tpm.analysis_rq3_satellite_only, "load_scenario_dataset", fake_load)
    monkeypatch.setattr(tpm.analysis_rq3_satellite_only, "build_valid_population", fake_build)
    good = _write_results(tmp_path / "ok.json", {"features": ["NDWI"]}, population_size=1)
    cells = tpm.load_valid_cells(SATELLITE_ONLY, good, tmp_path)
    assert list(cells.columns) == ["lon", "lat", "NDWI"]
    assert calls["build"] == (0.5, ("IN_ANALYSIS_AREA", "VALID_SATELLITE_MASK"))
    bad = _write_results(tmp_path / "ng.json", {"features": ["NDWI"]}, population_size=5)
    with pytest.raises(ValueError, match="一致しません"):
        tpm.load_valid_cells(SATELLITE_ONLY, bad, tmp_path)


def test_load_valid_cells_rejects_unknown_scenario(tmp_path: Path) -> None:
    """対応していないシナリオは止まる。"""
    results_path = _write_results(tmp_path / "r.json", {"features": []}, population_size=0)
    with pytest.raises(ValueError, match="シナリオ"):
        tpm.load_valid_cells("full", results_path, tmp_path)


# ---- 作図 ----


def test_build_parameter_figure_draws_panels_with_titles() -> None:
    """変数ごとに題目つきの地図とカラーバーを描き、余った枠は空にする。"""
    features = ["NDVI", "ROAD_DEN", "LULC_WATER_COV"]
    cells = _cells(features)
    panels = [(feature, cells) for feature in features]
    fig = tpm.build_parameter_figure(panels, (2, 2), (4.0, 4.0), _roi(), survey=_roi())
    try:
        titles = [ax.get_title() for ax in fig.axes if ax.get_title()]
        assert titles == ["NDVI", "道路密度（m/ha）", "水域の面積率"]
        # 地図 4 枠 + カラーバー 3 本
        assert len(fig.axes) == 7
        assert not fig.axes[3].axison
        legend_labels = [text.get_text() for text in fig.legends[0].get_texts()]
        assert legend_labels == ["ROI", "都心部", "有効セル外"]
    finally:
        plt.close(fig)


def test_build_parameter_figure_rejects_missing_feature_and_overflow() -> None:
    """有効セルの表に無い変数・枠に収まらない数の変数では止まる。"""
    cells = _cells(["NDVI"])
    with pytest.raises(ValueError, match="有効セルの表に無い"):
        tpm.build_parameter_figure([("NDBI", cells)], (1, 1), (2.0, 2.0), _roi())
    with pytest.raises(ValueError, match="収まりません"):
        tpm.build_parameter_figure([("NDVI", cells)] * 2, (1, 1), (2.0, 2.0), _roi())


# ---- 境界の読み込み ----


def test_load_boundary_reprojects_to_grid_crs(tmp_path: Path) -> None:
    """経緯度の境界を EPSG:5897 にそろえる。"""
    path = tmp_path / "roi.gpkg"
    gpd.GeoDataFrame(geometry=[box(105.7, 21.0, 105.8, 21.1)], crs="EPSG:4326").to_file(path)
    boundary = tpm.load_boundary(path)
    assert boundary.crs.to_epsg() == 5897


def test_load_boundary_rejects_missing_crs(tmp_path: Path) -> None:
    """座標系の無い境界は、取り違えた変換を避けるため止める。"""
    path = tmp_path / "roi.gpkg"
    gpd.GeoDataFrame(geometry=[box(0, 0, 1, 1)]).to_file(path)
    with pytest.raises(ValueError, match="座標系"):
        tpm.load_boundary(path)
