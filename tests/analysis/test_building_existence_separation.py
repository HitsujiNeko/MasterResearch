"""src/analysis/building_existence_separation.py のテスト。

対象は、建物の有無の判定の見逃しの診断と、建物の有無の 3 構成の比較である。

実データ（GBA の建物約 300 万件・ROI 約 374 万セル）での診断は動作確認手順で扱い、
ここでは小さい合成データで、候補セルの列挙・交差面積の集計・見逃しの分類・3 構成の
比較の結線を確かめる。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import shapely
from pyproj import CRS

from src.analysis import building_existence_separation as separation
from src.analysis.urban_params.canonical_grid import make_cell_id

RES_M = 30.0


def footprint_of(polygons: list[shapely.Geometry], chunk_size: int = 100) -> dict[int, float]:
    """ポリゴンの交差面積を求め、cell_id -> 面積の辞書にする。"""
    frame = separation.accumulate_footprint_area(
        np.array(polygons, dtype=object), RES_M, 0.0, 0.0, chunk_size
    )
    return dict(zip(frame["cell_id"], frame["footprint_area_m2"], strict=True))


# ---------------------------------------------------------------------------
# diagnose-misses
# ---------------------------------------------------------------------------


def test_enumerate_candidate_cells_covers_bounding_box() -> None:
    """外接矩形が重なるセルを、建物ごとに行・列の直積で列挙する。"""
    bounds = np.array(
        [
            [5.0, 5.0, 15.0, 15.0],  # セル (0, 0) に収まる
            [25.0, 35.0, 65.0, 45.0],  # 列 0〜2・行 1 の 3 セル
        ]
    )

    building, rows, cols = separation.enumerate_candidate_cells(bounds, RES_M, 0.0, 0.0)

    assert building.tolist() == [0, 1, 1, 1]
    assert rows.tolist() == [0, 1, 1, 1]
    assert cols.tolist() == [0, 0, 1, 2]


def test_enumerate_candidate_cells_uses_north_positive_rows_and_origin() -> None:
    """行は北向きを正とし、原点からの絶対インデックスで数える。"""
    bounds = np.array([[905.0, 935.0, 910.0, 965.0]])

    _, rows, cols = separation.enumerate_candidate_cells(bounds, RES_M, 900.0, 900.0)

    assert rows.tolist() == [1, 2]
    assert cols.tolist() == [0, 0]


def test_compute_cell_footprint_area_splits_buildings_across_cells() -> None:
    """セルをまたぐ建物は交差面積で分け、重なった建物は二重に数える。"""
    polygons = [
        shapely.box(5.0, 5.0, 15.0, 15.0),  # セル (0, 0) に 100 m²
        shapely.box(25.0, 5.0, 35.0, 15.0),  # セル (0, 0)・(0, 1) に 50 m² ずつ
        shapely.box(5.0, 5.0, 15.0, 15.0),  # 1 棟目と重なる（二重に数える）
    ]

    areas = footprint_of(polygons)

    assert areas == pytest.approx({make_cell_id(0, 0): 250.0, make_cell_id(0, 1): 50.0})


def test_compute_cell_footprint_area_drops_edge_only_candidates() -> None:
    """外接矩形の辺がセル境界に乗るだけの隣セルは、交差面積 0 として除く。"""
    areas = footprint_of([shapely.box(20.0, 0.0, 30.0, 30.0)])

    assert areas == pytest.approx({make_cell_id(0, 0): 300.0})


def test_compute_cell_footprint_area_handles_polygon_shape() -> None:
    """外接矩形ではなく建物の形で交差面積を求める（三角形の建物）。"""
    triangle = shapely.Polygon([(20.0, 0.0), (40.0, 0.0), (20.0, 20.0)])

    areas = footprint_of([triangle])

    # x = 30 の線で分けると、左側 10 × (20 + 10) / 2 = 150、右側 10 × 10 / 2 = 50
    assert areas == pytest.approx({make_cell_id(0, 0): 150.0, make_cell_id(0, 1): 50.0})


def test_accumulate_footprint_area_does_not_depend_on_chunk_size() -> None:
    """建物を分けて処理しても、セルごとの合計は変わらない。"""
    polygons = [
        shapely.box(5.0, 5.0, 15.0, 15.0),
        shapely.box(25.0, 25.0, 35.0, 35.0),
        shapely.box(10.0, 10.0, 70.0, 20.0),
    ]

    assert footprint_of(polygons, chunk_size=1) == pytest.approx(footprint_of(polygons))


def test_accumulate_footprint_area_handles_no_buildings() -> None:
    """建物が無ければ空の表を返す。"""
    frame = separation.accumulate_footprint_area(np.array([], dtype=object), RES_M, 0.0, 0.0)

    assert frame.empty
    assert list(frame.columns) == ["cell_id", "footprint_area_m2"]


def test_accumulate_footprint_area_rejects_non_positive_chunk() -> None:
    """件数の指定が正でなければ止める。"""
    with pytest.raises(ValueError, match="chunk_size"):
        separation.accumulate_footprint_area(np.array([], dtype=object), RES_M, 0.0, 0.0, 0)


def test_classify_building_existence_counts_each_category() -> None:
    """BUILD_EXISTS の内訳・誤検出・見逃し・極小の交差と、見逃しの面積の分布を数える。"""
    cells = pd.DataFrame(
        {
            "cell_id": [1, 2, 3, 4, 5, 6, 7],
            "BUILD_COV": [0.5, 0.2, 0.0, 0.0, 0.0, 0.0, np.nan],
            "BUILD_DEN": [3.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0],
        }
    )
    footprint = pd.DataFrame(
        {
            "cell_id": [1, 2, 4, 5, 8],
            "footprint_area_m2": [400.0, 30.0, 90.0, 0.005, 50.0],
        }
    )

    summary = separation.classify_building_existence(
        cells, footprint, min_overlap_area_m2=0.01, cell_area_m2=900.0
    )

    assert summary["cell_count"] == 7
    assert summary["undetermined_cell_count"] == 1
    assert summary["exists_cell_count"] == 3
    assert summary["coverage_and_density_positive"] == 1
    assert summary["coverage_positive_density_zero"] == 1
    assert summary["coverage_zero_density_positive"] == 1
    assert summary["no_building_cell_count"] == 3
    # データセットに無いセル（8）は数えない
    assert summary["footprint_cell_count"] == 4
    assert summary["footprint_cell_count_above_min_area"] == 3
    # セル 3 は建物ありだが交差面積 0
    assert summary["false_positive_count"] == 1
    assert summary["miss_count"] == 1
    assert summary["miss_share_of_no_building"] == pytest.approx(1 / 3)
    assert summary["tiny_overlap_count"] == 1
    assert summary["miss_area_m2"]["q50"] == pytest.approx(90.0)
    assert summary["miss_area_share_of_cell"]["max"] == pytest.approx(0.1)


def test_classify_building_existence_without_misses_gives_none() -> None:
    """見逃しが無ければ面積の分布は None（JSON に書ける形）にする。"""
    cells = pd.DataFrame({"cell_id": [1], "BUILD_COV": [0.0], "BUILD_DEN": [0.0]})
    footprint = pd.DataFrame({"cell_id": [], "footprint_area_m2": []})

    summary = separation.classify_building_existence(cells, footprint, 0.01, 900.0)

    assert summary["miss_count"] == 0
    assert set(summary["miss_area_m2"].values()) == {None}
    assert json.loads(json.dumps(summary, allow_nan=False)) == summary


def test_run_diagnose_misses_rejects_scale_mismatch(tmp_path: Path) -> None:
    """データセットのファイル名の解像度と --scale が違えば、建物を読む前に止める。"""
    dataset = tmp_path / "dataset_limited_20220906_032358_hanoi_90m.gpkg"
    dataset.write_bytes(b"")

    with pytest.raises(ValueError, match="scale"):
        separation.run_diagnose_misses({"fine10": dataset}, tmp_path / "out", scale=30)

    assert not (tmp_path / "out").exists()


def test_read_building_polygons_projects_and_splits_multipolygons(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """建物レイヤを解析用 CRS に投影し、マルチポリゴンを構成ポリゴンに分けて返す。"""
    single = shapely.box(105.800, 21.020, 105.8005, 21.0205)
    multi = shapely.MultiPolygon(
        [
            shapely.box(105.810, 21.030, 105.8105, 21.0305),
            shapely.box(105.820, 21.040, 105.8205, 21.0405),
        ]
    )
    layer_path = tmp_path / "buildings.gpkg"
    gpd.GeoDataFrame({"name": ["a", "b"]}, geometry=[single, multi], crs="EPSG:4326").to_file(
        layer_path, layer="buildings", driver="GPKG"
    )
    monkeypatch.setattr(
        separation,
        "get_layer_resource",
        lambda config, key, crs: SimpleNamespace(
            path=layer_path, layer_name="buildings", source_crs=CRS.from_epsg(4326)
        ),
    )
    analysis_crs = CRS.from_epsg(5897)

    polygons, record = separation.read_building_polygons(analysis_crs)

    assert polygons.size == 3
    assert record["layer"] == "buildings"
    assert record["n_features"] == 2
    assert record["n_polygons"] == 3
    expected = gpd.GeoSeries([single], crs="EPSG:4326").to_crs(analysis_crs).iloc[0]
    # 投影後の座標（m 単位）で、面積と重心が一致する
    assert polygons[0].area == pytest.approx(expected.area, rel=1e-6)
    assert polygons[0].centroid.distance(expected.centroid) < 1e-3
    assert polygons[0].area > 1000.0


def test_load_scope_cells_separates_roi_and_valid_population(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ROI の全セルはデータセットのまま、有効母集団は主結果と同じ条件で絞って返す。"""
    frame = pd.DataFrame(
        {
            "cell_id": [1, 2, 3],
            "BUILD_COV": [0.1, 0.0, 0.3],
            "BUILD_DEN": [1.0, 0.0, 2.0],
            "LST_MEAN": [30.0, 31.0, 32.0],
        }
    )
    calls: dict[str, Any] = {}

    def fake_load(path: Path, sources: list[str], analysis_area: str) -> pd.DataFrame:
        calls["load"] = (path, list(sources), analysis_area)
        return frame

    def fake_population(dataframe: pd.DataFrame, **kwargs: Any) -> SimpleNamespace:
        calls["population"] = kwargs
        return SimpleNamespace(population=dataframe.iloc[[0, 2]])

    monkeypatch.setattr(separation.limited, "load_scenario_dataset", fake_load)
    monkeypatch.setattr(separation.limited, "build_valid_population", fake_population)

    scopes = separation.load_scope_cells(tmp_path / "dataset.gpkg")

    assert set(scopes) == {separation.SCOPE_ROI, separation.SCOPE_POPULATION}
    for cells in scopes.values():
        assert list(cells.columns) == ["cell_id", "BUILD_COV", "BUILD_DEN"]
    assert scopes[separation.SCOPE_ROI]["cell_id"].tolist() == [1, 2, 3]
    assert scopes[separation.SCOPE_POPULATION]["cell_id"].tolist() == [1, 3]
    assert calls["load"][1:] == (
        list(separation.limited.DEFAULT_POPULATION_SOURCES),
        separation.ANALYSIS_AREA_ROI,
    )
    assert (
        calls["population"]["lst_valid_ratio_threshold"]
        == separation.DEFAULT_LST_VALID_RATIO_THRESHOLD
    )


