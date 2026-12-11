"""分類の一致度の指標。"""

from __future__ import annotations

import numpy as np
from sklearn.metrics import cohen_kappa_score


def cohens_kappa(confusion: np.ndarray) -> float:
    """混同行列から Cohen's kappa を求める。

    `sklearn.metrics.cohen_kappa_score` に、行・列の番号を各セルの代表値、セルの画素数を
    `sample_weight` として渡す。全画素のラベル配列を作らずに済む。

    Args:
        confusion (np.ndarray): 混同行列。

    Returns:
        float: kappa 係数。総画素数が 0 または偶然一致率が 1 の場合は 0.0。

    Raises:
        ValueError: 混同行列が正方の 2 次元配列でない場合（列だけにあるクラスの画素を
            黙って捨てないため）。
    """
    if confusion.ndim != 2 or confusion.shape[0] != confusion.shape[1]:
        raise ValueError(f"混同行列は正方の 2 次元配列にしてください（形状: {confusion.shape}）。")
    if confusion.sum() == 0:
        return 0.0
    rows, columns = np.indices(confusion.shape)
    return float(
        cohen_kappa_score(
            rows.ravel(),
            columns.ravel(),
            labels=np.arange(confusion.shape[0]),
            # 重みの型による差を持ち込まないよう float64 で渡す（sklearn 1.9.0 は整数の
            # 重みでも同じ値を返すことを確認済み）
            sample_weight=confusion.ravel().astype(np.float64),
            replace_undefined_by=0.0,
        )
    )
