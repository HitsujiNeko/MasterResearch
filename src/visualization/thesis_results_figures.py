"""保存済みの分析結果から、修士論文の結果の章の図を日本語のラベルで描く。

分析スクリプトが出力した図（``data/output/`` の PNG）は、変数名がコード上の列名（英字の
識別子）のままで、論文にそのまま載せられない。本モジュールは、保存済みの CSV・JSON だけを
読んで同じ数値を日本語のラベルで描き直す。モデルの再学習や SHAP の再計算はしないため、
図の数値は結果の文書（``docs/03_results/``）の値と変わらない。

描く図（既定の出力先は ``images/results/``）:

- RQ1: RF の平均絶対 SHAP（2 シナリオ・30 m・全域）
- RQ2: Spatial CV の RF の RMSE ÷ LST の標準偏差と解像度（2 シナリオ × 全域・都心部）
- RQ2: 平均絶対 SHAP の割合と解像度（都心部はシードを変えた反復の幅つき）
- RQ3: 衛星＋公開GISデータ − 衛星データのみ の差と補正 t 区間（全域・都心部）

変数の日本語名は論文の第3章の説明変数の表の呼び方に合わせ、対応表を本モジュールの
``FEATURE_LABELS`` の 1 か所だけに置く。

実行例::

    python -m src.visualization.thesis_results_figures
"""

from __future__ import annotations

import argparse
import json
import logging
from collections.abc import Iterable
from pathlib import Path

import matplotlib
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.figure import Figure
from matplotlib.lines import Line2D

from src.common.config import PRIMARY_OBSERVATION_ID, PROJECT_ROOT
from src.common.paths import prepare_output_path
from src.visualization.water_source_disagreement_map import configure_japanese_font

logger = logging.getLogger(__name__)

SATELLITE_ONLY = "satellite_only"
LIMITED = "limited"
SCENARIOS = (SATELLITE_ONLY, LIMITED)
SCENARIO_LABELS = {SATELLITE_ONLY: "衛星データのみ", LIMITED: "衛星＋公開GISデータ"}

ROI = "roi"
SURVEY = "survey"
AREAS = (ROI, SURVEY)
AREA_LABELS = {ROI: "全域", SURVEY: "都心部"}

# RQ2 の解像度（m）。図の横軸はこの順に等間隔に並べる
SCALES_M = (30, 90, 300)
# RQ2 の主な比較の条件（区画長 2,700 m・シード 42 の本体のラン）
RQ2_MAIN_GROUP = "main"
RQ2_BLOCK_SIZE_M = 2700
RQ2_MAIN_SEED = 42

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

# 変数ごとの色とマーカー（色は変数に固定し、順位で塗り替えない。印刷・色覚の差に備えて
# マーカーでも区別する）。色の並びは dataviz の既定パレットのカテゴリ色の順
FEATURE_STYLES: dict[str, tuple[str, str]] = {
    "NDBI": ("#2a78d6", "o"),
    "LULC_BUILT_COV": ("#eb6834", "s"),
    "POP_DEN_WORLDPOP2020": ("#1baf7a", "^"),
    "ELEV_MEAN": ("#eda100", "D"),
    "NDVI": ("#e87ba4", "v"),
    "NTL_MEAN": ("#008300", "P"),
    "LULC_WATER_COV": ("#6250d6", "X"),
    "NDWI": ("#e34948", "*"),
}
OTHER_STYLE = ("#8c8c8c", ".")
# 割合の図で個別に描く変数の下限（どれかの条件で全体に対する割合がこの値以上）
HIGHLIGHT_MIN_SHARE = 0.05

# シナリオごとの色とマーカー（RQ2 の主指標の図）
SCENARIO_STYLES = {SATELLITE_ONLY: ("#2a78d6", "o"), LIMITED: ("#eb6834", "s")}
AREA_LINESTYLES = {ROI: "-", SURVEY: "--"}
# RQ3 の図のモデルごとの色とマーカー
MODEL_STYLES = {"rf": ("#2a78d6", "o", "RF"), "linear": ("#eb6834", "s", "MLR")}
BAR_COLOR = "#2a78d6"
ZERO_LINE_COLOR = "#52514e"
FIGURE_DPI = 200
# 「°」を和文フォントで描くと全角幅になり「° C」と空くため、数式の書式（欧文フォント）で描く
DEGREE_CELSIUS = r"$^{\circ}$C"
# 割合の図で、変数ごとの点と反復の幅の縦棒が重ならないよう横にずらす幅（横軸の目盛り間隔に対する比）
DODGE_WIDTH = 0.035
LEGEND_HANDLE_LENGTH = 3.5