def test_run_diagnose_misses_writes_csv_and_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """正常系では、データセットと範囲ごとの集計を CSV と結果 JSON に書く。"""
    dataset = tmp_path / "dataset_limited_20220906_032358_hanoi_30m.gpkg"
    dataset.write_bytes(b"dataset")
    building_layer = tmp_path / "buildings.gpkg"
    building_layer.write_bytes(b"buildings")
    monkeypatch.setattr(
        separation,
        "read_building_polygons",
        lambda crs: (
            np.array([], dtype=object),
            {
                "path": building_layer.as_posix(),
                "layer": "buildings",
                "n_features": 1,
                "n_polygons": 1,
            },
        ),
    )
    # セル 2 は建物がかかるのに BUILD_EXISTS = 0（見逃し）、セル 1 は BUILD_EXISTS = 1
    monkeypatch.setattr(
        separation,
        "accumulate_footprint_area",
        lambda *args: pd.DataFrame({"cell_id": [1, 2], "footprint_area_m2": [400.0, 50.0]}),
    )
    roi = pd.DataFrame(
        {"cell_id": [1, 2, 3], "BUILD_COV": [0.4, 0.0, 0.0], "BUILD_DEN": [1.0, 0.0, 0.0]}
    )
    monkeypatch.setattr(
        separation,
        "load_scope_cells",
        lambda path: {separation.SCOPE_ROI: roi, separation.SCOPE_POPULATION: roi.iloc[[0, 2]]},
    )

    result_path = separation.run_diagnose_misses({"fine10": dataset}, tmp_path / "out", scale=30)

    table = pd.read_csv(tmp_path / "out" / "building_existence_misses.csv", encoding="utf-8")
    assert sorted(zip(table["dataset"], table["scope"], strict=True)) == [
        ("fine10", separation.SCOPE_ROI),
        ("fine10", separation.SCOPE_POPULATION),
    ]
    result = json.loads(result_path.read_text(encoding="utf-8"))
    assert result["datasets"]["fine10"][separation.SCOPE_ROI]["miss_count"] == 1
    assert result["datasets"]["fine10"][separation.SCOPE_POPULATION]["miss_count"] == 0
    assert result["buildings"]["footprint_cells_total"] == 2
    assert "provenance" in result


