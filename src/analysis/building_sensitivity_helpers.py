"""建物の変数の感度分析スクリプトが共有する関数。

建物被覆率の補助解像度の感度分析（`src.analysis.build_cov_fine_res_sensitivity`）と、
建物の有無と高さの分離（`src.analysis.building_existence_separation`）が使う。
CLI スクリプトどうしの import を避けるため、CLI を持たない本モジュールに置く。
`src/common/` に置かないのは、`src/common/` の変更が全分析結果の陳腐化チェックで
「コード変更」として扱われるためである（使う 2 スクリプトは来歴の監視パスに本モジュールを加える）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import shapely

from src.common.config import PROJECT_ROOT
from src.common.run_comparison import rank_features

# 建物の変数とみなす説明変数名の接頭辞
BUILDING_FEATURE_PREFIX = "BUILD_"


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