RQ1_SHAP_NAME = "rq1_shap_importance.png"
RQ2_RELATIVE_RMSE_NAME = "rq2_relative_rmse.png"
RQ2_SHAP_SHARE_NAME = "rq2_shap_share.png"
RQ3_DIFFERENCE_NAME = "rq3_scenario_difference.png"

OUTPUT_ROOT = Path("data") / "output"
DEFAULT_OUTPUT_DIR = Path("images") / "results"
# 採用構成の保存済み結果（scripts/reproducibility_targets.json の対象と同じラン）
DEFAULT_SHAP_CSVS = {
    SATELLITE_ONLY: OUTPUT_ROOT
    / "satellite_only_cellbased"
    / PRIMARY_OBSERVATION_ID
    / f"dataset_satellite_only_{PRIMARY_OBSERVATION_ID}_hanoi_30m_shap_importance.csv",
    LIMITED: OUTPUT_ROOT
    / "limited"
    / PRIMARY_OBSERVATION_ID
    / (
        f"dataset_limited_{PRIMARY_OBSERVATION_ID}"
        "_hanoi_30m_both_bh_mean_wi_none_shap_importance.csv"
    ),
}
RQ2_SUMMARY_DIR = OUTPUT_ROOT / "rq2_scale_area" / PRIMARY_OBSERVATION_ID
DEFAULT_RQ2_RUNS_CSV = RQ2_SUMMARY_DIR / "rq2_runs.csv"
DEFAULT_RQ2_SHAP_RANKS_CSV = RQ2_SUMMARY_DIR / "rq2_shap_ranks.csv"
DEFAULT_RQ2_STABILITY_CSV = RQ2_SUMMARY_DIR / "rq2_rank_stability_features.csv"
REPEATED_COMPARISON_NAME = "repeated_comparison_evaluation_cells_seed42_results.json"
DEFAULT_RQ3_REPEATED_JSONS = {
    ROI: OUTPUT_ROOT / "common_evaluation" / PRIMARY_OBSERVATION_ID / REPEATED_COMPARISON_NAME,
    SURVEY: OUTPUT_ROOT
    / "common_evaluation"
    / f"{PRIMARY_OBSERVATION_ID}_area_survey"
    / REPEATED_COMPARISON_NAME,
}
# RQ3 の図に載せる指標（R² と RMSE は単位が違うため別の軸に描く）
RQ3_PANELS = (
    ("r2", "Spatial CV の R² の差", ("rf_r2", "linear_r2")),
    ("rmse", f"Spatial CV の RMSE の差（{DEGREE_CELSIUS}）", ("rf_rmse", "linear_rmse")),
)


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


def require_feature_labels(features: Iterable[str]) -> None:
    """すべての変数に論文での呼び方があるかを確かめる。

    Args:
        features: 列名の並び。
    Returns:
        None
    Raises:
        KeyError: 対応表に無い列名がある場合（列名のまま図に残さないため）。
    """
    for feature in set(features):
        feature_label(feature)


def _require_columns(table: pd.DataFrame, columns: tuple[str, ...], source: Path) -> None:
    """表に必要な列がそろっているかを確かめる。

    Args:
        table: 読み込んだ表。
        columns: 必要な列名。
        source: エラーメッセージに出す入力ファイル。
    Returns:
        None
    Raises:
        ValueError: 列が欠けている場合。
    """
    missing = [column for column in columns if column not in table.columns]
    if missing:
        raise ValueError(f"{source} に必要な列がありません: {missing}")