# ---------------------------------------------------------------------------
# compare-runs
# ---------------------------------------------------------------------------

BASE_FEATURES = ["BUILD_COV", "BUILD_DEN", "BUILD_H_MEAN", "NDVI"]


def build_result(
    tmp_path: Path,
    role: str,
    features: list[str],
    r2_shift: float = 0.0,
    digest: str | None = "abc",
    mode: str | None = None,
) -> Path:
    """比較用の最小限の results.json と fold 別指標 CSV を書く。

    Args:
        tmp_path: 出力先の一時ディレクトリ。
        role: 役割（baseline・flag・stratify）。ファイル名と既定の構成に使う。
        features: 説明変数。
        r2_shift: fold ごとの R² に加える値（差の検算用）。
        digest: 評価セルのダイジェスト（None なら評価セルを使わないラン）。
        mode: 記録する構成（既定は役割に対応する値）。

    Returns:
        Path: results.json のパス。
    """
    folds_path = tmp_path / f"{role}_folds.csv"
    pd.DataFrame(
        {
            "fold": [0, 1, 2],
            "train_size": [80, 80, 80],
            "test_size": [20, 20, 20],
            "linear_r2": [0.60 + r2_shift, 0.62 + r2_shift, 0.64 + r2_shift],
            "linear_rmse": [1.2, 1.3, 1.4],
            "linear_mae": [0.9, 1.0, 1.1],
            "rf_r2": [0.70 + r2_shift, 0.72 + 2 * r2_shift, 0.74],
            "rf_rmse": [1.0, 1.1, 1.2],
            "rf_mae": [0.7, 0.8, 0.9],
        }
    ).to_csv(folds_path, index=False, encoding="utf-8")
    importance = {name: float(index + 1) for index, name in enumerate(features)}
    coefficients = {
        name: (-1.0) ** index * 0.1 * (index + 1) for index, name in enumerate(features)
    }
    metrics = {"r2": 0.7 + r2_shift, "rmse": 1.0, "mae": 0.7}
    vif = {name: 2.0 for name in features}
    if "BUILD_EXISTS" in features:
        vif["BUILD_EXISTS"] = 12.5
    result: dict[str, Any] = {
        "scenario": "Limited",
        "dataset_path": "data/output/datasets/dataset_limited_20220906_032358_hanoi_30m.gpkg",
        "variable_set": "both",
        "building_height_mode": "mean",
        "water_index_mode": "none",
        "population_sources": ["worldpop2020"],
        "lst_valid_ratio_threshold": 0.5,
        "require_valid_gis_mask": False,
        "analysis_area": "roi",
        "building_existence_mode": mode or separation.CONFIGURATION_MODES[role],
        "requested_features": features,
        "features": features,
        "dropped_constant_features": [],
        "sample_size": 100,
        "train_size": 80,
        "test_size": 20,
        "evaluation_cells": None if digest is None else {"digest": digest},
        "building_existence": {"mode": role},
        "run_parameters": {
            "random_state": 42,
            "rf_trees": 300,
            "requested_sample_size": 100,
            "scale_m": 30,
            "random_split_test_fraction": 0.2,
            "rf_min_samples_leaf": 5,
            "permutation_n_repeats": 10,
            "requested_shap_sample_size": 2000,
            "requested_shap_background_size": 500,
        },
        "random_split": {
            "linear_regression": {"metrics": metrics, "standardized_coefficients": coefficients},
            "random_forest": {
                "metrics": metrics,
                "feature_importance": importance,
                "permutation_importance": importance,
            },
        },
        "spatial_cv": {
            "cv_splits": 5,
            "block_definition": {"block_size_m": 2700, "n_blocks": 500},
            "linear_regression": {"r2_mean": 0.62 + r2_shift, "rmse_mean": 1.3, "mae_mean": 1.0},
            "random_forest": {"r2_mean": 0.72 + r2_shift, "rmse_mean": 1.1, "mae_mean": 0.8},
            "outputs": {"fold_metrics_csv": str(folds_path)},
        },
        "shap": {"mean_abs_shap": importance},
        "vif": vif,
        "vif_non_finite_features": [],
    }
    result_path = tmp_path / f"{role}_results.json"
    result_path.write_text(json.dumps(result), encoding="utf-8")
    return result_path


