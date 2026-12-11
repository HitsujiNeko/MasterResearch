"""分析結果を一覧表へまとめるための採用構成・呼び名・読み込み。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pandas as pd

# results.json の ``scenario`` に記録されるシナリオ名（ディレクトリとの照合に使う）
SCENARIO_LABELS: dict[str, str] = {
    "satellite_only": "Satellite Only",
    "limited": "Limited",
}


# Limited の採用構成。別の構成のランが同じディレクトリに紛れた場合に検出する
ADOPTED_LIMITED_CONFIG: dict[str, Any] = {
    "variable_set": "both",
    "building_height_mode": "mean",
    "water_index_mode": "none",
    "population_sources": ["worldpop2020"],
}


def load_json(path: Path) -> dict[str, Any]:
    """UTF-8 の JSON ファイルを読む。

    Args:
        path: JSON ファイルのパス。
    Returns:
        読み込んだ辞書。
    """
    return json.loads(path.read_text(encoding="utf-8"))


def rank_shap(mean_abs_shap: Mapping[str, float]) -> pd.DataFrame:
    """平均絶対 SHAP から、変数ごとの割合と順位を求める。

    順位は値の大きい順に1から振り、同値は小さい方の順位にそろえる（``method="min"``）。

    Args:
        mean_abs_shap: 変数名から平均絶対 SHAP への辞書。
    Returns:
        ``feature``・``mean_abs_shap``・``shap_share``・``shap_rank`` 列のデータフレーム
        （順位の昇順）。
    Raises:
        ValueError: 変数が無い場合、負の値がある場合、または合計が0の場合。
    """
    if not mean_abs_shap:
        raise ValueError("平均絶対 SHAP の変数がありません。")
    frame = pd.DataFrame(
        {"feature": list(mean_abs_shap.keys()), "mean_abs_shap": list(mean_abs_shap.values())}
    )
    frame["mean_abs_shap"] = frame["mean_abs_shap"].astype(float)
    if (frame["mean_abs_shap"] < 0).any():
        raise ValueError("平均絶対 SHAP に負の値があります。")
    total = float(frame["mean_abs_shap"].sum())
    if total <= 0:
        raise ValueError("平均絶対 SHAP の合計が0です。")
    frame["shap_share"] = frame["mean_abs_shap"] / total
    frame["shap_rank"] = frame["mean_abs_shap"].rank(ascending=False, method="min").astype(int)
    return frame.sort_values(["shap_rank", "feature"]).reset_index(drop=True)


def to_records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    """データフレームを JSON に書ける辞書の並びへ変換する。

    欠損（``NaN``）は ``None`` に置き換える（``save_summary`` は ``NaN`` を拒むため）。

    Args:
        frame: 変換するデータフレーム。
    Returns:
        行ごとの辞書の並び。
    """
    return frame.astype(object).where(frame.notna(), None).to_dict(orient="records")