def load_shap_importance(path: Path) -> pd.DataFrame:
    """分析スクリプトが保存した SHAP 重要度の CSV を、描画用の表に整える。

    Args:
        path: ``*_shap_importance.csv``（列 ``feature``・``mean_abs_shap``）。
    Returns:
        ``feature``・``label``・``mean_abs_shap`` の列を持ち、平均絶対 SHAP の大きい順に
        並べた表。
    Raises:
        ValueError: 列が欠けている場合、行が無い場合、変数が重複する場合。
        KeyError: 対応表に無い変数がある場合。
    """
    table = pd.read_csv(path)
    _require_columns(table, ("feature", "mean_abs_shap"), path)
    if table.empty:
        raise ValueError(f"{path} に変数の行がありません")
    if table["feature"].duplicated().any():
        raise ValueError(f"{path} に同じ変数が複数あります")
    table = table.sort_values("mean_abs_shap", ascending=False, ignore_index=True)
    table["label"] = table["feature"].map(feature_label)
    return table[["feature", "label", "mean_abs_shap"]]


def _check_rq2_conditions(table: pd.DataFrame, source: Path) -> None:
    """RQ2 の表が、シナリオ × 範囲 × 解像度の全条件を 1 行ずつ持つかを確かめる。

    Args:
        table: 条件の列（``scenario``・``analysis_area``・``scale_m``）を持つ表。
        source: エラーメッセージに出す入力ファイル。
    Returns:
        None
    Raises:
        ValueError: 条件が欠けている、または重複している場合。
    """
    counts = table.groupby(["scenario", "analysis_area", "scale_m"]).size()
    expected = pd.MultiIndex.from_product([SCENARIOS, AREAS, SCALES_M])
    missing = [key for key in expected if key not in counts.index]
    duplicated = counts[counts > 1].index.tolist()
    if missing or duplicated:
        raise ValueError(
            f"{source} の RQ2 の条件がそろっていません: 欠け {missing}・重複 {duplicated}"
        )


def _select_rq2_main(table: pd.DataFrame) -> pd.DataFrame:
    """RQ2 の主な比較のラン（本体・区画長 2,700 m・シード 42）だけを取り出す。

    Args:
        table: ``group``・``block_size_m``・``random_state`` の列を持つ表。
    Returns:
        絞り込んだ表。
    """
    selected = (
        (table["group"] == RQ2_MAIN_GROUP)
        & (table["block_size_m"] == RQ2_BLOCK_SIZE_M)
        & (table["random_state"] == RQ2_MAIN_SEED)
    )
    return table[selected]


def load_rq2_relative_rmse(path: Path) -> pd.DataFrame:
    """RQ2 のラン一覧から、主指標（RF の RMSE ÷ LST の標準偏差）の表を作る。

    Args:
        path: ``rq2_runs.csv``。
    Returns:
        ``scenario``・``analysis_area``・``scale_m``・``relative_rmse``・``reference_only`` の列を
        持ち、シナリオ・範囲・解像度の順に並べた表。
    Raises:
        ValueError: 列が欠けている場合、条件が欠けている・重複している場合、
            ``reference_only`` 列が真偽値でない場合。
    """
    runs = pd.read_csv(path)
    columns = ("scenario", "analysis_area", "scale_m", "cv_rf_rmse_over_lst_std", "reference_only")
    _require_columns(runs, ("group", "block_size_m", "random_state", *columns), path)
    table = _select_rq2_main(runs)[list(columns)].rename(
        columns={"cv_rf_rmse_over_lst_std": "relative_rmse"}
    )
    _check_rq2_conditions(table, path)
    if not pd.api.types.is_bool_dtype(table["reference_only"]):
        # 文字列のまま真偽に変えると "False" も真になるため、真偽値として読めない列は止める
        raise ValueError(f"{path} の reference_only 列が真偽値として読めません")
    return table.sort_values(["scenario", "analysis_area", "scale_m"], ignore_index=True)


