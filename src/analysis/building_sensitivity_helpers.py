"""建物の変数の感度分析スクリプトが共有する関数。

建物被覆率の補助解像度の感度分析（`src.analysis.build_cov_fine_res_sensitivity`）と、
建物の有無と高さの分離（`src.analysis.building_existence_separation`）、説明変数を除いた
構成の比較（`src.analysis.compare_excluded_features`）が使う。
CLI スクリプトどうしの import を避けるため、CLI を持たない本モジュールに置く。
`src/common/` に置かないのは、`src/common/` の変更が全分析結果の陳腐化チェックで
「コード変更」として扱われるためである（使うスクリプトは来歴の監視パスに本モジュールを加える）。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import shapely

from src.common.config import PROJECT_ROOT
from src.common.run_comparison import (
    IMPORTANCE_FAMILIES,
    RANDOM_SPLIT_METRICS,
    RANDOM_SPLIT_MODELS,
    SPATIAL_CV_METRICS,
    get_nested,
    rank_features,
)

# 建物の変数とみなす説明変数名の接頭辞
BUILDING_FEATURE_PREFIX = "BUILD_"

# 比べる構成でそろっている必要がある実行条件（結果 JSON の最上位の項目）
RUN_CONDITION_KEYS: tuple[str, ...] = (
    "scenario",
    "dataset_path",
    "variable_set",
    "building_height_mode",
    "water_index_mode",
    "population_sources",
    "lst_valid_ratio_threshold",
    "require_valid_gis_mask",
    "analysis_area",
)
# 比べる構成でそろっている必要がある実行パラメータ（結果 JSON の run_parameters）
RUN_PARAMETER_KEYS: tuple[str, ...] = (
    "random_state",
    "rf_trees",
    "requested_sample_size",
    "scale_m",
    "random_split_test_fraction",
    "rf_min_samples_leaf",
    "permutation_n_repeats",
    "requested_shap_sample_size",
    "requested_shap_background_size",
)
# 比べる構成でそろっている必要がある空間 CV の設定（結果 JSON の中の位置）。評価セルを使わない
# 構成（建物の有無の層別）もあるため、分割数・ブロックサイズの一致はここで確かめる
SPATIAL_CV_KEYS: tuple[tuple[str, ...], ...] = (
    ("spatial_cv", "cv_splits"),
    ("spatial_cv", "block_definition", "block_size_m"),
)
# VIF の危険水準（limited_analysis_multicollinearity.md の判定基準と同じ値）
VIF_DANGER_THRESHOLD = 10.0


def to_absolute(path: Path) -> Path:
    """相対パスをプロジェクトルート基準の絶対パスにする（シンボリックリンクはたどらない）。

    Args:
        path: 変換するパス。

    Returns:
        Path: 絶対パス。
    """
    return path if path.is_absolute() else PROJECT_ROOT / path


def extract_polygons(geometries: np.ndarray) -> np.ndarray:
    """ジオメトリから面（ポリゴン）だけを取り出す。不正なジオメトリは修復してから使う。

    Args:
        geometries: shapely のジオメトリの配列。

    Returns:
        np.ndarray: 空でないポリゴンの配列（マルチポリゴン・ジオメトリコレクションは、
        入れ子になったものも含めて構成ポリゴンまで分ける）。
    """
    geometries = np.asarray(geometries, dtype=object)
    present = ~shapely.is_missing(geometries)
    geometries = geometries[present]
    invalid = ~shapely.is_valid(geometries)
    if invalid.any():
        geometries = geometries.copy()
        geometries[invalid] = shapely.make_valid(geometries[invalid])
    # 修復の結果は GeometryCollection(MultiPolygon, LineString) のように入れ子になることが
    # あるため、集合型が残らなくなるまで分解する
    collection_types = [shapely.GeometryType.MULTIPOLYGON, shapely.GeometryType.GEOMETRYCOLLECTION]
    parts = shapely.get_parts(geometries)
    nested = np.isin(shapely.get_type_id(parts), collection_types)
    while nested.any():
        parts = np.concatenate([parts[~nested], shapely.get_parts(parts[nested])])
        nested = np.isin(shapely.get_type_id(parts), collection_types)
    is_polygon = shapely.get_type_id(parts) == shapely.GeometryType.POLYGON
    parts = parts[is_polygon]
    return parts[~shapely.is_empty(parts)]


def summarize_feature_group_share(
    importance: dict[str, float], prefix: str = BUILDING_FEATURE_PREFIX
) -> dict[str, Any]:
    """接頭辞で選んだ変数群の寄与・順位と、全変数の寄与の合計に占める割合を求める。

    Args:
        importance: 特徴量 -> 寄与（平均絶対 SHAP など、0 以上の値）。
        prefix: 変数群を選ぶ接頭辞。

    Returns:
        dict[str, Any]: `features`（変数 -> 寄与・順位・割合）・`group_share`（群の割合の
            合計）・`total`（全変数の寄与の合計）・`n_features`。

    Raises:
        ValueError: 接頭辞に当たる変数が無い場合、または寄与の合計が正でない場合。
    """
    selected = sorted(name for name in importance if name.startswith(prefix))
    if not selected:
        raise ValueError(f"接頭辞 {prefix} の変数がありません: {sorted(importance)}")
    total = float(sum(importance.values()))
    if total <= 0:
        raise ValueError(f"寄与の合計が正ではありません: {total}")
    ranks = rank_features(importance, by_abs=False)
    features = {
        name: {
            "value": float(importance[name]),
            "rank": ranks[name],
            "share": float(importance[name]) / total,
        }
        for name in selected
    }
    return {
        "features": features,
        "group_share": sum(item["share"] for item in features.values()),
        "total": total,
        "n_features": len(importance),
    }


def lookup_required(result: dict[str, Any], keys: Sequence[str], role: str) -> Any:
    """結果 JSON から入れ子の項目を取り出す。項目が無ければ止める。

    比べる構成のすべてで項目が無いと、値がすべて None 同士になり一致の検査を素通りする
    ため、無いこと自体を誤りとして扱う。

    Args:
        result: results.json の辞書。
        keys: 取り出すキーの並び。
        role: 役割（エラーの文面に使う）。

    Returns:
        Any: 取り出した値。

    Raises:
        ValueError: 項目が無い場合。
    """
    try:
        return get_nested(result, keys)
    except KeyError as error:
        raise ValueError(
            f"{role} の結果に {'.'.join(keys)} がありません（古い形式の結果の可能性）"
        ) from error


def validate_run_conditions(results: dict[str, dict[str, Any]]) -> None:
    """比べる構成の実行条件が記録されていて、そろっていることを確かめる。

    Args:
        results: 役割 -> results.json。

    Raises:
        ValueError: 実行条件（`RUN_CONDITION_KEYS`・`RUN_PARAMETER_KEYS`・`SPATIAL_CV_KEYS`）が
            記録されていない、または構成の間で揃っていない場合。
    """
    condition_paths = [
        *((key,) for key in RUN_CONDITION_KEYS),
        *(("run_parameters", key) for key in RUN_PARAMETER_KEYS),
        *SPATIAL_CV_KEYS,
    ]
    for keys in condition_paths:
        values = {role: lookup_required(result, keys, role) for role, result in results.items()}
        if len({json.dumps(value, sort_keys=True) for value in values.values()}) != 1:
            raise ValueError(f"構成の間で {'.'.join(keys)} が揃っていません: {values}")


def validated_requested_features(result: dict[str, Any], role: str) -> list[str]:
    """ランが要求した説明変数を返し、使った説明変数がそれと合うことを確かめる。

    使った説明変数（`features`）は、要求した説明変数（`requested_features`）から
    分散0で除いた列（`dropped_constant_features`）を、順序を保って除いたものになる。

    Args:
        result: results.json の辞書。
        role: 役割（エラーの文面に使う）。

    Returns:
        list[str]: 要求した説明変数。

    Raises:
        ValueError: 要求した説明変数が記録されていない、または使った説明変数と合わない場合。
    """
    requested = list(lookup_required(result, ("requested_features",), role))
    dropped = set(result.get("dropped_constant_features") or [])
    expected = [name for name in requested if name not in dropped]
    if list(result["features"]) != expected:
        raise ValueError(
            f"{role} の説明変数が、要求した列から分散0で除いた列を除いたものと合いません: "
            f"{list(result['features'])} / {expected}"
        )
    return requested


def collect_metrics(results: dict[str, dict[str, Any]]) -> pd.DataFrame:
    """構成ごとの評価指標（ランダム分割・Spatial CV）を縦長の表に並べる。

    Args:
        results: 役割 -> results.json。

    Returns:
        pd.DataFrame: `configuration`・`evaluation`・`model`・`metric`・`value`。
    """
    rows: list[dict[str, Any]] = []
    for role, result in results.items():
        for model in RANDOM_SPLIT_MODELS:
            for metric in RANDOM_SPLIT_METRICS:
                rows.append(
                    {
                        "configuration": role,
                        "evaluation": "random_split",
                        "model": model,
                        "metric": metric,
                        "value": float(
                            get_nested(result, ("random_split", model, "metrics", metric))
                        ),
                    }
                )
            for metric in SPATIAL_CV_METRICS:
                rows.append(
                    {
                        "configuration": role,
                        "evaluation": "spatial_cv",
                        "model": model,
                        "metric": metric,
                        "value": float(get_nested(result, ("spatial_cv", model, metric))),
                    }
                )
    return pd.DataFrame(rows)


def build_importance_table(results: dict[str, dict[str, Any]]) -> pd.DataFrame:
    """構成ごとの変数の寄与と順位を縦長の表に並べる。

    構成によって変数の数が違うため、構成ごとに順位を付ける（変数の集合が同じことを
    前提にする `compare_importance` は使わない）。

    Args:
        results: 役割 -> results.json。

    Returns:
        pd.DataFrame: `family`・`configuration`・`feature`・`value`・`rank`。
    """
    rows: list[dict[str, Any]] = []
    for family, (keys, by_abs) in IMPORTANCE_FAMILIES.items():
        for role, result in results.items():
            values = get_nested(result, keys)
            ranks = rank_features(values, by_abs)
            for feature, value in values.items():
                rows.append(
                    {
                        "family": family,
                        "configuration": role,
                        "feature": feature,
                        "value": float(value),
                        "rank": ranks[feature],
                    }
                )
    return pd.DataFrame(rows)


def summarize_vif(results: dict[str, dict[str, Any]]) -> tuple[dict[str, Any], pd.DataFrame]:
    """構成ごとの VIF を並べ、危険水準を超える変数を挙げる。

    Args:
        results: 役割 -> results.json。

    Returns:
        tuple[dict[str, Any], pd.DataFrame]: 構成ごとの最大値・危険水準を超える変数・
            非有限の変数の要約と、`configuration`・`feature`・`vif` の表。
    """
    rows = []
    summary: dict[str, Any] = {"threshold": VIF_DANGER_THRESHOLD}
    for role, result in results.items():
        vif = result.get("vif", {})
        finite = {name: value for name, value in vif.items() if value is not None}
        summary[role] = {
            "max": max(finite.values()) if finite else None,
            "max_feature": max(finite, key=finite.get) if finite else None,
            "above_threshold": sorted(
                name for name, value in finite.items() if value > VIF_DANGER_THRESHOLD
            ),
            "non_finite": list(result.get("vif_non_finite_features", [])),
            "building": {
                name: value
                for name, value in vif.items()
                if name.startswith(BUILDING_FEATURE_PREFIX)
            },
        }
        rows.extend(
            {"configuration": role, "feature": name, "vif": value} for name, value in vif.items()
        )
    return summary, pd.DataFrame(rows)