def build_three_results(tmp_path: Path) -> dict[str, Path]:
    """ベースライン・フラグ投入・層別の 3 ランの結果を書く。"""
    flag_features = ["BUILD_COV", "BUILD_DEN", "BUILD_H_MEAN", "BUILD_EXISTS", "NDVI"]
    return {
        "baseline": build_result(tmp_path, "baseline", BASE_FEATURES),
        "flag": build_result(tmp_path, "flag", flag_features, r2_shift=0.01),
        "stratify": build_result(tmp_path, "stratify", BASE_FEATURES, r2_shift=-0.2, digest=None),
    }


def test_run_compare_runs_pairs_baseline_and_flag(tmp_path: Path) -> None:
    """ベースラインとフラグ投入は fold ごとの差を取り、層別は値を並べるだけにする。"""
    paths = build_three_results(tmp_path)

    result_path = separation.run_compare_runs(paths, tmp_path / "out")

    result = json.loads(result_path.read_text(encoding="utf-8"))
    paired = result["baseline_vs_flag"]["spatial_cv_paired"]["metrics"]
    assert paired["linear_r2"]["mean_difference"] == pytest.approx(0.01)
    # rf_r2 の差は fold ごとに 0.01・0.02・0
    assert paired["rf_r2"]["mean_difference"] == pytest.approx(0.01)
    assert paired["rf_r2"]["corrected"] is not None
    assert result["baseline_vs_flag"]["evaluation_cells_digest"] == "abc"
    stratify_rf = next(
        row
        for row in result["metrics"]
        if row["configuration"] == "stratify"
        and row["evaluation"] == "spatial_cv"
        and row["model"] == "random_forest"
        and row["metric"] == "r2_mean"
    )
    assert stratify_rf["value"] == pytest.approx(0.52)
    assert result["sample"]["stratify"]["evaluation_cells_digest"] is None