def load_rq2_shap_shares(ranks_path: Path, stability_path: Path) -> pd.DataFrame:
    """RQ2 の SHAP の割合（シード 42）に、都心部のシードを変えた反復の幅を加える。

    Args:
        ranks_path: ``rq2_shap_ranks.csv``（ランごと・変数ごとの割合と順位）。
        stability_path: ``rq2_rank_stability_features.csv``（都心部の 10 シードの最小・最大）。
    Returns:
        ``scenario``・``analysis_area``・``scale_m``・``feature``・``share``・``rank``・
        ``share_min``・``share_max`` の列を持つ表。反復をしていない全域の
        ``share_min``・``share_max`` は欠損値である。
    Raises:
        ValueError: 列が欠けている場合、条件が欠けている・重複している場合、
            条件によって変数の組が違う場合、都心部の変数に反復の幅が無い場合。
        KeyError: 対応表に無い変数がある場合。
    """
    ranks = pd.read_csv(ranks_path)
    _require_columns(
        ranks,
        (
            "scenario",
            "group",
            "scale_m",
            "analysis_area",
            "block_size_m",
            "random_state",
            "feature",
            "shap_share",
            "shap_rank",
        ),
        ranks_path,
    )
    stability = pd.read_csv(stability_path)
    _require_columns(
        stability,
        (
            "scenario",
            "scale_m",
            "analysis_area",
            "block_size_m",
            "feature",
            "share_min",
            "share_max",
        ),
        stability_path,
    )
    table = _select_rq2_main(ranks).rename(columns={"shap_share": "share", "shap_rank": "rank"})
    keys = ["scenario", "analysis_area", "scale_m"]
    _check_rq2_conditions(table.drop_duplicates(keys), ranks_path)
    if table.duplicated([*keys, "feature"]).any():
        raise ValueError(f"{ranks_path} に同じ条件・同じ変数の行が複数あります")
    for scenario, group in table.groupby("scenario"):
        feature_sets = group.groupby(keys)["feature"].apply(frozenset)
        if feature_sets.nunique() != 1:
            raise ValueError(f"{ranks_path} の {scenario} は条件によって変数の組が違います")
    require_feature_labels(table["feature"])
    stability = stability[stability["block_size_m"] == RQ2_BLOCK_SIZE_M]
    merged = table.merge(
        stability[[*keys, "feature", "share_min", "share_max"]],
        on=[*keys, "feature"],
        how="left",
        validate="one_to_one",
    )
    # 都心部の幅が 1 変数でも欠けると、図ではその変数の縦棒が黙って消えるため、先に止める
    # （全域は反復していないため、幅の欠損を許す）
    survey = merged[merged["analysis_area"] == SURVEY]
    missing = survey[survey[["share_min", "share_max"]].isna().any(axis=1)]
    if not missing.empty:
        conditions = sorted(
            {(row.scenario, row.scale_m, row.feature) for row in missing.itertuples()}
        )
        raise ValueError(f"{stability_path} に都心部の反復の幅がない条件があります: {conditions}")
    columns = [*keys, "feature", "share", "rank", "share_min", "share_max"]
    return merged[columns].sort_values([*keys, "rank"], ignore_index=True)


def load_rq3_intervals(paths: dict[str, Path]) -> pd.DataFrame:
    """20 シードの反復比較の結果から、シナリオの差と補正 t 区間の表を作る。

    Args:
        paths: 範囲（``roi``・``survey``）→ ``repeated_comparison_*_results.json`` のパス。
    Returns:
        ``analysis_area``・``metric``・``mean_difference``・``lower``・``upper`` の列を持つ表。
        差の向きは 衛星＋公開GISデータ − 衛星データのみ である。
    Raises:
        ValueError: 範囲が足りない場合、ファイルの範囲が指定と違う場合、指標が無い場合。
    """
    if set(paths) != set(AREAS):
        raise ValueError(f"RQ3 の反復比較は {AREAS} の両方を指定してください: {sorted(paths)}")
    metrics = [metric for _, _, panel_metrics in RQ3_PANELS for metric in panel_metrics]
    rows = []
    for area in AREAS:
        path = paths[area]
        results = json.loads(Path(path).read_text(encoding="utf-8"))
        recorded_area = results.get("analysis_area")
        if recorded_area != area:
            raise ValueError(f"{path} の範囲が {area} ではありません: {recorded_area}")
        recorded = results.get("repeated_kfold", {}).get("metrics", {})
        for metric in metrics:
            if metric not in recorded:
                raise ValueError(f"{path} に指標 {metric} の補正 t 区間がありません")
            corrected = recorded[metric]["corrected"]
            rows.append(
                {
                    "analysis_area": area,
                    "metric": metric,
                    "mean_difference": recorded[metric]["mean_difference"],
                    "lower": corrected["lower"],
                    "upper": corrected["upper"],
                }
            )
    return pd.DataFrame(rows)


