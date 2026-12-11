"""preprocessing のテストで共通利用するフィクスチャ。"""

from collections.abc import Callable
from typing import Any

import pytest


@pytest.fixture()
def square_feature() -> Callable[[float, float], dict[str, Any]]:
    """一辺 0.1 度の正方形の建物 Feature を、左下の座標を指定して作る関数。"""

    def make(minx: float, miny: float) -> dict[str, Any]:
        """左下が (minx, miny) の正方形の Feature を返す。"""
        ring = [
            [minx, miny],
            [minx + 0.1, miny],
            [minx + 0.1, miny + 0.1],
            [minx, miny + 0.1],
            [minx, miny],
        ]
        return {"geometry": {"type": "Polygon", "coordinates": [ring]}, "properties": {}}

    return make
