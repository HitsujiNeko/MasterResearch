"""src/analysis/compare_excluded_features.py のテスト。

実データの 4 構成の比較は動作確認手順で扱い、ここでは小さい合成の results.json で、
組の検査・差と寄与の集計・判断の基準・出力の結線を確かめる。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from src.analysis import compare_excluded_features as target

# A の平均絶対 SHAP（合計 4.0）。Permutation 重要度は 1/10 の値にする
BASE_SHAP = {
    "BUILD_COV": 0.1,
    "BUILD_DEN": 0.05,
    "BUILD_H_MEAN": 0.05,
    "ROAD_DEN": 0.02,
    "NDVI": 0.78,
    "NDBI": 2.0,
    "LULC_BUILT_COV": 1.0,
}
# D の平均絶対 SHAP。建物は 0.2 → 0.6（3 倍）、道路は 0.02 → 0.03（1.5 倍）
D_SHAP = {
    "BUILD_COV": 0.4,
    "BUILD_DEN": 0.1,
    "BUILD_H_MEAN": 0.1,
    "ROAD_DEN": 0.03,
    "NDVI": 1.5,
}


def write_result(tmp_path: Path, role: str, shap: dict[str, float], r2_shift: float = 0.0) -> Path:
    """比較用の最小限の results.json と fold 別指標 CSV を書く。

    Args:
        tmp_path: 出力先の一時ディレクトリ。
        role: 構成（A〜D）。
        shap: 変数 -> 平均絶対 SHAP（キーの並びを説明変数の並びにする）。
        r2_shift: fold ごとの RF の R² に加える値（差の検算用）。

    Returns:
        Path: results.json のパス。
    """
    folds_path = tmp_path / f"{role}_folds.csv"
    pd.DataFrame(
        {
            "fold": [0, 1, 2],
            "train_size": [80, 80, 80],
            "test_size": [20, 20, 20],
            "linear_r2": [0.60, 0.62, 0.64],
            "linear_rmse": [1.2, 1.3, 1.4],
            "linear_mae": [0.9, 1.0, 1.1],
            "rf_r2": [0.70 + r2_shift, 0.72 + 2 * r2_shift, 0.74 + 3 * r2_shift],
            "rf_rmse": [1.0, 1.1, 1.2],
            "rf_mae": [0.7, 0.8, 0.9],
        }
    ).to_csv(folds_path, index=False, encoding="utf-8")
    features = list(shap)
    metrics = {"r2": 0.7, "rmse": 1.0, "mae": 0.7}
    cv_metrics = {"r2_mean": 0.7, "rmse_mean": 1.1, "mae_mean": 0.8}
    result: dict[str, Any] = {
        "scenario": "Limited",
        "dataset_path": "data/output/datasets/dataset_limited_20220906_032358_hanoi_30m.gpkg",
        "variable_set": "both",
        "building_height_mode": "mean",
        "building_existence_mode": "none",
        "water_index_mode": "none",
        "population_sources": ["worldpop2020"],
        "lst_valid_ratio_threshold": 0.5,
        "require_valid_gis_mask": False,
        "analysis_area": "roi",
        "excluded_features": list(target.CONFIGURATION_EXCLUSIONS[role]),
        "requested_features": features,
        "features": features,
        "dropped_constant_features": [],
        "train_size": 80,
        "test_size": 20,
        "evaluation_cells": {"digest": "abc"},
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
            "linear_regression": {
                "metrics": metrics,
                "standardized_coefficients": {name: -value for name, value in shap.items()},
            },
            "random_forest": {
                "metrics": metrics,
                "feature_importance": shap,
                "permutation_importance": {name: value / 10 for name, value in shap.items()},
            },
        },
        "spatial_cv": {
            "cv_splits": 3,
            "block_definition": {"block_size_m": 2700},
            "linear_regression": cv_metrics,
            "random_forest": cv_metrics,
            "outputs": {"fold_metrics_csv": str(folds_path)},
        },
        "shap": {"mean_abs_shap": shap},
        "vif": dict.fromkeys(features, 2.0),
    }
    path = tmp_path / f"{role}_results.json"
    path.write_text(json.dumps(result), encoding="utf-8")
    return path


def write_four_results(tmp_path: Path) -> dict[str, Path]:
    """A〜D の結果を書く（B・C は A から 1 変数を除き、残りの寄与は A と同じ）。"""
    return {
        "A": write_result(tmp_path, "A", BASE_SHAP),
        "B": write_result(
            tmp_path, "B", {name: value for name, value in BASE_SHAP.items() if name != "NDBI"}
        ),
        "C": write_result(
            tmp_path,
            "C",
            {name: value for name, value in BASE_SHAP.items() if name != "LULC_BUILT_COV"},
        ),
        "D": write_result(tmp_path, "D", D_SHAP, r2_shift=-0.01),
    }


def update_result(path: Path, **changes: Any) -> None:
    """results.json の最上位の項目を書き換える。"""
    result = json.loads(path.read_text(encoding="utf-8"))
    result.update(changes)
    path.write_text(json.dumps(result), encoding="utf-8")


def test_run_comparison_summarizes_difference_contribution_and_judgement(tmp_path: Path) -> None:
    """説明力の差・変数群ごとの寄与・判断・寄与の移動が、手計算の値と一致する。"""
    result_path = target.run_comparison(write_four_results(tmp_path), tmp_path / "out")

    result = json.loads(result_path.read_text(encoding="utf-8"))
    # D の rf_r2 の差は fold ごとに −0.01・−0.02・−0.03
    paired = result["spatial_cv_paired"]["D"]["metrics"]["rf_r2"]
    assert paired["mean_difference"] == pytest.approx(-0.02)
    assert paired["corrected"]["lower"] < -0.02 < paired["corrected"]["upper"]
    assert set(result["spatial_cv_paired"]) == {"difference_direction", "B", "C", "D"}

    building = result["judgement"]["building"]
    assert building["families"]["shap_mean_abs"]["ratio"] == pytest.approx(3.0)
    assert building["verdict"] == target.SUPPORTED
    assert building["shap_increase_exceeds_reference"] is True
    road = result["judgement"]["road"]
    assert road["families"]["shap_mean_abs"]["ratio"] == pytest.approx(1.5)
    assert road["verdict"] == target.NOT_SUPPORTED
    assert road["shap_increase_exceeds_reference"] is False
    assert result["ratios"]["building"]["B"]["shap_mean_abs"]["ratio"] == pytest.approx(1.0)

    share = result["targets"]["building"]["A"]["shap_share"]
    assert share["group_share"] == pytest.approx(0.2 / 4.0)
    assert result["targets"]["road"]["A"]["shap_share"]["features"]["ROAD_DEN"]["rank"] == 7
    # 標準偏回帰係数は符号を持つため合計しない
    assert "sum" not in result["targets"]["building"]["A"]["lr_standardized_coefficient"]

    shift = result["shap_shift"]["D"]
    assert shift["removed_total"] == pytest.approx(3.0)
    assert shift["remaining_difference_total"] == pytest.approx(2.13 - 1.0)
    assert list(shift["remaining_differences"])[:2] == ["NDVI", "BUILD_COV"]


def test_run_comparison_writes_tables(tmp_path: Path) -> None:
    """表を CSV に保存し、除いた変数は寄与の移動の表に欠測として残す。"""
    target.run_comparison(write_four_results(tmp_path), tmp_path / "out")

    tables = {
        key: pd.read_csv(tmp_path / "out" / f"excluded_features_{key}.csv", encoding="utf-8")
        for key in ("metrics", "importance", "vif", "folds", "targets", "shap_shift")
    }
    shift = tables["shap_shift"].query("configuration == 'D'").set_index("feature")
    assert bool(shift.loc["NDBI", "excluded"]) is True
    assert pd.isna(shift.loc["NDBI", "difference"])
    assert shift.loc["NDVI", "difference"] == pytest.approx(0.72)
    assert len(tables["folds"]) == 9
    assert len(tables["targets"]) == 16
    assert set(tables["targets"]["group"]) == {"building", "road"}


@pytest.mark.parametrize(
    ("shap_after", "permutation_after", "expected"),
    [
        (2.0, 2.0, target.SUPPORTED),  # ちょうど 2 倍は満たすとみなす
        (2.0, 1.99, target.PARTLY_SUPPORTED),
        (1.99, 2.0, target.PARTLY_SUPPORTED),
        (1.99, 1.99, target.NOT_SUPPORTED),
    ],
)
def test_judge_support_follows_fixed_criteria(
    shap_after: float, permutation_after: float, expected: str
) -> None:
    """両方が 2 倍以上なら支持、片方なら一部支持、どちらも未満なら不支持。"""
    baseline = {"shap_mean_abs": {"sum": 1.0}, "rf_permutation_importance": {"sum": 1.0}}
    judged = {
        "shap_mean_abs": {"sum": shap_after},
        "rf_permutation_importance": {"sum": permutation_after},
    }

    assert target.judge_support(baseline, judged)["verdict"] == expected


def test_judge_support_does_not_judge_without_positive_baseline() -> None:
    """基準側の寄与が 0 以下なら倍率を求めず、判断もしない。"""
    baseline = {"shap_mean_abs": {"sum": 0.1}, "rf_permutation_importance": {"sum": -0.001}}
    judged = {"shap_mean_abs": {"sum": 0.3}, "rf_permutation_importance": {"sum": 0.1}}

    judgement = target.judge_support(baseline, judged)

    assert judgement["verdict"] == target.UNDETERMINED
    assert judgement["families"]["rf_permutation_importance"]["ratio"] is None


def test_load_configuration_results_rejects_swapped_configurations(tmp_path: Path) -> None:
    """B と C の取り違えは、除いた変数の記録で止める。"""
    paths = write_four_results(tmp_path)
    paths["B"], paths["C"] = paths["C"], paths["B"]

    with pytest.raises(ValueError, match="B の除いた変数"):
        target.load_configuration_results(paths)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"population_sources": ["landscan2020"]}, "population_sources が揃っていません"),
        ({"building_existence_mode": "flag"}, "building_existence_mode が揃っていません"),
        ({"evaluation_cells": {"digest": "xyz"}}, "evaluation_cells.digest"),
        ({"evaluation_cells": None}, "共通の評価セル"),
        (
            {"requested_features": ["NDVI", "ROAD_DEN"], "features": ["NDVI", "ROAD_DEN"]},
            "requested_features が",
        ),
        (
            {
                "features": [name for name in D_SHAP if name != "ROAD_DEN"],
                "dropped_constant_features": ["ROAD_DEN"],
            },
            "D の features が",
        ),
    ],
)
def test_load_configuration_results_rejects_mismatched_runs(
    tmp_path: Path, changes: dict[str, Any], message: str
) -> None:
    """除いた変数のほかに違いがある組は止める。"""
    paths = write_four_results(tmp_path)
    update_result(paths["D"], **changes)

    with pytest.raises(ValueError, match=message):
        target.load_configuration_results(paths)


def test_load_configuration_results_rejects_results_without_exclusion_record(
    tmp_path: Path,
) -> None:
    """除いた変数の記録が無い古い形式の結果は止める。"""
    paths = write_four_results(tmp_path)
    result = json.loads(paths["A"].read_text(encoding="utf-8"))
    del result["excluded_features"]
    paths["A"].write_text(json.dumps(result), encoding="utf-8")

    with pytest.raises(ValueError, match="excluded_features がありません"):
        target.load_configuration_results(paths)


def test_load_configuration_results_requires_four_configurations(tmp_path: Path) -> None:
    """4 構成が揃っていなければ止める。"""
    paths = write_four_results(tmp_path)
    del paths["C"]

    with pytest.raises(ValueError, match="揃っていません"):
        target.load_configuration_results(paths)


def test_main_prints_result_without_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """main は引数の 4 構成を比べ、来歴を除いた結果を標準出力に出す。"""
    paths = write_four_results(tmp_path)
    monkeypatch.setattr(target, "configure_logging", lambda: None)
    arguments = [
        item for role, path in paths.items() for item in (f"--result-{role.lower()}", str(path))
    ]

    target.main([*arguments, "--output-dir", str(tmp_path / "out")])

    printed = json.loads(capsys.readouterr().out)
    assert "provenance" not in printed
    assert printed["judgement"]["building"]["verdict"] == target.SUPPORTED