def build_shap_importance_figure(tables: dict[str, pd.DataFrame]) -> Figure:
    """RQ1: 2 シナリオの平均絶対 SHAP を横棒で並べる。

    Args:
        tables: シナリオ → :func:`load_shap_importance` の戻り値。
    Returns:
        描いた図。
    Raises:
        ValueError: シナリオが足りない場合。
    """
    if set(tables) != set(SCENARIOS):
        raise ValueError(f"RQ1 の図は {SCENARIOS} の両方の表が必要です: {sorted(tables)}")
    heights = [len(tables[scenario]) for scenario in SCENARIOS]
    fig, axes = plt.subplots(
        2,
        1,
        figsize=(6.4, 1.2 + 0.32 * sum(heights)),
        sharex=True,
        gridspec_kw={"height_ratios": heights},
    )
    for ax, scenario in zip(axes, SCENARIOS, strict=True):
        table = tables[scenario]
        positions = range(len(table))
        ax.barh(positions, table["mean_abs_shap"], color=BAR_COLOR, height=0.6)
        ax.set_yticks(list(positions), table["label"])
        ax.invert_yaxis()
        for position, value in zip(positions, table["mean_abs_shap"], strict=True):
            ax.text(value, position, f" {value:.2f}", va="center", fontsize=8)
        ax.set_title(SCENARIO_LABELS[scenario], fontsize=10, loc="left")
        ax.grid(axis="x", alpha=0.3)
        ax.spines[["top", "right"]].set_visible(False)
    axes[-1].set_xlabel(f"平均絶対 SHAP（{DEGREE_CELSIUS}）")
    # 値の注記が右端で切れないよう、横軸に余白を足す
    maximum = max(table["mean_abs_shap"].max() for table in tables.values())
    axes[-1].set_xlim(0, maximum * 1.15)
    fig.tight_layout()
    return fig


def _scale_positions() -> dict[int, int]:
    """解像度を横軸の位置（等間隔）に対応させる。

    Returns:
        解像度（m）→ 横軸の位置。
    """
    return {scale: index for index, scale in enumerate(SCALES_M)}


def _set_scale_axis(ax: plt.Axes) -> None:
    """横軸を解像度の目盛りにする。

    Args:
        ax: 対象の軸。
    Returns:
        None
    """
    ax.set_xticks(range(len(SCALES_M)), [f"{scale} m" for scale in SCALES_M])
    ax.set_xlim(-0.3, len(SCALES_M) - 0.7)
    ax.set_xlabel("グリッド解像度")