def test_run_compare_runs_lists_importance_vif_and_building_share(tmp_path: Path) -> None:
    """3 構成の寄与・VIF・建物の変数の SHAP の割合と、建物の変数の標準化係数を並べる。"""
    paths = build_three_results(tmp_path)

    result_path = separation.run_compare_runs(paths, tmp_path / "out")

    result = json.loads(result_path.read_text(encoding="utf-8"))
    importance = pd.read_csv(
        tmp_path / "out" / "configuration_comparison_importance.csv", encoding="utf-8"
    )
    shap = importance[importance["family"] == "shap_mean_abs"]
    assert set(shap["configuration"]) == {"baseline", "flag", "stratify"}
    assert len(shap[shap["configuration"] == "flag"]) == 5
    flag_ranks = shap[shap["configuration"] == "flag"].set_index("feature")["rank"]
    assert flag_ranks["NDVI"] == 1
    assert result["vif"]["flag"]["above_threshold"] == ["BUILD_EXISTS"]
    assert result["vif"]["baseline"]["above_threshold"] == []
    assert result["vif"]["flag"]["building"]["BUILD_EXISTS"] == pytest.approx(12.5)
    assert "BUILD_EXISTS" in result["building_shap_share"]["flag"]["features"]
    # BUILD_ 系 4 変数の寄与 1+2+3+4 = 10 が合計 15 に占める割合
    assert result["building_shap_share"]["flag"]["group_share"] == pytest.approx(10 / 15)
    assert result["building_coefficients"]["flag"]["BUILD_H_MEAN"] == pytest.approx(0.3)
    assert "NDVI" not in result["building_coefficients"]["baseline"]
    for key in ("metrics", "importance", "vif", "folds", "building_share"):
        assert (tmp_path / "out" / f"configuration_comparison_{key}.csv").is_file()


