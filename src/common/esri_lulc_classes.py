"""Esri 土地被覆データのクラス定義。"""

from __future__ import annotations

# クラス定義（コレクションの item_assets.data.file:values から転記）。3 と 6 は欠番。
CLASS_LABELS: dict[int, str] = {
    0: "No Data",
    1: "Water",
    2: "Trees",
    4: "Flooded vegetation",
    5: "Crops",
    7: "Built area",
    8: "Bare ground",
    9: "Snow/ice",
    10: "Clouds",
    11: "Rangeland",
}


# 無効値。0 は No Data、10 は雲で地表が判定できなかった画素。
FILLED_VALUES: tuple[int, ...] = (0, 10)