def build_relative_rmse_figure(table: pd.DataFrame) -> Figure:
    """RQ2: 主指標（RMSE ÷ LST の標準偏差）を解像度ごとに線で結ぶ。

    参考値のラン（ラン一覧の ``reference_only`` が真。都心部 × 300 m）は、白抜きの
    マーカーと点線で描く。

    Args:
        table: :func:`load_rq2_relative_rmse` の戻り値。
    Returns:
        描いた図。
    Raises:
        ValueError: 参考値のランが、同じ系列の参考値でないランより細かい解像度にある場合
            （参考値を系列の末尾に点線でつなぐ描き方が成り立たないため）。
    """
    positions = _scale_positions()
    fig, ax = plt.subplots(figsize=(6.4, 4.2))
    for scenario in SCENARIOS:
        color, marker = SCENARIO_STYLES[scenario]
        for area in AREAS:
            data = table[(table["scenario"] == scenario) & (table["analysis_area"] == area)]
            data = data.sort_values("scale_m")
            main = data[~data["reference_only"]]
            reference = data[data["reference_only"]]
            if not reference.empty and reference["scale_m"].min() < main["scale_m"].max():
                raise ValueError(
                    f"{scenario}・{area} の参考値のランが、"
                    "参考値でないランより細かい解像度にあります"
                )
            style = {"color": color, "linewidth": 2, "markersize": 8}
            ax.plot(
                main["scale_m"].map(positions),
                main["relative_rmse"],
                marker=marker,
                linestyle=AREA_LINESTYLES[area],
                **style,
            )
            if not reference.empty:
                # 参考値へは点線でつなぎ、白抜きのマーカーで区別する
                joined = pd.concat([main.tail(1), reference])
                ax.plot(
                    joined["scale_m"].map(positions),
                    joined["relative_rmse"],
                    linestyle=":",
                    **style,
                )
                ax.plot(
                    reference["scale_m"].map(positions),
                    reference["relative_rmse"],
                    marker=marker,
                    linestyle="none",
                    markerfacecolor="white",
                    **style,
                )
    reference_runs = table.loc[table["reference_only"], ["analysis_area", "scale_m"]]
    reference_conditions = "・".join(
        f"{AREA_LABELS[area]}の {scale} m"
        for area, scale in reference_runs.drop_duplicates().itertuples(index=False)
    )
    handles = [
        Line2D(
            [],
            [],
            color=SCENARIO_STYLES[scenario][0],
            marker=SCENARIO_STYLES[scenario][1],
            linestyle=AREA_LINESTYLES[area],
            linewidth=2,
            markersize=8,
            label=f"{SCENARIO_LABELS[scenario]}・{AREA_LABELS[area]}",
        )
        for scenario in SCENARIOS
        for area in AREAS
    ]
    if reference_conditions:
        handles.append(
            Line2D(
                [],
                [],
                color=ZERO_LINE_COLOR,
                marker="o",
                markerfacecolor="white",
                linestyle=":",
                label=f"{reference_conditions}（参考値）",
            )
        )
    ax.legend(
        handles=handles,
        fontsize=8,
        frameon=False,
        loc="lower left",
        handlelength=LEGEND_HANDLE_LENGTH,
    )
    _set_scale_axis(ax)
    ax.set_ylabel("RMSE ÷ LST の標準偏差（Spatial CV・RF）")
    ax.set_ylim(0, None)
    ax.grid(axis="y", alpha=0.3)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    return fig


def highlighted_features(table: pd.DataFrame, scenario: str) -> list[str]:
    """割合の図で個別に描く変数を、シナリオごとに選ぶ。

    どれかの条件で割合が ``HIGHLIGHT_MIN_SHARE`` 以上の変数を、30 m・全域の割合の大きい順に
    返す。描画の設定（色・マーカー）が無い変数は「その他」にまとめ、その旨を警告する
    （割合の大きい変数が黙って「その他」に入るのを防ぐため）。

    Args:
        table: :func:`load_rq2_shap_shares` の戻り値。
        scenario: シナリオの識別子。
    Returns:
        個別に描く変数の列名。
    """
    data = table[table["scenario"] == scenario]
    maximum = data.groupby("feature")["share"].max()
    candidates = maximum[maximum >= HIGHLIGHT_MIN_SHARE].index
    unstyled = sorted(feature for feature in candidates if feature not in FEATURE_STYLES)
    if unstyled:
        logger.warning(
            "割合が %.0f%% 以上ですが描画の設定が無いため「その他」にまとめます（%s）: %s",
            HIGHLIGHT_MIN_SHARE * 100,
            scenario,
            unstyled,
        )
    base = data[(data["analysis_area"] == ROI) & (data["scale_m"] == SCALES_M[0])]
    order = base.set_index("feature")["share"].sort_values(ascending=False).index
    return [feature for feature in order if feature in candidates and feature in FEATURE_STYLES]


