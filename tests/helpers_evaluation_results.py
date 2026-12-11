"""`evaluation_results` と元のスクリプトのテストで共有する補助。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.common.cv_paired_comparison import FOLD_METRIC_COLUMNS


def _write_result(
    tmp_path: Path,
    name: str,
    offset: float,
    digest: str = "abc",
    random_state: int = 42,
    rf_trees: int = 300,
) -> Path:
    """fold 別指標 CSV と results.json を書き、results.json のパスを返す。"""
    folds = pd.DataFrame({"fold": [1, 2, 3], "train_size": [70, 60, 70], "test_size": [30, 40, 30]})
    for column in FOLD_METRIC_COLUMNS:
        folds[column] = np.array([0.5, 0.6, 0.7]) + offset
    folds_path = tmp_path / f"{name}_spatial_cv_folds.csv"
    folds.to_csv(folds_path, index=False)
    cells_path = tmp_path / "evaluation_cells_seed42.csv"
    cells_path.write_text("cell_id,block_id,fold\n1,1,1\n", encoding="utf-8")
    metrics = {"r2": 0.7 + offset, "rmse": 1.0 - offset, "mae": 0.8 - offset}
    result = {
        "scenario": name,
        "features": ["A"],
        "train_size": 80,
        "test_size": 20,
        "run_parameters": {"random_state": random_state, "rf_trees": rf_trees},
        "evaluation_cells": {"digest": digest, "path": str(cells_path)},
        "random_split": {
            "linear_regression": {"metrics": metrics},
            "random_forest": {"metrics": metrics},
        },
        "spatial_cv": {"outputs": {"fold_metrics_csv": str(folds_path)}},
    }
    result_path = tmp_path / f"{name}_results.json"
    result_path.write_text(json.dumps(result), encoding="utf-8")
    return result_path
