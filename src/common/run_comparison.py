"""2つのランの指標と SHAP 順位の比較。"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pandas as pd
from scipy import stats

from src.common.cv_paired_comparison import compute_fold_differences, summarize_metric_differences
from src.common.evaluation_results import (
    load_result,
    resolve_recorded_path,
    validate_same_evaluation,
)
from src.common.paths import to_project_relative_string

# 上位変数の比較に用いる順位の数
TOP_K = 5


# 比べる変数の寄与の種類 -> (results.json 内の位置, 絶対値で順位を付けるか)
IMPORTANCE_FAMILIES: dict[str, tuple[tuple[str, ...], bool]] = {
    "shap_mean_abs": (("shap", "mean_abs_shap"), False),
    "rf_permutation_importance": (
        ("random_split", "random_forest", "permutation_importance"),
        False,
    ),
    "rf_impurity_importance": (("random_split", "random_forest", "feature_importance"), False),
    "lr_standardized_coefficient": (
        ("random_split", "linear_regression", "standardized_coefficients"),
        True,
    ),
}


RANDOM_SPLIT_MODELS: tuple[str, ...] = ("linear_regression", "random_forest")


RANDOM_SPLIT_METRICS: tuple[str, ...] = ("r2", "rmse", "mae")


SPATIAL_CV_METRICS: tuple[str, ...] = ("r2_mean", "rmse_mean", "mae_mean")


def get_nested(result: dict[str, Any], keys: Sequence[str]) -> Any:
    """入れ子の辞書から値を取り出す。

    Args:
        result: results.json の辞書。
        keys: 取り出すキーの並び。

    Returns:
        Any: 取り出した値。

    Raises:
        KeyError: キーが無い場合（どの位置が無いかを示す）。
    """
    value: Any = result
    for depth, key in enumerate(keys):
        if not isinstance(value, dict) or key not in value:
            raise KeyError(f"results.json に {'.'.join(keys[: depth + 1])} がありません。")
        value = value[key]
    return value


def rank_features(values: dict[str, float], by_abs: bool) -> dict[str, int]:
    """寄与の大きい順に 1 から順位を付ける（同値は特徴量名の順）。

    Args:
        values: 特徴量 -> 寄与。
        by_abs: 絶対値で順位を付けるか（標準化係数など符号を持つ値に用いる）。

    Returns:
        dict[str, int]: 特徴量 -> 順位。
    """
    ordered = sorted(
        values, key=lambda name: (-(abs(values[name]) if by_abs else values[name]), name)
    )
    return {name: rank for rank, name in enumerate(ordered, start=1)}


def compare_importance(
    baseline: dict[str, float], variant: dict[str, float], by_abs: bool, top_k: int = TOP_K
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """2 つのランの変数の寄与と順位を比べる。

    Args:
        baseline: NDVI 版の特徴量 -> 寄与。
        variant: EM0 版の特徴量 -> 寄与。
        by_abs: 絶対値で順位を付けるか。
        top_k: 上位として比べる順位の数。

    Returns:
        tuple[pd.DataFrame, dict[str, Any]]: 特徴量ごとの表（寄与・差・順位・順位の変化）と、
            順位の Spearman 相関・上位 k の一覧と一致の有無の要約。

    Raises:
        ValueError: 2 つのランの特徴量の集合が一致しない場合。
    """
    if set(baseline) != set(variant):
        raise ValueError(
            f"2 つのランの特徴量が一致しません: {sorted(set(baseline) ^ set(variant))}"
        )
    baseline_rank = rank_features(baseline, by_abs)
    variant_rank = rank_features(variant, by_abs)
    features = sorted(baseline, key=lambda name: baseline_rank[name])
    table = pd.DataFrame(
        {
            "feature": features,
            "baseline": [float(baseline[name]) for name in features],
            "variant": [float(variant[name]) for name in features],
            "baseline_rank": [baseline_rank[name] for name in features],
            "variant_rank": [variant_rank[name] for name in features],
        }
    )
    table["difference"] = table["variant"] - table["baseline"]
    table["rank_change"] = table["variant_rank"] - table["baseline_rank"]
    baseline_top = [name for name in features if baseline_rank[name] <= top_k]
    variant_top = sorted(
        (name for name in variant if variant_rank[name] <= top_k), key=variant_rank.get
    )
    rho = stats.spearmanr(table["baseline_rank"], table["variant_rank"]).statistic
    summary = {
        "rank_by_abs": by_abs,
        "spearman_rank_correlation": float(rho),
        "top_k": top_k,
        "baseline_top": baseline_top,
        "variant_top": variant_top,
        "top_same_order": baseline_top == variant_top,
        "top_same_set": set(baseline_top) == set(variant_top),
    }
    return table, summary


def compare_metrics(baseline: dict[str, Any], variant: dict[str, Any]) -> pd.DataFrame:
    """ランダム分割と Spatial CV の評価指標を並べ、差（EM0 版 − NDVI 版）を求める。

    Args:
        baseline: NDVI 版の results.json。
        variant: EM0 版の results.json。

    Returns:
        pd.DataFrame: `evaluation`・`model`・`metric`・`baseline`・`variant`・`difference`。
    """
    rows: list[dict[str, Any]] = []
    for model in RANDOM_SPLIT_MODELS:
        for metric in RANDOM_SPLIT_METRICS:
            keys = ("random_split", model, "metrics", metric)
            rows.append(
                {
                    "evaluation": "random_split",
                    "model": model,
                    "metric": metric,
                    "baseline": float(get_nested(baseline, keys)),
                    "variant": float(get_nested(variant, keys)),
                }
            )
        for metric in SPATIAL_CV_METRICS:
            keys = ("spatial_cv", model, metric)
            rows.append(
                {
                    "evaluation": "spatial_cv",
                    "model": model,
                    "metric": metric,
                    "baseline": float(get_nested(baseline, keys)),
                    "variant": float(get_nested(variant, keys)),
                }
            )
    table = pd.DataFrame(rows)
    table["difference"] = table["variant"] - table["baseline"]
    return table


def validate_same_features(baseline: dict[str, Any], variant: dict[str, Any]) -> None:
    """2 つのランが同じ説明変数（順序を含む）で学習されたことを確かめる。

    Args:
        baseline: NDVI 版の results.json。
        variant: EM0 版の results.json。

    Raises:
        ValueError: `features` が一致しない場合（変数の違いが差に混ざるのを防ぐため）。
    """
    if baseline.get("features") != variant.get("features"):
        raise ValueError(
            "2 つのランの説明変数が一致しません: "
            f"{baseline.get('features')} != {variant.get('features')}"
        )


def summarize_target_distribution(result: dict[str, Any]) -> dict[str, Any]:
    """目的変数（LST）の分布（欠測除去後）を取り出す。

    Args:
        result: results.json。

    Returns:
        dict[str, Any]: `filter_dropout.target_distribution.after`。
    """
    return get_nested(result, ("filter_dropout", "target_distribution", "after"))


def compare_run_pair(
    name: str, baseline_path: Path, variant_path: Path
) -> tuple[dict[str, Any], dict[str, pd.DataFrame], list[Path]]:
    """1 シナリオの NDVI 版・EM0 版のランを比べる。

    Args:
        name: シナリオの名前（出力の識別用）。
        baseline_path: NDVI 版の results.json のパス。
        variant_path: EM0 版の results.json のパス。

    Returns:
        tuple[dict[str, Any], dict[str, pd.DataFrame], list[Path]]: 要約、表
            （`metrics`・`importance`・`folds`）、来歴に記録する入力ファイルのパス。
    """
    baseline = load_result(baseline_path)
    variant = load_result(variant_path)
    validate_same_evaluation(baseline, variant)
    validate_same_features(baseline, variant)

    metrics = compare_metrics(baseline, variant)
    baseline_folds_path = resolve_recorded_path(
        get_nested(baseline, ("spatial_cv", "outputs", "fold_metrics_csv"))
    )
    variant_folds_path = resolve_recorded_path(
        get_nested(variant, ("spatial_cv", "outputs", "fold_metrics_csv"))
    )
    folds = compute_fold_differences(
        pd.read_csv(baseline_folds_path, encoding="utf-8"),
        pd.read_csv(variant_folds_path, encoding="utf-8"),
    )

    importance_tables: list[pd.DataFrame] = []
    importance_summary: dict[str, Any] = {}
    for family, (keys, by_abs) in IMPORTANCE_FAMILIES.items():
        table, summary = compare_importance(
            get_nested(baseline, keys), get_nested(variant, keys), by_abs
        )
        table.insert(0, "family", family)
        importance_tables.append(table)
        importance_summary[family] = summary

    summary = {
        "baseline_results": to_project_relative_string(baseline_path),
        "variant_results": to_project_relative_string(variant_path),
        "baseline_dataset": baseline.get("dataset_path"),
        "variant_dataset": variant.get("dataset_path"),
        "evaluation_cells_digest": baseline["evaluation_cells"]["digest"],
        "features": baseline.get("features"),
        "metrics": metrics.to_dict(orient="records"),
        "spatial_cv_paired": summarize_metric_differences(folds),
        "importance": importance_summary,
        "target_distribution": {
            "baseline": summarize_target_distribution(baseline),
            "variant": summarize_target_distribution(variant),
        },
    }
    tables = {
        "metrics": metrics.assign(scenario=name),
        "importance": pd.concat(importance_tables, ignore_index=True).assign(scenario=name),
        "folds": folds.assign(scenario=name),
    }
    inputs = [baseline_path, variant_path, baseline_folds_path, variant_folds_path]
    return summary, tables, inputs