def build_shap_share_figure(table: pd.DataFrame) -> Figure:
    """RQ2: 平均絶対 SHAP の割合を、シナリオ × 範囲ごとに解像度で並べる。

    都心部は、シードを変えた 10 回の反復の最小〜最大を縦棒で示す。割合の小さい変数は
    「その他」に合算する（合算の反復の幅は記録が無いため描かない）。

    Args:
        table: :func:`load_rq2_shap_shares` の戻り値。
    Returns:
        描いた図。
    """
    positions = _scale_positions()
    fig, axes = plt.subplots(2, 2, figsize=(8.0, 7.6), sharex=True, sharey=True)
    highlighted = {scenario: highlighted_features(table, scenario) for scenario in SCENARIOS}
    # 凡例は変数の多いシナリオ（衛星＋公開GISデータ）の並びを先にする
    legend_features: list[str] = []
    for scenario in reversed(SCENARIOS):
        legend_features += [f for f in highlighted[scenario] if f not in legend_features]
    has_other = False
    for row_no, scenario in enumerate(SCENARIOS):
        features = highlighted[scenario]
        for col_no, area in enumerate(AREAS):
            ax = axes[row_no, col_no]
            data = table[(table["scenario"] == scenario) & (table["analysis_area"] == area)]
            for feature_no, feature in enumerate(features):
                color, marker = FEATURE_STYLES[feature]
                series = data[data["feature"] == feature].sort_values("scale_m")
                dodge = (feature_no - (len(features) - 1) / 2) * DODGE_WIDTH
                x = series["scale_m"].map(positions) + dodge
                share = series["share"] * 100
                ax.plot(x, share, color=color, marker=marker, linewidth=2, markersize=7)
                if series["share_min"].notna().all():
                    ax.vlines(
                        x,
                        series["share_min"] * 100,
                        series["share_max"] * 100,
                        color=color,
                        linewidth=1.2,
                        alpha=0.6,
                    )
            others = data[~data["feature"].isin(features)]
            if not others.empty:
                has_other = True
                total = others.groupby("scale_m")["share"].sum().sort_index()
                color, marker = OTHER_STYLE
                ax.plot(
                    total.index.map(positions),
                    total * 100,
                    color=color,
                    marker=marker,
                    linewidth=1.5,
                    linestyle="--",
                )
            ax.set_title(f"{SCENARIO_LABELS[scenario]}・{AREA_LABELS[area]}", fontsize=10)
            ax.grid(axis="y", alpha=0.3)
            ax.spines[["top", "right"]].set_visible(False)
    for ax in axes[1]:
        _set_scale_axis(ax)
    for ax in axes[:, 0]:
        ax.set_ylabel("平均絶対 SHAP の割合（%）")
    axes[0, 0].set_ylim(0, None)
    handles = [
        Line2D(
            [],
            [],
            color=FEATURE_STYLES[feature][0],
            marker=FEATURE_STYLES[feature][1],
            linewidth=2,
            label=feature_label(feature),
        )
        for feature in legend_features
    ]
    if has_other:
        handles.append(
            Line2D(
                [],
                [],
                color=OTHER_STYLE[0],
                marker=OTHER_STYLE[1],
                linestyle="--",
                label="その他の変数の合計",
            )
        )
    fig.legend(
        handles=handles,
        loc="lower center",
        ncol=3,
        fontsize=8,
        frameon=False,
        handlelength=LEGEND_HANDLE_LENGTH,
    )
    fig.tight_layout(rect=(0, 0.09, 1, 1))
    return fig