def test_load_configuration_results_rejects_wrong_mode(tmp_path: Path) -> None:
    """役割と記録された構成が違う結果（取り違え）は止める。"""
    paths = build_three_results(tmp_path)
    paths["flag"] = build_result(tmp_path, "flag", BASE_FEATURES, mode="none")

    with pytest.raises(ValueError, match="flag の結果の構成"):
        separation.load_configuration_results(paths)


def test_load_configuration_results_rejects_unexpected_flag_features(tmp_path: Path) -> None:
    """フラグ投入の変数がベースラインに BUILD_EXISTS を足したものでなければ止める。"""
    paths = build_three_results(tmp_path)
    paths["flag"] = build_result(tmp_path, "flag", ["BUILD_EXISTS", "NDVI"])

    with pytest.raises(ValueError, match="BUILD_EXISTS を足したもの"):
        separation.load_configuration_results(paths)


def test_load_configuration_results_accepts_run_specific_constant_drops(tmp_path: Path) -> None:
    """分散0で除いた列がランごとに違っても、要求した列が対応していれば受け入れる。

    共通の評価標本では定数で除かれた列が、建物ありセルの層では残る場合と、
    フラグ投入の標本で BUILD_EXISTS 自体が定数で除かれた場合。
    """
    paths = build_three_results(tmp_path)
    update_result(
        paths["baseline"],
        features=["BUILD_COV", "BUILD_DEN", "BUILD_H_MEAN"],
        dropped_constant_features=["NDVI"],
    )
    update_result(
        paths["flag"],
        features=["BUILD_COV", "BUILD_DEN", "BUILD_H_MEAN"],
        dropped_constant_features=["BUILD_EXISTS", "NDVI"],
    )

    results = separation.load_configuration_results(paths)

    assert results["stratify"]["features"] == BASE_FEATURES


