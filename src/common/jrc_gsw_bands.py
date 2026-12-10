"""JRC Global Surface Water のバンド定義。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BandDefinition:
    """出力 GeoTIFF の 1 バンド分の定義。"""

    name: str
    description: str
    # 分類バンドのクラス値 -> ラベル（連続量の Occurrence は空）
    class_labels: dict[int, str]


# 出力バンドの並び（1始まりのバンド番号に対応）
BAND_DEFINITIONS: tuple[BandDefinition, ...] = (
    BandDefinition(
        name="occurrence",
        description=(
            "1984-03〜2021-12 の水域出現頻度（%、0〜100）。一度も水域にならなかった画素は 0、"
            "有効な観測が無い画素は無効値"
        ),
        class_labels={},
    ),
    BandDefinition(
        name="yearly_water_class",
        description="年次の水域分類（YearlyHistory の waterClass）。観測なし（0）は無効値",
        class_labels={1: "非水域", 2: "季節水域", 3: "恒常水域"},
    ),
    BandDefinition(
        name="monthly_water",
        description="月次の水域履歴（MonthlyHistory の water）。観測なし（0）は無効値",
        class_labels={1: "非水域", 2: "水域"},
    ),
)