def build_scenario_difference_figure(table: pd.DataFrame) -> Figure:
    """RQ3: シナリオの差（衛星＋公開GISデータ − 衛星データのみ）と補正 t 区間を描く。

    Args:
        table: :func:`load_rq3_intervals` の戻り値。
    Returns:
        描いた図。
    """
    fig, axes = plt.subplots(1, len(RQ3_PANELS), figsize=(7.2, 3.6))
    offsets = {"rf": -0.12, "linear": 0.12}
    for ax, (_, title, metrics) in zip(axes, RQ3_PANELS, strict=True):
        for metric in metrics:
            model = metric.split("_")[0]
            color, marker, _ = MODEL_STYLES[model]
            data = table[table["metric"] == metric].set_index("analysis_area").loc[list(AREAS)]
            x = [index + offsets[model] for index in range(len(AREAS))]
            ax.errorbar(
                x,
                data["mean_difference"],
                yerr=[
                    data["mean_difference"] - data["lower"],
                    data["upper"] - data["mean_difference"],
                ],
                color=color,
                marker=marker,
                markersize=8,
                linestyle="none",
                capsize=4,
                linewidth=1.5,
            )
        ax.axhline(0, color=ZERO_LINE_COLOR, linewidth=1)
        ax.set_xticks(range(len(AREAS)), [AREA_LABELS[area] for area in AREAS])
        ax.set_xlim(-0.6, len(AREAS) - 0.4)
        ax.set_title(title, fontsize=10)
        ax.grid(axis="y", alpha=0.3)
        ax.spines[["top", "right"]].set_visible(False)
    handles = [
        Line2D([], [], color=color, marker=marker, linestyle="none", markersize=8, label=label)
        for color, marker, label in MODEL_STYLES.values()
    ]
    fig.legend(handles=handles, loc="lower center", ncol=len(handles), fontsize=8, frameon=False)
    fig.tight_layout(rect=(0, 0.07, 1, 1))
    return fig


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


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    """コマンドライン引数を解析する。

    Args:
        argv: 引数のリスト。``None`` なら ``sys.argv`` を使う。
    Returns:
        解析済み引数。
    """
    parser = argparse.ArgumentParser(description="保存済みの分析結果から論文の結果の図を描く。")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="図の出力先（リポジトリルート基準の相対パス可）",
    )
    parser.add_argument(
        "--satellite-only-shap-csv", type=Path, default=DEFAULT_SHAP_CSVS[SATELLITE_ONLY]
    )
    parser.add_argument("--limited-shap-csv", type=Path, default=DEFAULT_SHAP_CSVS[LIMITED])
    parser.add_argument("--rq2-runs-csv", type=Path, default=DEFAULT_RQ2_RUNS_CSV)
    parser.add_argument("--rq2-shap-ranks-csv", type=Path, default=DEFAULT_RQ2_SHAP_RANKS_CSV)
    parser.add_argument("--rq2-stability-csv", type=Path, default=DEFAULT_RQ2_STABILITY_CSV)
    parser.add_argument("--rq3-roi-json", type=Path, default=DEFAULT_RQ3_REPEATED_JSONS[ROI])
    parser.add_argument("--rq3-survey-json", type=Path, default=DEFAULT_RQ3_REPEATED_JSONS[SURVEY])
    return parser.parse_args(argv)


def _resolve(path: Path) -> Path:
    """入力の相対パスをリポジトリルート基準で解決する。

    Args:
        path: 入力のパス。
    Returns:
        絶対パス。
    """
    return path if path.is_absolute() else PROJECT_ROOT / path


def main(argv: list[str] | None = None) -> list[Path]:
    """保存済みの結果を読み、4 枚の図を保存する。

    Args:
        argv: 引数のリスト。``None`` なら ``sys.argv`` を使う。
    Returns:
        保存した図のパス。
    """
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    # 画面の無い環境でも描画できるようにする。テストからも import されるモジュールのため、
    # 最上位ではなく main() の中で設定する（CodingRule.md 5.2）
    matplotlib.use("Agg")
    args = parse_arguments(argv)
    logger.info("和文フォント: %s", configure_fonts())
    output_dir = args.output_dir
    shap_tables = {
        SATELLITE_ONLY: load_shap_importance(_resolve(args.satellite_only_shap_csv)),
        LIMITED: load_shap_importance(_resolve(args.limited_shap_csv)),
    }
    shares = load_rq2_shap_shares(
        _resolve(args.rq2_shap_ranks_csv), _resolve(args.rq2_stability_csv)
    )
    intervals = load_rq3_intervals(
        {ROI: _resolve(args.rq3_roi_json), SURVEY: _resolve(args.rq3_survey_json)}
    )
    figures = [
        (build_shap_importance_figure(shap_tables), RQ1_SHAP_NAME),
        (
            build_relative_rmse_figure(load_rq2_relative_rmse(_resolve(args.rq2_runs_csv))),
            RQ2_RELATIVE_RMSE_NAME,
        ),
        (build_shap_share_figure(shares), RQ2_SHAP_SHARE_NAME),
        (build_scenario_difference_figure(intervals), RQ3_DIFFERENCE_NAME),
    ]
    saved = [save_figure(fig, output_dir / name) for fig, name in figures]
    for path in saved:
        logger.info("図を保存しました: %s", path)
    return saved


if __name__ == "__main__":
    main()