def test_load_configuration_results_rejects_different_datasets(tmp_path: Path) -> None:
    """データセットが違う組（10 m 版と 5 m 版の取り違え）は止める。"""
    paths = build_three_results(tmp_path)
    stratify = json.loads(paths["stratify"].read_text(encoding="utf-8"))
    stratify["dataset_path"] = "data/output/datasets/other.gpkg"
    paths["stratify"].write_text(json.dumps(stratify), encoding="utf-8")

    with pytest.raises(ValueError, match="dataset_path"):
        separation.load_configuration_results(paths)


def update_result(path: Path, **changes: Any) -> None:
    """results.json の最上位の項目を書き換える。"""
    result = json.loads(path.read_text(encoding="utf-8"))
    result.update(changes)
    path.write_text(json.dumps(result), encoding="utf-8")


def update_nested(path: Path, keys: tuple[str, ...], value: Any) -> None:
    """results.json の入れ子の項目を 1 つだけ書き換える（ほかの項目は残す）。"""
    result = json.loads(path.read_text(encoding="utf-8"))
    target = result
    for key in keys[:-1]:
        target = target[key]
    target[keys[-1]] = value
    path.write_text(json.dumps(result), encoding="utf-8")


def test_load_configuration_results_rejects_different_run_conditions(tmp_path: Path) -> None:
    """層別だけ人口のデータが違う組（取り違え）は止める。"""
    paths = build_three_results(tmp_path)
    update_result(paths["stratify"], population_sources=["landscan2020"])

    with pytest.raises(ValueError, match="population_sources が揃っていません"):
        separation.load_configuration_results(paths)


def test_load_configuration_results_rejects_different_run_parameters(tmp_path: Path) -> None:
    """層別だけ葉の最小サンプル数の値が違う組は止める。"""
    paths = build_three_results(tmp_path)
    update_nested(paths["stratify"], ("run_parameters", "rf_min_samples_leaf"), 1)

    with pytest.raises(ValueError, match="rf_min_samples_leaf が揃っていません"):
        separation.load_configuration_results(paths)


def test_load_configuration_results_rejects_different_spatial_cv(tmp_path: Path) -> None:
    """層別だけ空間 CV のブロックサイズが違う組は止める（層別は評価セルを使わない）。"""
    paths = build_three_results(tmp_path)
    update_nested(paths["stratify"], ("spatial_cv", "block_definition", "block_size_m"), 5400)

    with pytest.raises(ValueError, match="block_size_m が揃っていません"):
        separation.load_configuration_results(paths)


def test_load_configuration_results_rejects_missing_condition(tmp_path: Path) -> None:
    """3 構成のすべてで実行条件が記録されていなければ、素通りさせずに止める。"""
    paths = build_three_results(tmp_path)
    for path in paths.values():
        result = json.loads(path.read_text(encoding="utf-8"))
        del result["variable_set"]
        path.write_text(json.dumps(result), encoding="utf-8")

    with pytest.raises(ValueError, match="variable_set がありません"):
        separation.load_configuration_results(paths)


