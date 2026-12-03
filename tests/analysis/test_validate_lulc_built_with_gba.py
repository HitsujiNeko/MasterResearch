"""src/analysis/validate_lulc_built_with_gba.py のテスト。

GBA 建物被覆率を基準に LULC の市街地率を評価するスクリプトを確かめる。

合成のパラメータテーブル（属性のみの GeoPackage）を一時ディレクトリに置き、テーブルの
結合・評価対象セルの選別・見落とし／過剰検出の数え方・回帰と捕捉率・階級別と区分別の
集計・出力ファイルを手計算の値と突き合わせる。
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.analysis.urban_params.config import resolve_table_path
from src.analysis.urban_params.tables import write_attribute_table
from src.analysis.validate_lulc_built_with_gba import (
    CATEGORY_LABELS,
    assign_building_bins,
    assign_categories,
    building_present_mask,
    evaluate_scale,
    load_scale_table,
    main,
    select_evaluation_cells,
    summarize_binary,
    summarize_bins,
    summarize_categories,
    summarize_continuous,
)

SCALE = 30


def _make_tables(params_dir: Path, scale: int = SCALE) -> pd.DataFrame:
    """6セル分の合成パラメータテーブルを書き出し、結合後に期待する表を返す。

    セルの役割:
    - 1: 両者とも市街地・建物あり
    - 2: GLC 農地・Esri 市街地・建物あり（散在住宅を想定）
    - 3: 両者とも農地・建物なし
    - 4: GLC 農地・Esri 市街地・建物なし（Esri の過剰検出）
    - 5: ROI 外
    - 6: ROI 内だが有効画素率が低い（ROI 境界）
    """
    cell_ids = np.arange(1, 7, dtype=np.int64)
    mask = pd.DataFrame({"cell_id": cell_ids, "IN_ANALYSIS_AREA": [1, 1, 1, 1, 0, 1]})
    building = pd.DataFrame(
        {
            "cell_id": cell_ids,
            "BUILD_COV": [0.4, 0.2, 0.0, 0.0, 0.3, 0.1],
            "BUILD_DEN": [1.0] * 6,
        }
    )
    glc = pd.DataFrame(
        {
            "cell_id": cell_ids,
            "LULC_BUILT_COV": [0.9, 0.1, 0.0, 0.2, 0.5, 0.5],
            "LULC_CROP_COV": [0.1, 0.9, 1.0, 0.8, 0.5, 0.5],
            "LULC_VALID_RATIO": [1.0, 1.0, 1.0, 1.0, 1.0, 0.5],
        }
    )
    esri = pd.DataFrame(
        {
            "cell_id": cell_ids,
            "LULC_BUILT_COV": [1.0, 0.7, 0.1, 0.6, 0.5, 0.5],
            "LULC_CROP_COV": [0.0, 0.3, 0.9, 0.4, 0.5, 0.5],
            "LULC_VALID_RATIO": [1.0, 1.0, 1.0, 1.0, 1.0, 1.0],
        }
    )
    for name, table in [
        ("mask_roi", mask),
        ("build_gba", building),
        ("lulc_glc2022", glc),
        ("lulc_esri2022", esri),
    ]:
        path = resolve_table_path("hanoi", scale, name, params_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        write_attribute_table(table, path, name)
    return mask


def test_load_scale_table_joins_and_prefixes_columns(tmp_path: Path) -> None:
    """4テーブルが cell_id で結合され、LULC の列に GLC_/ESRI_ の接頭辞が付くこと。"""
    _make_tables(tmp_path)
    table = load_scale_table(tmp_path, SCALE)
    assert len(table) == 6
    assert table.loc[table["cell_id"] == 2, "GLC_LULC_CROP_COV"].item() == pytest.approx(0.9)
    assert table.loc[table["cell_id"] == 2, "ESRI_LULC_BUILT_COV"].item() == pytest.approx(0.7)
    # 使わない列（BUILD_DEN）は持ち込まない
    assert "BUILD_DEN" not in table.columns


def test_load_scale_table_rejects_mismatched_cells(tmp_path: Path) -> None:
    """テーブル間で cell_id の集合が食い違うと例外になること（黙ってセルを落とさない）。"""
    _make_tables(tmp_path)
    path = resolve_table_path("hanoi", SCALE, "build_gba", tmp_path)
    shifted = pd.DataFrame({"cell_id": np.arange(2, 8, dtype=np.int64), "BUILD_COV": [0.0] * 6})
    write_attribute_table(shifted, path, "build_gba")
    with pytest.raises(ValueError, match="cell_id の集合"):
        load_scale_table(tmp_path, SCALE)


def test_load_scale_table_rejects_missing_column(tmp_path: Path) -> None:
    """必要な列（LULC_CROP_COV）が無いテーブルは例外になること。"""
    _make_tables(tmp_path)
    path = resolve_table_path("hanoi", SCALE, "lulc_esri2022", tmp_path)
    table = pd.DataFrame(
        {
            "cell_id": np.arange(1, 7, dtype=np.int64),
            "LULC_BUILT_COV": [0.0] * 6,
            "LULC_VALID_RATIO": [1.0] * 6,
        }
    )
    write_attribute_table(table, path, "lulc_esri2022")
    with pytest.raises(ValueError, match="LULC_CROP_COV"):
        load_scale_table(tmp_path, SCALE)


def test_select_evaluation_cells_counts_each_exclusion_once(tmp_path: Path) -> None:
    """ROI 外・有効画素率不足・欠測をそれぞれ1回だけ数え、残りを評価対象にすること。"""
    _make_tables(tmp_path)
    table = load_scale_table(tmp_path, SCALE)
    # ROI 内・有効画素率十分のセル 4 を欠測にする
    table.loc[table["cell_id"] == 4, "GLC_LULC_BUILT_COV"] = np.nan
    selected, counts = select_evaluation_cells(table)
    assert counts == {
        "total": 6,
        "outside_roi": 1,
        "low_valid_ratio": 1,
        "missing_value": 1,
        "evaluated": 3,
    }
    assert selected["cell_id"].tolist() == [1, 2, 3]


def test_select_evaluation_cells_valid_ratio_boundary() -> None:
    """有効画素率が下限ちょうどのセルは評価対象に含むこと（下限は「以上」）。"""
    table = pd.DataFrame(
        {
            "cell_id": [1, 2],
            "IN_ANALYSIS_AREA": [1, 1],
            "BUILD_COV": [0.1, 0.1],
            "GLC_LULC_BUILT_COV": [0.5, 0.5],
            "GLC_LULC_CROP_COV": [0.5, 0.5],
            "GLC_LULC_VALID_RATIO": [0.99, 0.989],
            "ESRI_LULC_BUILT_COV": [0.5, 0.5],
            "ESRI_LULC_CROP_COV": [0.5, 0.5],
            "ESRI_LULC_VALID_RATIO": [1.0, 1.0],
        }
    )
    selected, counts = select_evaluation_cells(table, min_valid_ratio=0.99)
    assert selected["cell_id"].tolist() == [1]
    assert counts["low_valid_ratio"] == 1


def test_building_present_mask_threshold_zero_means_positive() -> None:
    """閾値 0 は「0 より大きい」、それ以外は「閾値以上」で判定すること。"""
    values = np.array([0.0, 0.01, 0.05, 0.1])
    assert building_present_mask(values, 0.0).tolist() == [False, True, True, True]
    assert building_present_mask(values, 0.05).tolist() == [False, False, True, True]


def test_summarize_binary_counts_omission_and_commission() -> None:
    """見落とし・過剰検出のセル数と率が手計算と一致すること。"""
    building = np.array([0.4, 0.2, 0.0, 0.0, 0.03])
    built = np.array([0.9, 0.1, 0.0, 0.6, 0.0])
    result = summarize_binary(building, built, building_threshold=0.0)
    # 建物あり 3（0.4・0.2・0.03）のうち市街地でないもの 2（0.2・0.03）
    assert result["building_present_cells"] == 3
    assert result["omission_cells"] == 2
    assert result["omission_rate"] == pytest.approx(2 / 3)
    # 市街地 2（0.9・0.6）のうち建物なし 1
    assert result["built_cells"] == 2
    assert result["commission_cells"] == 1
    assert result["commission_rate"] == pytest.approx(1 / 2)

    # 閾値を上げても「建物なし」は 0 ちょうどのセルのまま（0.03 のセルは混ざらない）
    raised = summarize_binary(building, built, building_threshold=0.05)
    assert raised["building_present_cells"] == 2
    assert raised["building_absent_cells"] == 2
    assert raised["commission_cells"] == 1


def test_summarize_binary_zero_denominators_are_none() -> None:
    """建物ありのセル・市街地のセルが無いとき、率は None になること。"""
    result = summarize_binary(np.zeros(3), np.zeros(3), building_threshold=0.0)
    assert result["omission_rate"] is None
    assert result["commission_rate"] is None


def test_summarize_continuous_regression_and_capture() -> None:
    """回帰の傾き・切片・R²、平均の比、建物面積の捕捉率が手計算と一致すること。"""
    building = np.array([0.0, 0.1, 0.2, 0.3])
    # 市街地率 = 0.1 + 2 × 建物被覆率（完全な直線）
    built = 0.1 + 2 * building
    result = summarize_continuous(building, built)
    assert result["ols_slope"] == pytest.approx(2.0)
    assert result["ols_intercept"] == pytest.approx(0.1)
    assert result["ols_r_squared"] == pytest.approx(1.0)
    assert result["pearson_r"] == pytest.approx(1.0)
    assert result["built_to_building_mean_ratio"] == pytest.approx(0.4 / 0.15)
    # 市街地判定（0.5 以上）は 0.5・0.7 の2セル。建物面積 0.6 のうち 0.5 を捕捉
    assert result["building_area_capture_ratio"] == pytest.approx(0.5 / 0.6)


def test_summarize_continuous_constant_and_empty_inputs() -> None:
    """定数系列・空配列では相関と回帰が None になり、NaN を返さないこと。"""
    constant = summarize_continuous(np.array([0.1, 0.2]), np.array([0.5, 0.5]))
    assert constant["pearson_r"] is None
    assert constant["ols_slope"] is None

    empty = summarize_continuous(np.array([]), np.array([]))
    assert empty["cell_count"] == 0
    assert empty["building_cov_mean"] is None
    assert empty["building_area_capture_ratio"] is None


def test_assign_building_bins_boundaries() -> None:
    """0 ちょうどは最初の階級、境界値は右閉区間で下側の階級、1 超は最上位に入ること。"""
    bins = assign_building_bins(pd.Series([0.0, 0.05, 0.0500001, 0.3, 1.0000001]))
    assert bins.astype(str).tolist() == [
        "0",
        "(0, 0.05]",
        "(0.05, 0.1]",
        "(0.2, 0.3]",
        "(0.3, 1]",
    ]


def test_summarize_bins_values() -> None:
    """階級ごとのセル数・建物被覆率の平均・市街地率の平均・市街地判定の割合が手計算と一致すること。"""
    table = pd.DataFrame(
        {
            "BUILD_COV": [0.0, 0.0, 0.02, 0.15, 0.25],
            "GLC_LULC_BUILT_COV": [0.0, 0.6, 0.1, 0.4, 0.8],
            "ESRI_LULC_BUILT_COV": [0.2, 0.9, 0.7, 0.5, 1.0],
        }
    )
    result = summarize_bins(table, 90).set_index("building_cov_bin")
    assert (result["scale_m"] == 90).all()

    zero = result.loc["0"]
    assert zero["cells"] == 2
    assert zero["building_cov_mean"] == pytest.approx(0.0)
    assert zero["glc_built_cov_mean"] == pytest.approx(0.3)
    assert zero["glc_built_cell_share"] == pytest.approx(0.5)
    assert zero["esri_built_cell_share"] == pytest.approx(0.5)

    low = result.loc["(0, 0.05]"]
    assert low["cells"] == 1
    assert low["glc_built_cell_share"] == pytest.approx(0.0)
    assert low["esri_built_cell_share"] == pytest.approx(1.0)

    # 0.5 ちょうどは市街地と判定する（閾値は「以上」）
    assert result.loc["(0.1, 0.2]", "esri_built_cell_share"] == pytest.approx(1.0)
    assert result.loc["(0.1, 0.2]", "glc_built_cell_share"] == pytest.approx(0.0)

    # セルの無い階級も行を残し、セル数 0・値は NaN とする
    empty = result.loc["(0.05, 0.1]"]
    assert empty["cells"] == 0
    assert pd.isna(empty["glc_built_cov_mean"])
    assert pd.isna(empty["esri_built_cell_share"])


def test_evaluate_scale_glc_vs_esri_correlation() -> None:
    """GLC と Esri の市街地率同士の相関が、両系列から直接求めた値と一致すること。"""
    table = pd.DataFrame(
        {
            "BUILD_COV": [0.0, 0.1, 0.2, 0.4],
            "GLC_LULC_BUILT_COV": [0.0, 0.2, 0.6, 0.9],
            "ESRI_LULC_BUILT_COV": [0.3, 0.5, 0.7, 1.0],
        }
    )
    result = evaluate_scale(table, 30)
    expected = np.corrcoef(table["GLC_LULC_BUILT_COV"], table["ESRI_LULC_BUILT_COV"])[0, 1]
    assert result["scale_m"] == 30
    assert result["glc_vs_esri_built_cov"]["pearson_r"] == pytest.approx(expected)
    assert set(result["by_source"]) == {"glc", "esri"}
    assert len(result["by_source"]["glc"]["binary"]) == 3


def test_assign_categories_priority_order() -> None:
    """区分は上から順に判定し、0.5 ちょうどで複数に当てはまるセルは先の区分に入ること。"""
    table = pd.DataFrame(
        {
            "GLC_LULC_BUILT_COV": [0.0, 0.9, 0.9, 0.0, 0.5, 0.3],
            "GLC_LULC_CROP_COV": [0.9, 0.1, 0.1, 1.0, 0.5, 0.3],
            "ESRI_LULC_BUILT_COV": [0.7, 0.8, 0.2, 0.0, 0.5, 0.3],
            "ESRI_LULC_CROP_COV": [0.3, 0.2, 0.8, 1.0, 0.5, 0.3],
        }
    )
    assert assign_categories(table).tolist() == [
        "glc_crop_esri_built",
        "both_built",
        "glc_built_esri_other",
        "both_crop",
        "glc_crop_esri_built",
        "other",
    ]


def test_summarize_categories_shares(tmp_path: Path) -> None:
    """区分ごとのセル数・建物被覆率・建物面積の割合が手計算と一致し、空の区分は NaN になること。"""
    _make_tables(tmp_path)
    selected, _ = select_evaluation_cells(load_scale_table(tmp_path, SCALE))
    result = summarize_categories(selected, SCALE).set_index("category")
    assert list(result.index) == list(CATEGORY_LABELS)

    target = result.loc["glc_crop_esri_built"]
    # セル 2（建物 0.2）とセル 4（建物 0）
    assert target["cells"] == 2
    assert target["building_cov_mean"] == pytest.approx(0.1)
    assert target["building_present_share"] == pytest.approx(0.5)
    assert target["building_area_share"] == pytest.approx(0.2 / 0.6)
    assert result.loc["both_built", "building_area_share"] == pytest.approx(0.4 / 0.6)
    assert result.loc["other", "cells"] == 0
    assert pd.isna(result.loc["other", "building_cov_mean"])


def test_main_writes_outputs(tmp_path: Path) -> None:
    """main() がサマリー JSON（来歴つき）と CSV 2つを書き出し、指標が入力と対応すること。"""
    params_dir = tmp_path / "params"
    output_dir = tmp_path / "out"
    _make_tables(params_dir)
    main(
        [
            "--params-dir",
            str(params_dir),
            "--scales",
            str(SCALE),
            "--output-dir",
            str(output_dir),
            "--label",
            "test",
        ]
    )
    summary = json.loads(
        (output_dir / "lulc_built_vs_gba_test_summary.json").read_text(encoding="utf-8")
    )
    scale_result = summary["scales"][0]
    assert scale_result["cell_counts"]["evaluated"] == 4
    # 評価対象 4 セル: 建物 [0.4, 0.2, 0, 0]、GLC 市街地 [0.9, 0.1, 0, 0.2]
    glc_binary = scale_result["by_source"]["glc"]["binary"][0]
    assert glc_binary["omission_cells"] == 1
    assert glc_binary["commission_cells"] == 0
    # Esri 市街地 [1.0, 0.7, 0.1, 0.6]: 見落とし 0・過剰検出 1（セル 4）
    esri_binary = scale_result["by_source"]["esri"]["binary"][0]
    assert esri_binary["omission_cells"] == 0
    assert esri_binary["commission_cells"] == 1
    assert scale_result["by_source"]["esri"]["continuous"][
        "building_area_capture_ratio"
    ] == pytest.approx(1.0)
    assert "provenance" in summary

    bins = pd.read_csv(output_dir / "lulc_built_vs_gba_test_bins.csv", encoding="utf-8")
    assert bins["cells"].sum() == 4
    categories = pd.read_csv(output_dir / "lulc_built_vs_gba_test_categories.csv", encoding="utf-8")
    assert categories["cells"].sum() == 4
