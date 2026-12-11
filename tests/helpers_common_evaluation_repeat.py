"""共通評価の反復のテストで共有する補助定義。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.common.cv_paired_comparison import FOLD_METRIC_COLUMNS


def _fold_frame(offset: float) -> pd.DataFrame:
    """5 fold の fold 別指標の合成データ。"""
    frame = pd.DataFrame({"fold": range(1, 6), "train_size": [80] * 5, "test_size": [20] * 5})
    for column in FOLD_METRIC_COLUMNS:
        frame[column] = np.linspace(0.5, 0.6, 5) + offset
    return frame