def test_load_configuration_results_checks_stratify_features(tmp_path: Path) -> None:
    """層別の要求した変数はベースラインと同じで、使った変数は除いた列の記録と合う。"""
    paths = build_three_results(tmp_path)
    update_result(
        paths["stratify"],
        requested_features=["BUILD_COV", "BUILD_H_MEAN", "NDVI"],
        features=["BUILD_COV", "BUILD_H_MEAN", "NDVI"],
    )

    with pytest.raises(ValueError, match="層別の要求した説明変数"):
        separation.load_configuration_results(paths)

    # 要求した列はそろっていても、除いた列の記録が無いまま列が減っていれば止める
    update_result(paths["stratify"], requested_features=BASE_FEATURES)
    with pytest.raises(ValueError, match="stratify の説明変数が"):
        separation.load_configuration_results(paths)

    update_result(paths["stratify"], dropped_constant_features=["BUILD_DEN"])

    assert separation.load_configuration_results(paths)["stratify"]["features"] == [
        "BUILD_COV",
        "BUILD_H_MEAN",
        "NDVI",
    ]


def test_compare_baseline_and_flag_requires_same_cells(tmp_path: Path) -> None:
    """評価セルのダイジェストが違えば、対応のある差を取らずに止める。"""
    baseline = json.loads(build_result(tmp_path, "baseline", BASE_FEATURES).read_text("utf-8"))
    flag_path = build_result(tmp_path, "flag", [*BASE_FEATURES, "BUILD_EXISTS"], digest="xyz")
    flag = json.loads(flag_path.read_text("utf-8"))

    with pytest.raises(ValueError, match="evaluation_cells.digest"):
        separation.compare_baseline_and_flag(baseline, flag)


def test_compare_baseline_and_flag_requires_evaluation_cells(tmp_path: Path) -> None:
    """評価セルを使わないランは、対応のある差の対象にしない。"""
    baseline = json.loads(
        build_result(tmp_path, "baseline", BASE_FEATURES, digest=None).read_text("utf-8")
    )
    flag = json.loads(build_result(tmp_path, "flag", BASE_FEATURES).read_text("utf-8"))

    with pytest.raises(ValueError, match="共通の評価セル"):
        separation.compare_baseline_and_flag(baseline, flag)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_parse_arguments_maps_datasets_to_labels() -> None:
    """--dataset はラベル -> パスの辞書にする。"""
    args = separation.parse_arguments(
        [
            "diagnose-misses",
            "--dataset",
            "fine10",
            "a.gpkg",
            "--dataset",
            "fine5",
            "b.gpkg",
            "--output-dir",
            "out",
        ]
    )

    assert args.dataset == {"fine10": Path("a.gpkg"), "fine5": Path("b.gpkg")}
    assert args.min_overlap_area == pytest.approx(0.01)
    assert args.scale == 30


@pytest.mark.parametrize(
    "extra",
    [
        ["--dataset", "fine10", "b.gpkg"],
        ["--min-overlap-area", "-1"],
        ["--chunk-size", "0"],
    ],
)
def test_parse_arguments_rejects_invalid_diagnose_options(extra: list[str]) -> None:
    """ラベルの重複・負の面積の下限・正でない件数は拒否する。"""
    with pytest.raises(SystemExit):
        separation.parse_arguments(
            ["diagnose-misses", "--dataset", "fine10", "a.gpkg", "--output-dir", "out", *extra]
        )


def test_parse_arguments_requires_three_runs() -> None:
    """compare-runs は 3 構成の結果をすべて求める。"""
    with pytest.raises(SystemExit):
        separation.parse_arguments(
            ["compare-runs", "--baseline", "a.json", "--flag", "b.json", "--output-dir", "out"]
        )


def test_main_prints_result_without_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """main は compare-runs を実行し、来歴を除いた結果を標準出力に出す。"""
    paths = build_three_results(tmp_path)
    monkeypatch.setattr(separation, "configure_logging", lambda: None)

    separation.main(
        [
            "compare-runs",
            "--baseline",
            str(paths["baseline"]),
            "--flag",
            str(paths["flag"]),
            "--stratify",
            str(paths["stratify"]),
            "--output-dir",
            str(tmp_path / "out"),
        ]
    )

    printed = json.loads(capsys.readouterr().out)
    assert "provenance" not in printed
    assert "baseline_vs_flag" in printed
