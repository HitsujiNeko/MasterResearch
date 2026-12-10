"""論文の図で共有する呼び名・フォント設定・保存の処理。"""

from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.figure import Figure

from src.common.paths import prepare_output_path
from src.visualization.water_source_disagreement_map import configure_japanese_font

SATELLITE_ONLY = "satellite_only"


LIMITED = "limited"


# 列名 → 論文での呼び方（第3章の説明変数の表に合わせる）
FEATURE_LABELS: dict[str, str] = {
    "NDVI": "NDVI",
    "NDBI": "NDBI",
    "NDWI": "NDWI",
    "ROAD_DEN": "道路密度",
    "BUILD_COV": "建物被覆率",
    "BUILD_DEN": "棟数密度",
    "BUILD_H_MEAN": "平均建物高さ",
    "ELEV_MEAN": "平均標高",
    "LULC_WATER_COV": "水域の面積率",
    "LULC_TREE_COV": "樹林の面積率",
    "LULC_BUILT_COV": "市街地の面積率",
    "LULC_RANGE_COV": "草地・低木の面積率",
    "LULC_WETLAND_COV": "湿地の面積率",
    "POP_DEN_WORLDPOP2020": "人口密度",
    "NTL_MEAN": "夜間光強度",
}


FIGURE_DPI = 200


def configure_fonts() -> str | None:
    """図の文字の設定（和文フォント・負号）を行う。

    和文フォントの負号「−」は全角幅になり、目盛りの数値が空いて見えるため、
    負号には ASCII のハイフンマイナスを使う。

    Returns:
        使う和文フォントの名前。見つからない場合は ``None``。
    """
    font = configure_japanese_font()
    plt.rcParams["axes.unicode_minus"] = False
    return font


def feature_label(column: str) -> str:
    """列名を論文での変数の呼び方に変える。

    Args:
        column: データセットの列名（例: ``LULC_BUILT_COV``）。
    Returns:
        日本語の変数名。
    Raises:
        KeyError: 対応表に無い列名の場合（列名のまま図に残さないため）。
    """
    if column not in FEATURE_LABELS:
        raise KeyError(f"変数名の対応表に無い列です: {column}（FEATURE_LABELS に追加してください）")
    return FEATURE_LABELS[column]


def save_figure(fig: Figure, path: Path) -> Path:
    """図を PNG で保存し、図を閉じる。

    Args:
        fig: 保存する図。
        path: 保存先（相対パスはリポジトリルート基準）。
    Returns:
        保存先の絶対パス。
    """
    output = prepare_output_path(path)
    fig.savefig(output, dpi=FIGURE_DPI)
    plt.close(fig)
    return output
