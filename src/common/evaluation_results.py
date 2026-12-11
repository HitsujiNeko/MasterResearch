"""分析結果 JSON の読み込みと、2つのランが同じ評価条件かの検査。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.common.config import PROJECT_ROOT


def resolve_recorded_path(recorded: str) -> Path:
    """results.json に記録されたパス（プロジェクト相対または絶対）を解決する。

    Args:
        recorded: 記録されたパス文字列。
    Returns:
        絶対パス。
    """
    path = Path(recorded)
    return path if path.is_absolute() else PROJECT_ROOT / path


def load_result(result_path: Path) -> dict[str, Any]:
    """results.json を読み、評価セルを使ったランであることを確かめる。

    Args:
        result_path: results.json のパス。
    Returns:
        読み込んだ辞書。
    Raises:
        FileNotFoundError: ファイルが無い場合。
        ValueError: 評価セルを使わずに実行した結果の場合。
    """
    if not result_path.is_file():
        raise FileNotFoundError(f"結果ファイルが見つかりません: {result_path}")
    result = json.loads(result_path.read_text(encoding="utf-8"))
    if not result.get("evaluation_cells"):
        raise ValueError(
            f"評価セル（--evaluation-cells）を使わずに実行した結果です: {result_path}。"
            "対応のある差は同じ評価セルで評価した結果どうしでのみ求められます。"
        )
    return result


def validate_same_evaluation(
    satellite_result: dict[str, Any], limited_result: dict[str, Any]
) -> None:
    """2つの結果が同じ評価セル・同じ乱数シード・同じ決定木本数で評価されたことを確かめる。

    決定木本数が違うと、差に「変数の違い」だけでなく「モデルの大きさの違い」が混ざるため、
    対応のある差として比べない。

    Args:
        satellite_result: Satellite Only の results.json。
        limited_result: Limited の results.json。
    Returns:
        None
    Raises:
        ValueError: 評価セルの内容ダイジェスト・乱数シード・決定木本数・ランダム分割の
            行数のいずれかが一致しない場合。
    """
    checks = {
        "evaluation_cells.digest": (
            satellite_result["evaluation_cells"]["digest"],
            limited_result["evaluation_cells"]["digest"],
        ),
        "run_parameters.random_state": (
            satellite_result["run_parameters"]["random_state"],
            limited_result["run_parameters"]["random_state"],
        ),
        "run_parameters.rf_trees": (
            satellite_result["run_parameters"]["rf_trees"],
            limited_result["run_parameters"]["rf_trees"],
        ),
        "train_size": (satellite_result["train_size"], limited_result["train_size"]),
        "test_size": (satellite_result["test_size"], limited_result["test_size"]),
    }
    mismatched = {key: values for key, values in checks.items() if values[0] != values[1]}
    if mismatched:
        raise ValueError(f"2つの結果が同じ評価セル・同じ条件で評価されていません: {mismatched}")
