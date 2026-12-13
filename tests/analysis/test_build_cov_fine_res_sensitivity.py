"""build_cov_fine_res_sensitivity.py（建物被覆率の補助解像度の感度分析）のテスト。

小さな合成の建物テーブル・建物ポリゴン・results.json で、差の要約・取りこぼしの数え方・
厳密な被覆率（重なる建物の和集合を含む）・精度と希釈係数・建物の変数の割合・CLI 引数の
検証を手計算の値と突き合わせる。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import pytest
import shapely
from pyproj import CRS, Transformer

import src.analysis.build_cov_fine_res_sensitivity as sensitivity
from src.analysis.urban_params.grid import build_grid
from src.analysis.urban_params.io import LayerResource
from src.common.geo_metadata import BBox

ANALYSIS_CRS = CRS.from_epsg(5897)


def write_table(path: Path, table: pd.DataFrame) -> Path:
    """ジオメトリを持たない属性テーブルを GeoPackage に書く。

    Args:
        path: 出力先。
        table: 書く表。

    Returns:
        Path: 書いたファイルのパス。
    """
    pyogrio.write_dataframe(table, path, layer=path.stem, driver="GPKG")
    return path


def build_table(cell_ids: list[int], **columns: list[float]) -> pd.DataFrame:
    """建物の 4 列を持つ表を作る（指定しない列は 0 で埋める）。

    Args:
        cell_ids: セル ID。
        **columns: 列名 -> 値。

    Returns:
        pd.DataFrame: `cell_id` と建物の 4 列。
    """
    table = pd.DataFrame({"cell_id": np.asarray(cell_ids, dtype=np.int64)})
    for name in sensitivity.BUILDING_COLUMNS:
        values = columns.get(name, [0.0] * len(cell_ids))
        table[name] = np.asarray(values, dtype=np.float32)
    return table


def make_resource(path: Path, layer: str) -> LayerResource:
    """解析用 CRS（EPSG:5897）のままの建物レイヤを指す `LayerResource` を作る。

    Args:
        path: GeoPackage のパス。
        layer: レイヤ名。

    Returns:
        LayerResource: 元の CRS と解析用 CRS が同じレイヤ。
    """
    identity = Transformer.from_crs(ANALYSIS_CRS, ANALYSIS_CRS, always_xy=True)
    return LayerResource(path, layer, ANALYSIS_CRS, ANALYSIS_CRS, identity, identity)


# ---------------------------------------------------------------------------
# compare-tables
# ---------------------------------------------------------------------------


def test_summarize_column_difference_matches_hand_calculation() -> None:
    """差（比較 − 基準）の統計を両方が有限のセルで求め、欠測の食い違いを数える。"""
    baseline = np.array([0.0, 1 / 9, 2 / 9, np.nan, np.nan])
    variant = np.array([0.0, 4 / 36, 10 / 36, np.nan, 3.0])

    summary = sensitivity.summarize_column_difference(baseline, variant)

    difference = np.array([0.0, 0.0, 10 / 36 - 8 / 36])
    assert summary["n_cells"] == 5
    assert summary["n_both_finite"] == 3
    assert summary["n_nan_baseline"] == 2
    assert summary["n_nan_variant"] == 1
    assert summary["n_nan_mismatch"] == 1
    assert summary["n_identical"] == 3  # 有限で一致する 2 セル + 両方欠測の 1 セル
    assert summary["all_identical"] is False
    assert summary["mean_difference"] == pytest.approx(difference.mean())
    assert summary["sd_difference"] == pytest.approx(difference.std(ddof=1))
    assert summary["max_abs_difference"] == pytest.approx(2 / 36)
    assert summary["var_baseline"] == pytest.approx(np.var([0.0, 1 / 9, 2 / 9], ddof=1))
    assert summary["n_unique_variant"] == 3


def test_summarize_column_difference_reports_identical_tables() -> None:
    """欠測の位置も値も同じなら `all_identical` を真にする。"""
    values = np.array([0.0, 0.5, np.nan])

    summary = sensitivity.summarize_column_difference(values, values.copy())

    assert summary["all_identical"] is True
    assert summary["max_abs_difference"] == 0.0


def test_count_coverage_dropouts_counts_density_without_coverage() -> None:
    """`BUILD_DEN > 0` かつ `BUILD_COV = 0` のセルを数え、割合を求める。"""
    density = np.array([0.0, 11.1, 22.2, 11.1, 0.0])
    coverage = np.array([0.0, 0.0, 0.3, 0.0, 0.1])

    summary = sensitivity.count_coverage_dropouts(density, coverage)

    assert summary == {
        "n_density_positive": 3,
        "n_density_positive_coverage_zero": 2,
        "share": pytest.approx(2 / 3),
    }


def test_count_coverage_dropouts_handles_no_buildings() -> None:
    """建物のあるセルが無いときは割合を None にする。"""
    summary = sensitivity.count_coverage_dropouts(np.zeros(3), np.zeros(3))

    assert summary["share"] is None


def test_align_tables_rejects_different_cells() -> None:
    """セルの集合が違う表どうしは突き合わせない。"""
    baseline = build_table([1, 2, 3])
    variant = build_table([1, 2, 4])

    with pytest.raises(ValueError, match="セルが一致しません"):
        sensitivity.align_tables(baseline, variant, sensitivity.BUILDING_COLUMNS)


def test_read_attribute_table_rejects_duplicate_cell_ids(tmp_path: Path) -> None:
    """cell_id が重複する表は読まない。"""
    path = write_table(tmp_path / "dup.gpkg", build_table([1, 1]))

    with pytest.raises(ValueError, match="重複"):
        sensitivity.read_attribute_table(path, sensitivity.BUILDING_COLUMNS)


def test_run_compare_tables_summarizes_scopes(tmp_path: Path) -> None:
    """ROI 全セルと有効域のセルのそれぞれで差と取りこぼしを集計し、結果を保存する。"""
    baseline = write_table(
        tmp_path / "base.gpkg",
        build_table([3, 1, 2], BUILD_COV=[0.0, 1 / 9, 0.0], BUILD_DEN=[11.1, 11.1, 0.0]),
    )
    variant = write_table(
        tmp_path / "var.gpkg",
        build_table([1, 2, 3], BUILD_COV=[4 / 36, 0.0, 1 / 36], BUILD_DEN=[11.1, 0.0, 11.1]),
    )
    mask = write_table(
        tmp_path / "mask.gpkg",
        pd.DataFrame({"cell_id": [1, 2, 3], "IN_ANALYSIS_AREA": np.array([1, 1, 0], np.int16)}),
    )

    result_path = sensitivity.run_compare_tables(baseline, variant, mask, "test", tmp_path / "out")

    result = json.loads(result_path.read_text(encoding="utf-8"))
    roi_all = result["scopes"]["roi_all"]
    assert roi_all["columns"]["BUILD_COV"]["max_abs_difference"] == pytest.approx(1 / 36)
    assert roi_all["coverage_dropouts"]["baseline"]["n_density_positive_coverage_zero"] == 1
    assert roi_all["coverage_dropouts"]["variant"]["n_density_positive_coverage_zero"] == 0
    in_area = result["scopes"]["in_analysis_area"]
    assert in_area["columns"]["BUILD_COV"]["n_cells"] == 2
    assert in_area["coverage_dropouts"]["baseline"]["n_density_positive"] == 1
    assert result["tables_identical"] is False
    table = pd.read_csv(tmp_path / "out" / "test_table_comparison.csv", encoding="utf-8")
    assert set(table["scope"]) == {"roi_all", "in_analysis_area"}
    assert len(table) == 2 * len(sensitivity.BUILDING_COLUMNS)


def test_run_compare_tables_detects_identical_tables(tmp_path: Path) -> None:
    """同じ内容の表（行の順序だけ違う）は一致とみなす。"""
    table = build_table([1, 2], BUILD_COV=[0.5, 0.0], BUILD_H_MEAN=[3.0, np.nan])
    baseline = write_table(tmp_path / "base.gpkg", table)
    variant = write_table(tmp_path / "var.gpkg", table.iloc[::-1])
    mask = write_table(
        tmp_path / "mask.gpkg",
        pd.DataFrame({"cell_id": [1, 2], "IN_ANALYSIS_AREA": np.array([1, 1], np.int16)}),
    )

    result_path = sensitivity.run_compare_tables(baseline, variant, mask, "same", tmp_path / "out")

    assert json.loads(result_path.read_text(encoding="utf-8"))["tables_identical"] is True


# ---------------------------------------------------------------------------
# test-area
# ---------------------------------------------------------------------------


def test_build_cell_polygons_follows_row_major_order() -> None:
    """セルのポリゴンは上の行から、各行は左の列から並ぶ（compute() の配列と同じ順）。"""
    grid = build_grid(BBox(0.0, 0.0, 60.0, 30.0), ANALYSIS_CRS, 30.0, 10.0)

    polygons = sensitivity.build_cell_polygons(grid)

    assert grid.coarse_shape == (1, 2)
    assert shapely.bounds(polygons).tolist() == [[0.0, 0.0, 30.0, 30.0], [30.0, 0.0, 60.0, 30.0]]


def test_compute_exact_coverage_dissolves_overlaps() -> None:
    """重なる建物は和集合にしてから面積を求める（重なりを二重に数えない）。"""
    cells = shapely.box([0.0, 10.0], [0.0, 0.0], [10.0, 20.0], [10.0, 10.0])
    # 1 つ目のセルの左半分と、セルの境界をまたぐ建物が 1 m 幅で重なる
    building_a = shapely.box(0.0, 0.0, 5.0, 10.0)
    building_b = shapely.box(4.0, 0.0, 14.0, 5.0)

    coverage, summary = sensitivity.compute_exact_coverage(
        np.array([building_a, building_b]), cells
    )

    # 1 つ目のセル: 50 + (6 x 5 = 30) − 重なり (1 x 5 = 5) = 75 m²、2 つ目: 4 x 5 = 20 m²
    assert coverage == pytest.approx([0.75, 0.20])
    assert summary["footprint_area_sum_m2"] == pytest.approx(100.0)
    assert summary["union_area_m2"] == pytest.approx(95.0)
    assert summary["overlap_share"] == pytest.approx(0.05)


def test_compute_exact_coverage_repairs_invalid_and_skips_non_polygons() -> None:
    """自己交差のポリゴンは修復して使い、線や欠測は除く。"""
    cells = shapely.box([0.0], [0.0], [10.0], [10.0])
    bowtie = shapely.Polygon([(0, 0), (10, 10), (10, 0), (0, 10)])
    line = shapely.LineString([(0, 0), (10, 10)])

    coverage, summary = sensitivity.compute_exact_coverage(
        np.array([bowtie, line, None], dtype=object), cells
    )

    assert coverage == pytest.approx([0.5])
    assert summary["n_polygons"] == 2


def test_extract_polygons_splits_nested_collections() -> None:
    """修復で GeometryCollection の中にマルチポリゴンが入っても、その面を失わない。"""
    # 蝶ネクタイの末尾に線のひげが付いた自己交差ポリゴン。修復すると
    # GeometryCollection(MultiPolygon, LineString) になる
    spiked_bowtie = shapely.Polygon([(0, 0), (10, 10), (10, 0), (0, 10), (0, 0), (-2, 0), (0, 0)])
    repaired = shapely.make_valid(spiked_bowtie)
    assert repaired.geom_type == "GeometryCollection"
    assert "MultiPolygon" in [part.geom_type for part in shapely.get_parts(repaired)]

    polygons = sensitivity.extract_polygons(np.array([spiked_bowtie], dtype=object))

    assert len(polygons) == 2
    assert set(shapely.get_type_id(polygons)) == {shapely.GeometryType.POLYGON}
    assert shapely.area(polygons).sum() == pytest.approx(50.0)


def test_summarize_accuracy_matches_hand_calculation() -> None:
    """誤差は実装 − 厳密で、λ̂ は Cov(厳密, 実装) / Var(実装) とする。"""
    exact = np.array([0.0, 0.1, 0.5, 0.9])
    approx = np.array([0.0, 0.0, 5 / 9, 1.0])

    summary = sensitivity.summarize_accuracy(exact, approx)

    error = approx - exact
    assert summary["mean_bias"] == pytest.approx(error.mean())
    assert summary["error_sd"] == pytest.approx(error.std(ddof=1))
    assert summary["pearson"] == pytest.approx(np.corrcoef(exact, approx)[0, 1])
    assert summary["lambda_direct"] == pytest.approx(
        np.cov(exact, approx, ddof=1)[0, 1] / approx.var(ddof=1)
    )
    assert summary["n_exact_positive_approx_zero"] == 1
    assert summary["n_unique_approx"] == 3


def test_dilution_factor_matches_documented_value() -> None:
    """λ = 1 − 誤差分散 / 観測分散（誤差 SD 0.083・分散 0.032 で約 0.785）。"""
    assert sensitivity.dilution_factor(0.083, 0.032029606) == pytest.approx(0.785, abs=5e-4)


def test_dilution_factor_rejects_non_positive_variance() -> None:
    """観測分散が 0 のときは λ を求めない。"""
    with pytest.raises(ValueError, match="正"):
        sensitivity.dilution_factor(0.1, 0.0)


def test_compute_implemented_coverage_uses_buildings_compute(tmp_path: Path) -> None:
    """補助解像度 5 m では 10 m より細かい被覆率になる（14 m 四方の建物）。"""
    layer = "buildings"
    subset = gpd.GeoDataFrame(
        {"height": [6.0], "var": [1.0]},
        geometry=[shapely.box(0.0, 16.0, 14.0, 30.0)],
        crs=ANALYSIS_CRS,
    )
    resource = make_resource(tmp_path / "unused.gpkg", layer)
    bbox = BBox(0.0, 0.0, 30.0, 30.0)

    fine10 = sensitivity.compute_implemented_coverage(
        subset, resource, build_grid(bbox, ANALYSIS_CRS, 30.0, 10.0), tmp_path
    )
    fine5 = sensitivity.compute_implemented_coverage(
        subset, resource, build_grid(bbox, ANALYSIS_CRS, 30.0, 5.0), tmp_path
    )

    # fine 10 m のセル中心 (5, 25) の 1 個、5 m のセル中心は 3 x 3 = 9 個を覆う
    assert fine10 == pytest.approx([1 / 9])
    assert fine5 == pytest.approx([9 / 36])


def test_run_test_area_writes_accuracy_and_lambda(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """テスト領域の建物で厳密値と実装値を比べ、ROI の表があれば λ も求める。"""
    layer = "buildings"
    origin_x = sensitivity.TEST_AREA_BBOX.minx
    top_y = sensitivity.TEST_AREA_BBOX.maxy
    buildings_frame = gpd.GeoDataFrame(
        {"height": [6.0, 9.0], "var": [1.0, 1.0]},
        geometry=[
            shapely.box(origin_x, top_y - 14.0, origin_x + 14.0, top_y),
            shapely.box(origin_x + 40.0, top_y - 50.0, origin_x + 70.0, top_y - 35.0),
        ],
        crs=ANALYSIS_CRS,
    )
    building_path = tmp_path / "buildings.gpkg"
    buildings_frame.to_file(building_path, layer=layer, driver="GPKG")
    monkeypatch.setattr(
        sensitivity,
        "get_layer_resource",
        lambda city_cfg, key, analysis_crs: make_resource(building_path, layer),
    )
    roi_table = write_table(
        tmp_path / "roi.gpkg", build_table([1, 2, 3, 4], BUILD_COV=[0.0, 0.1, 0.5, 0.9])
    )

    result_path = sensitivity.run_test_area([10.0, 5.0], 30.0, {5.0: roi_table}, tmp_path / "out")

    result = json.loads(result_path.read_text(encoding="utf-8"))
    assert result["test_area"]["n_buildings"] == 2
    assert result["test_area"]["coarse_shape"] == [70, 70]
    assert result["accuracy"]["5"]["mean_abs_error"] < result["accuracy"]["10"]["mean_abs_error"]
    assert "lambda_roi_variance" not in result["accuracy"]["10"]
    expected = sensitivity.dilution_factor(
        result["accuracy"]["5"]["error_sd"], np.var([0.0, 0.1, 0.5, 0.9], ddof=1)
    )
    assert result["accuracy"]["5"]["lambda_roi_variance"] == pytest.approx(expected, rel=1e-6)
    cells = pd.read_csv(tmp_path / "out" / "test_area_cells.csv", encoding="utf-8")
    assert list(cells.columns) == ["row", "col", "exact", "approx_fine10", "approx_fine5"]
    assert cells.loc[0, "exact"] == pytest.approx(196 / 900)


# ---------------------------------------------------------------------------
# compare-runs
# ---------------------------------------------------------------------------


def build_result(tmp_path: Path, name: str, r2_shift: float, cov_shap: float) -> Path:
    """比較用の最小限の results.json と fold 別指標 CSV を書く。

    Args:
        tmp_path: 出力先の一時ディレクトリ。
        name: ファイル名の接頭辞。
        r2_shift: R² に加える値（差の検算用）。
        cov_shap: BUILD_COV の平均 |SHAP|。

    Returns:
        Path: results.json のパス。
    """
    folds_path = tmp_path / f"{name}_folds.csv"
    pd.DataFrame(
        {
            "fold": [1, 2],
            "train_size": [80, 80],
            "test_size": [20, 20],
            "linear_r2": [0.70 + r2_shift, 0.72 + r2_shift],
            "linear_rmse": [1.2, 1.3],
            "linear_mae": [0.9, 1.0],
            "rf_r2": [0.80 + r2_shift, 0.82 + r2_shift],
            "rf_rmse": [1.0, 1.1],
            "rf_mae": [0.7, 0.8],
        }
    ).to_csv(folds_path, index=False, encoding="utf-8")
    importance = {"NDVI": 2.0, "BUILD_COV": cov_shap, "BUILD_DEN": 0.5}
    metrics = {"r2": 0.8 + r2_shift, "rmse": 1.0, "mae": 0.7}
    result: dict[str, Any] = {
        "dataset_path": f"data/output/datasets/{name}.gpkg",
        "features": ["NDVI", "BUILD_COV", "BUILD_DEN"],
        "train_size": 80,
        "test_size": 20,
        "evaluation_cells": {"digest": "abc"},
        "run_parameters": {"random_state": 42, "rf_trees": 300},
        "random_split": {
            "linear_regression": {
                "metrics": metrics,
                "standardized_coefficients": {"NDVI": -0.5, "BUILD_COV": 0.2, "BUILD_DEN": 0.1},
            },
            "random_forest": {
                "metrics": metrics,
                "feature_importance": importance,
                "permutation_importance": importance,
            },
        },
        "spatial_cv": {
            "linear_regression": {"r2_mean": 0.71 + r2_shift, "rmse_mean": 1.25, "mae_mean": 0.95},
            "random_forest": {"r2_mean": 0.81 + r2_shift, "rmse_mean": 1.05, "mae_mean": 0.75},
            "outputs": {"fold_metrics_csv": str(folds_path)},
        },
        "shap": {"mean_abs_shap": importance},
        "filter_dropout": {"target_distribution": {"after": {"mean": 32.0, "std": 2.6}}},
    }
    result_path = tmp_path / f"{name}_results.json"
    result_path.write_text(json.dumps(result), encoding="utf-8")
    return result_path


def test_run_test_area_rejects_single_cell(tmp_path: Path) -> None:
    """セルが 1 個になる解像度は、建物を読む前・出力を作る前に拒否する。"""
    output_dir = tmp_path / "out"

    with pytest.raises(ValueError, match="2 個以上"):
        sensitivity.run_test_area([10.0, 5.0], 2100.0, {}, output_dir)

    assert not output_dir.exists()


def test_summarize_feature_group_share_matches_hand_calculation() -> None:
    """建物の変数の寄与・順位と、全変数の合計に占める割合を求める。"""
    summary = sensitivity.summarize_feature_group_share(
        {"NDVI": 2.0, "BUILD_COV": 1.0, "BUILD_DEN": 1.0, "ELEV": 0.0}
    )

    assert summary["total"] == pytest.approx(4.0)
    assert summary["group_share"] == pytest.approx(0.5)
    assert summary["features"]["BUILD_COV"] == {"value": 1.0, "rank": 2, "share": 0.25}
    assert summary["features"]["BUILD_DEN"]["rank"] == 3


def test_summarize_feature_group_share_rejects_missing_group() -> None:
    """接頭辞に当たる変数が無いときはエラーにする。"""
    with pytest.raises(ValueError, match="BUILD_"):
        sensitivity.summarize_feature_group_share({"NDVI": 1.0})


def test_run_compare_runs_reports_building_share(tmp_path: Path) -> None:
    """評価指標の差（比較 − 基準）と、建物の変数の SHAP の割合の変化を出す。"""
    baseline = build_result(tmp_path, "baseline", r2_shift=0.0, cov_shap=0.5)
    variant = build_result(tmp_path, "variant", r2_shift=0.01, cov_shap=1.5)

    result_path = sensitivity.run_compare_runs(baseline, variant, tmp_path / "out")

    result = json.loads(result_path.read_text(encoding="utf-8"))
    rf_r2 = next(
        row
        for row in result["comparison"]["metrics"]
        if row["evaluation"] == "spatial_cv"
        and row["model"] == "random_forest"
        and row["metric"] == "r2_mean"
    )
    assert rf_r2["difference"] == pytest.approx(0.01)
    share = result["building_shap_share"]
    assert share["baseline"]["group_share"] == pytest.approx(1.0 / 3.0)
    assert share["variant"]["group_share"] == pytest.approx(2.0 / 4.0)
    assert share["group_share_difference"] == pytest.approx(0.5 - 1.0 / 3.0)
    table = pd.read_csv(tmp_path / "out" / "run_comparison_building_share.csv", encoding="utf-8")
    assert len(table) == 4


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_parse_arguments_maps_roi_tables_to_fine_resolution() -> None:
    """--roi-table は補助解像度 -> パスの辞書にする。"""
    args = sensitivity.parse_arguments(
        ["test-area", "--output-dir", "out", "--roi-table", "5", "a.gpkg"]
    )

    assert args.fine_res == [10.0, 5.0]
    assert args.roi_table == {5.0: Path("a.gpkg")}


@pytest.mark.parametrize(
    "extra",
    [
        ["--roi-table", "20", "a.gpkg"],
        ["--roi-table", "abc", "a.gpkg"],
        ["--roi-table", "5", "a.gpkg", "--roi-table", "5.0", "b.gpkg"],
        ["--fine-res", "5", "5"],
    ],
)
def test_parse_arguments_rejects_invalid_test_area_options(extra: list[str]) -> None:
    """--fine-res に無い・数値でない・重複する補助解像度を拒否する。"""
    with pytest.raises(SystemExit):
        sensitivity.parse_arguments(["test-area", "--output-dir", "out", *extra])


def test_parse_arguments_requires_runs_for_compare_runs() -> None:
    """compare-runs では基準・比較のランの指定を必須にする。"""
    with pytest.raises(SystemExit):
        sensitivity.parse_arguments(["compare-runs", "--output-dir", "out"])


@pytest.mark.parametrize(
    ("argv", "runner", "expected_args"),
    [
        (
            [
                "compare-tables",
                "--baseline",
                "base.gpkg",
                "--variant",
                "variant.gpkg",
                "--mask",
                "mask.gpkg",
                "--label",
                "fine10_vs_fine5",
                "--output-dir",
                "out",
            ],
            "run_compare_tables",
            (
                Path("base.gpkg"),
                Path("variant.gpkg"),
                Path("mask.gpkg"),
                "fine10_vs_fine5",
                Path("out"),
            ),
        ),
        (
            [
                "test-area",
                "--fine-res",
                "10",
                "5",
                "--roi-table",
                "5",
                "a.gpkg",
                "--output-dir",
                "out",
            ],
            "run_test_area",
            ([10.0, 5.0], 30.0, {5.0: Path("a.gpkg")}, Path("out")),
        ),
        (
            ["compare-runs", "--baseline", "b.json", "--variant", "v.json", "--output-dir", "out"],
            "run_compare_runs",
            (Path("b.json"), Path("v.json"), Path("out")),
        ),
    ],
)
def test_main_dispatches_subcommand_and_prints_result_without_provenance(
    argv: list[str],
    runner: str,
    expected_args: tuple[Any, ...],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """main() はサブコマンドに対応する run_* に引数を渡し、来歴を除いた結果 JSON を出す。"""
    result_path = tmp_path / "results.json"
    result_path.write_text(
        json.dumps({"label": "dummy", "provenance": {"commit": "abc"}}), encoding="utf-8"
    )
    calls: list[tuple[str, tuple[Any, ...]]] = []

    def make_fake(name: str):
        """呼ばれた run_* の名前と引数を記録し、用意した結果 JSON のパスを返す関数を作る。"""

        def fake(*args: Any) -> Path:
            calls.append((name, args))
            return result_path

        return fake

    for name in ("run_compare_tables", "run_test_area", "run_compare_runs"):
        monkeypatch.setattr(sensitivity, name, make_fake(name))
    monkeypatch.setattr(sensitivity, "configure_logging", lambda: None)

    sensitivity.main(argv)

    assert calls == [(runner, expected_args)]
    printed = json.loads(capsys.readouterr().out)
    assert printed == {"label": "dummy"}
