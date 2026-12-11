"""GLC_FCS30D 土地被覆データのクラス定義。"""

from __future__ import annotations

# Filled value（無効値）。User Guides 記載。
FILLED_VALUES: tuple[int, ...] = (0, 250)


# GLC_FCS30D の分類体系（35クラス）。User Guides の LC id と対応する。
CLASS_LABELS: dict[int, str] = {
    10: "Rainfed cropland",
    11: "Herbaceous cover cropland",
    12: "Tree or shrub cover (Orchard) cropland",
    20: "Irrigated cropland",
    51: "Open evergreen broadleaved forest",
    52: "Closed evergreen broadleaved forest",
    61: "Open deciduous broadleaved forest",
    62: "Closed deciduous broadleaved forest",
    71: "Open evergreen needle-leaved forest",
    72: "Closed evergreen needle-leaved forest",
    81: "Open deciduous needle-leaved forest",
    82: "Closed deciduous needle-leaved forest",
    91: "Open mixed leaf forest",
    92: "Closed mixed leaf forest",
    120: "Shrubland",
    121: "Evergreen shrubland",
    122: "Deciduous shrubland",
    130: "Grassland",
    140: "Lichens and mosses",
    150: "Sparse vegetation",
    152: "Sparse shrubland",
    153: "Sparse herbaceous",
    181: "Swamp",
    182: "Marsh",
    183: "Flooded flat",
    184: "Saline",
    185: "Mangrove",
    186: "Salt marsh",
    187: "Tidal flat",
    190: "Impervious surfaces",
    200: "Bare areas",
    201: "Consolidated bare areas",
    202: "Unconsolidated bare areas",
    210: "Water body",
    220: "Permanent ice and snow",
}
