"""GBA 建物被覆率を基準に、GLC_FCS30D と Esri 10m LULC の市街地クラスの対応を評価する。

両 LULC の市街地クラス（GLC の 190 Impervious surfaces、Esri の 7 Built area）は
画素数で約2倍食い違う。食い違いが「郊外の散在住宅の扱いの差」によるのかを、
測定の種類が異なる GBA 建物ポリゴンの被覆率と突き合わせて確かめる。

方法上の要点:
- 面積率は**既存のパラメータテーブルを再利用する**（``src.analysis.urban_params`` が
  正準グリッド上に算出した ``build_gba`` の ``BUILD_COV``、``lulc_glc2022`` /
  ``lulc_esri2022`` の ``LULC_BUILT_COV`` ほか、``mask_roi`` の ``IN_ANALYSIS_AREA``）。
  正準グリッドは投影座標系（EPSG:5897）上で切られており、面積率は EPSG:4326 のまま
  測った値ではない。本スクリプトは ``cell_id`` で結合して評価指標だけを計算し、
  面積率そのものは計算し直さない（主結果と同じ値を評価するため）
- 評価対象は ROI と重なり（``IN_ANALYSIS_AREA == 1``）、かつ両 LULC の有効画素率が
  ``MIN_VALID_RATIO`` 以上のセルとする。ROI 境界のセルはラスタのクリップ余白を含み、
  LULC の面積率は有効画素で正規化される一方、建物被覆率はセル全体の面積で割られる
  ため、そのまま比べると分母が食い違う
- GBA も真値ではない。GBA は建物の屋根だけを捉え、道路・舗装面などの人工被覆を
  含まない。現地の建物を漏れなく検出できているかも未検証で、元画像の時期も LULC
  （2022年版）と完全にはそろわない。そのため「建物が無いのに市街地」のセル
  （過剰検出）は誤分類とは限らず、本スクリプトはどちらの LULC が正しいかを判定しない。
  指標名も「一致」「対応」とする
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

from src.analysis.urban_params.config import resolve_table_path
from src.common.config import DEFAULT_OPEN_GIS_OUTPUT_DIR, PROJECT_ROOT
from src.common.dataset_tables import (
    load_param_table,
)
from src.common.log_setup import configure_logging
from src.common.paired_stats import build_paired_statistics
from src.common.summary import build_provenance, save_summary

logger = logging.getLogger(__name__)

SCRIPT_MODULE = "src.analysis.validate_lulc_built_with_gba"

# 結果が依存する、生成スクリプト以外のコード（陳腐化チェックの監視対象）。テーブルの読み込みは
# `src/common/dataset_tables.py` にあり、build_dataset.py は同じ読み込みでデータセットを作る
# スクリプトとして監視する。
WATCH_PATHS = ("src/analysis/build_dataset.py", "src/common/paired_stats.py")

CITY = "hanoi"
DEFAULT_SCALES = (30, 90, 300)
DEFAULT_PARAMS_DIR = PROJECT_ROOT / "data" / "output" / "params"
DEFAULT_LABEL = "hanoi_2022"

CELL_ID_COLUMN = "cell_id"
MASK_TABLE = "mask_roi"
BUILDING_TABLE = "build_gba"
# 出力列の接頭辞 -> パラメータテーブル名。
LULC_TABLES: dict[str, str] = {"GLC": "lulc_glc2022", "ESRI": "lulc_esri2022"}
# LULC テーブルから読む列。結合後は ``{接頭辞}_{列名}`` で区別する。
LULC_READ_COLUMNS = ("LULC_BUILT_COV", "LULC_CROP_COV", "LULC_VALID_RATIO")

# 評価対象とするセルの、両 LULC の有効画素率の下限。
MIN_VALID_RATIO = 0.99
# セルを「市街地」「農地」と判定する面積率の閾値（セルの過半を占めるか）。
BUILT_THRESHOLD = 0.5
CROP_THRESHOLD = 0.5
# 「建物あり」とみなす建物被覆率の閾値。0.0 は「0 より大きい」を表す。
BUILDING_THRESHOLDS = (0.0, 0.05, 0.10)
# 建物被覆率の階級の境界（右閉区間）。最初の階級は 0 ちょうどのセルとする。
BUILDING_BIN_EDGES = (0.0, 0.05, 0.10, 0.20, 0.30, 1.0)

# 推論の検証に使うセル区分。判定は上から順に行い、先に当てはまった区分に入れる。
CATEGORY_LABELS: dict[str, str] = {
    "glc_crop_esri_built": "GLC 農地・Esri 市街地",
    "both_built": "両者とも市街地",
    "glc_built_esri_other": "GLC 市街地・Esri 市街地以外",
    "both_crop": "両者とも農地",
    "other": "その他",
}


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    """コマンドライン引数を解釈する。

    Args:
        argv: 引数のリスト。None のときはコマンドラインの引数を使う。

    Returns:
        解釈した引数。
    """
    parser = argparse.ArgumentParser(
        description="GBA 建物被覆率を基準に GLC・Esri の市街地率の対応を評価する"
    )
    parser.add_argument(
        "--params-dir",
        type=Path,
        default=DEFAULT_PARAMS_DIR,
        help="パラメータテーブルの格納ルート（既定: data/output/params）",
    )
    parser.add_argument(
        "--scales",
        type=int,
        nargs="+",
        default=list(DEFAULT_SCALES),
        help="評価するグリッド解像度（m）",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OPEN_GIS_OUTPUT_DIR,
        help="出力先ディレクトリ（既定: data/output/open_gis）",
    )
    parser.add_argument("--label", default=DEFAULT_LABEL, help="出力ファイル名に付ける識別子")
    return parser.parse_args(argv)


def resolve_output_paths(output_dir: Path, label: str) -> dict[str, Path]:
    """出力ファイルのパスを決める。

    Args:
        output_dir: 出力先ディレクトリ。
        label: ファイル名に付ける識別子（例: ``hanoi_2022``）。

    Returns:
        ``summary``・``bins``・``categories`` をキーとするパスの辞書。
    """
    stem = f"lulc_built_vs_gba_{label}"
    return {
        "summary": output_dir / f"{stem}_summary.json",
        "bins": output_dir / f"{stem}_bins.csv",
        "categories": output_dir / f"{stem}_categories.csv",
    }


def input_table_paths(params_dir: Path, scale: int) -> list[Path]:
    """1スケール分の入力テーブルのパスを返す（来歴の記録用）。

    Args:
        params_dir: パラメータテーブルの格納ルート。
        scale: グリッド解像度（m）。

    Returns:
        マスク・建物・LULC 2版のテーブルのパス。
    """
    table_names = [MASK_TABLE, BUILDING_TABLE, *LULC_TABLES.values()]
    return [resolve_table_path(CITY, scale, name, params_dir) for name in table_names]


def load_scale_table(params_dir: Path, scale: int) -> pd.DataFrame:
    """1スケール分のマスク・建物・LULC テーブルを ``cell_id`` で結合する。

    4テーブルは同じ正準グリッドから作られ、同じセル集合を持つはずである。
    食い違う場合は結合でセルが黙って落ちるため、例外にする。

    Args:
        params_dir: パラメータテーブルの格納ルート。
        scale: グリッド解像度（m）。

    Returns:
        ``cell_id``・``IN_ANALYSIS_AREA``・``BUILD_COV`` と、LULC ごとの
        ``{GLC|ESRI}_LULC_BUILT_COV`` / ``_LULC_CROP_COV`` / ``_LULC_VALID_RATIO`` を持つ表。

    Raises:
        ValueError: テーブル間でセル集合が一致しない場合、または必要な列が無い場合。
    """
    mask = load_param_table(MASK_TABLE, CITY, scale, params_dir)
    building = load_param_table(BUILDING_TABLE, CITY, scale, params_dir)
    frames = [
        _require_columns(mask, [CELL_ID_COLUMN, "IN_ANALYSIS_AREA"], MASK_TABLE),
        _require_columns(building, [CELL_ID_COLUMN, "BUILD_COV"], BUILDING_TABLE),
    ]
    for prefix, table_name in LULC_TABLES.items():
        lulc = load_param_table(table_name, CITY, scale, params_dir)
        lulc = _require_columns(lulc, [CELL_ID_COLUMN, *LULC_READ_COLUMNS], table_name)
        frames.append(lulc.rename(columns={name: f"{prefix}_{name}" for name in LULC_READ_COLUMNS}))

    expected_count = len(frames[0])
    for frame in frames[1:]:
        if len(frame) != expected_count:
            raise ValueError(
                f"{scale}m のテーブル間で行数が一致しません: {expected_count} vs {len(frame)}"
            )

    merged = frames[0]
    for frame in frames[1:]:
        merged = merged.merge(frame, on=CELL_ID_COLUMN, how="inner", validate="one_to_one")
    if len(merged) != expected_count:
        raise ValueError(
            f"{scale}m のテーブル間で cell_id の集合が一致しません"
            f"（結合前 {expected_count} 行・結合後 {len(merged)} 行）"
        )
    return merged


def _require_columns(table: pd.DataFrame, columns: Sequence[str], table_name: str) -> pd.DataFrame:
    """必要な列が揃っているかを確かめ、その列だけを返す。

    Args:
        table: 読み込んだテーブル。
        columns: 必要な列名。
        table_name: エラーメッセージに使うテーブル名。

    Returns:
        ``columns`` の列だけを持つ表。

    Raises:
        ValueError: 必要な列が無い場合。
    """
    missing = [name for name in columns if name not in table.columns]
    if missing:
        raise ValueError(f"{table_name} に {', '.join(missing)} 列がありません")
    return table[list(columns)]


def select_evaluation_cells(
    table: pd.DataFrame, min_valid_ratio: float = MIN_VALID_RATIO
) -> tuple[pd.DataFrame, dict[str, int]]:
    """評価対象のセルを選び、除外の内訳を数える。

    除外は「ROI 外 → 有効画素率が下限未満 → 値の欠測」の順に判定し、各セルを
    最初に当てはまった理由で1回だけ数える。

    Args:
        table: ``load_scale_table()`` の戻り値。
        min_valid_ratio: 両 LULC の有効画素率の下限。

    Returns:
        ``(評価対象セルの表, 除外の内訳)`` のタプル。内訳は
        ``total``・``outside_roi``・``low_valid_ratio``・``missing_value``・``evaluated``。
    """
    in_roi = table["IN_ANALYSIS_AREA"] == 1
    valid_ratio_ok = (table["GLC_LULC_VALID_RATIO"] >= min_valid_ratio) & (
        table["ESRI_LULC_VALID_RATIO"] >= min_valid_ratio
    )
    value_columns = ["BUILD_COV", *(f"{prefix}_LULC_BUILT_COV" for prefix in LULC_TABLES)]
    value_columns += [f"{prefix}_LULC_CROP_COV" for prefix in LULC_TABLES]
    has_values = table[value_columns].notna().all(axis=1)

    selected = in_roi & valid_ratio_ok & has_values
    counts = {
        "total": int(len(table)),
        "outside_roi": int((~in_roi).sum()),
        "low_valid_ratio": int((in_roi & ~valid_ratio_ok).sum()),
        "missing_value": int((in_roi & valid_ratio_ok & ~has_values).sum()),
        "evaluated": int(selected.sum()),
    }
    return table.loc[selected].reset_index(drop=True), counts


def building_present_mask(building_cov: np.ndarray, threshold: float) -> np.ndarray:
    """「建物あり」とみなすセルの真偽配列を返す。

    Args:
        building_cov: 建物被覆率。
        threshold: 閾値。0 のときは「0 より大きい」、それ以外は「閾値以上」で判定する。

    Returns:
        真偽配列。
    """
    if threshold == 0:
        return building_cov > 0
    return building_cov >= threshold


def summarize_continuous(building_cov: np.ndarray, built_cov: np.ndarray) -> dict[str, Any]:
    """建物被覆率と LULC 市街地率の連続値としての対応を求める。

    Args:
        building_cov: 建物被覆率（基準側）。
        built_cov: LULC の市街地率（比較側）。

    Returns:
        相関・誤差（``build_paired_statistics``）に、市街地率を建物被覆率で回帰した
        傾き・切片・決定係数、両者の平均と平均の比、市街地判定セルに含まれる
        建物面積の割合（捕捉率）を加えた辞書。
    """
    statistics = build_paired_statistics(building_cov, built_cov)
    if building_cov.size == 0:
        # 平均・回帰が定義できない。NaN はサマリー JSON に書けないため None で揃える
        statistics.update(
            building_cov_mean=None,
            built_cov_mean=None,
            built_to_building_mean_ratio=None,
            ols_slope=None,
            ols_intercept=None,
            ols_r_squared=None,
            building_area_capture_ratio=None,
        )
        return statistics
    statistics["building_cov_mean"] = float(np.mean(building_cov, dtype=np.float64))
    statistics["built_cov_mean"] = float(np.mean(built_cov, dtype=np.float64))
    statistics["built_to_building_mean_ratio"] = (
        statistics["built_cov_mean"] / statistics["building_cov_mean"]
        if statistics["building_cov_mean"] > 0
        else None
    )
    if statistics.get("pearson_r") is not None:
        regression = stats.linregress(building_cov, built_cov)
        statistics["ols_slope"] = float(regression.slope)
        statistics["ols_intercept"] = float(regression.intercept)
        statistics["ols_r_squared"] = float(regression.rvalue**2)
    else:
        statistics.update(ols_slope=None, ols_intercept=None, ols_r_squared=None)

    building_total = float(np.sum(building_cov, dtype=np.float64))
    built_flag = built_cov >= BUILT_THRESHOLD
    statistics["building_area_capture_ratio"] = (
        float(np.sum(building_cov[built_flag], dtype=np.float64)) / building_total
        if building_total > 0
        else None
    )
    return statistics


def summarize_binary(
    building_cov: np.ndarray,
    built_cov: np.ndarray,
    building_threshold: float,
    built_threshold: float = BUILT_THRESHOLD,
) -> dict[str, Any]:
    """建物の有無と市街地判定の一致状況（見落とし・過剰検出）を数える。

    「建物なし」は閾値によらず建物被覆率が 0 ちょうどのセルとする。閾値を上げた
    ときに「建物なし」へ少量の建物を持つセルが混ざり、過剰検出を水増ししないため。

    Args:
        building_cov: 建物被覆率。
        built_cov: LULC の市街地率。
        building_threshold: 「建物あり」の閾値（``building_present_mask()`` を参照）。
        built_threshold: 市街地と判定する市街地率の閾値。

    Returns:
        セル数と率の辞書。分母が 0 の率は None。
    """
    present = building_present_mask(building_cov, building_threshold)
    absent = building_cov == 0
    built = built_cov >= built_threshold

    present_count = int(present.sum())
    built_count = int(built.sum())
    omission_count = int((present & ~built).sum())
    commission_count = int((absent & built).sum())
    return {
        "building_threshold": building_threshold,
        "building_present_cells": present_count,
        "building_absent_cells": int(absent.sum()),
        "built_cells": built_count,
        "omission_cells": omission_count,
        "omission_rate": omission_count / present_count if present_count else None,
        "commission_cells": commission_count,
        "commission_rate": commission_count / built_count if built_count else None,
    }


def assign_building_bins(building_cov: pd.Series) -> pd.Series:
    """建物被覆率を階級に割り当てる。

    最初の階級は 0 ちょうど、以降は ``BUILDING_BIN_EDGES`` の右閉区間とする。

    Args:
        building_cov: 建物被覆率。

    Returns:
        階級のラベル（例: ``0``・``(0, 0.05]``）。
    """
    edges = BUILDING_BIN_EDGES
    labels = ["0"] + [
        f"({lower:g}, {upper:g}]" for lower, upper in zip(edges[:-1], edges[1:], strict=True)
    ]
    # 被覆率は丸め誤差で1をわずかに超え得るため、最後の境界は無限大にして取りこぼさない
    cut_edges = [-np.inf, 0.0, *edges[1:-1], np.inf]
    return pd.cut(building_cov, bins=cut_edges, labels=labels, right=True)


def summarize_bins(table: pd.DataFrame, scale: int) -> pd.DataFrame:
    """建物被覆率の階級ごとに、両 LULC の市街地率と市街地判定の割合を集計する。

    Args:
        table: 評価対象セルの表。
        scale: グリッド解像度（m）。

    Returns:
        階級ごとの集計表。
    """
    grouped = table.groupby(assign_building_bins(table["BUILD_COV"]), observed=False)
    result = pd.DataFrame(
        {
            "cells": grouped.size(),
            "building_cov_mean": grouped["BUILD_COV"].mean(),
        }
    )
    for prefix in LULC_TABLES:
        column = f"{prefix}_LULC_BUILT_COV"
        result[f"{prefix.lower()}_built_cov_mean"] = grouped[column].mean()
        result[f"{prefix.lower()}_built_cell_share"] = grouped[column].apply(
            lambda values: float((values >= BUILT_THRESHOLD).mean()) if len(values) else np.nan
        )
    result.index = result.index.astype(str)
    result = result.rename_axis("building_cov_bin").reset_index()
    result.insert(0, "scale_m", scale)
    return result


def assign_categories(table: pd.DataFrame) -> pd.Series:
    """両 LULC の判定の組み合わせでセルを区分する。

    Args:
        table: 評価対象セルの表。

    Returns:
        ``CATEGORY_LABELS`` のキーを値に持つ系列。
    """
    glc_built = table["GLC_LULC_BUILT_COV"] >= BUILT_THRESHOLD
    glc_crop = table["GLC_LULC_CROP_COV"] >= CROP_THRESHOLD
    esri_built = table["ESRI_LULC_BUILT_COV"] >= BUILT_THRESHOLD
    esri_crop = table["ESRI_LULC_CROP_COV"] >= CROP_THRESHOLD
    # 面積率がちょうど 0.5 ずつのセルは両方の条件に当てはまり得るため、上から順に判定する
    conditions = [
        glc_crop & esri_built,
        glc_built & esri_built,
        glc_built & ~esri_built,
        glc_crop & esri_crop,
    ]
    keys = list(CATEGORY_LABELS)
    return pd.Series(np.select(conditions, keys[:-1], default=keys[-1]), index=table.index)


def summarize_categories(table: pd.DataFrame, scale: int) -> pd.DataFrame:
    """セル区分ごとの建物被覆率を集計する。

    Args:
        table: 評価対象セルの表。
        scale: グリッド解像度（m）。

    Returns:
        区分ごとの集計表（区分は ``CATEGORY_LABELS`` の順）。セルが無く定義できない値は
        NaN とする（サマリー JSON へ書くときは ``frame_to_records()`` が None に置き換える）。
    """
    categories = assign_categories(table)
    building_total = float(table["BUILD_COV"].sum())
    rows = []
    for key, label in CATEGORY_LABELS.items():
        building_cov = table.loc[categories == key, "BUILD_COV"]
        count = int(len(building_cov))
        rows.append(
            {
                "scale_m": scale,
                "category": key,
                "category_label": label,
                "cells": count,
                "cell_share": count / len(table) if len(table) else np.nan,
                "building_cov_mean": float(building_cov.mean()) if count else np.nan,
                "building_cov_median": float(building_cov.median()) if count else np.nan,
                "building_present_share": float((building_cov > 0).mean()) if count else np.nan,
                "building_cov_ge_0_10_share": (
                    float((building_cov >= 0.10).mean()) if count else np.nan
                ),
                "building_area_share": (
                    float(building_cov.sum()) / building_total if building_total > 0 else np.nan
                ),
            }
        )
    return pd.DataFrame(rows)


def frame_to_records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    """表を JSON に書ける辞書のリストへ変換する（NaN は None に置き換える）。

    Args:
        frame: 変換する表。

    Returns:
        行ごとの辞書のリスト。
    """
    return frame.astype(object).where(frame.notna(), None).to_dict(orient="records")


def evaluate_scale(table: pd.DataFrame, scale: int) -> dict[str, Any]:
    """1スケール分の評価対象セルについて、連続値・二値の指標をまとめる。

    Args:
        table: 評価対象セルの表。
        scale: グリッド解像度（m）。

    Returns:
        LULC ごとの連続値の対応・二値の一致状況と、GLC・Esri 同士の対応の辞書。
    """
    building_cov = table["BUILD_COV"].to_numpy(dtype=np.float64)
    by_source: dict[str, Any] = {}
    for prefix in LULC_TABLES:
        built_cov = table[f"{prefix}_LULC_BUILT_COV"].to_numpy(dtype=np.float64)
        by_source[prefix.lower()] = {
            "continuous": summarize_continuous(building_cov, built_cov),
            "binary": [
                summarize_binary(building_cov, built_cov, threshold)
                for threshold in BUILDING_THRESHOLDS
            ],
        }
    glc_vs_esri = build_paired_statistics(
        table["GLC_LULC_BUILT_COV"].to_numpy(dtype=np.float64),
        table["ESRI_LULC_BUILT_COV"].to_numpy(dtype=np.float64),
    )
    return {"scale_m": scale, "by_source": by_source, "glc_vs_esri_built_cov": glc_vs_esri}


def run(
    params_dir: Path,
    scales: Sequence[int],
    output_paths: dict[str, Path],
) -> dict[str, Any]:
    """全スケールを評価し、サマリー JSON と CSV 2つを書き出す。

    Args:
        params_dir: パラメータテーブルの格納ルート。
        scales: 評価するグリッド解像度（m）。
        output_paths: ``resolve_output_paths()`` の戻り値。

    Returns:
        書き出したサマリー（来歴を含む）。
    """
    scale_results = []
    bin_tables = []
    category_tables = []
    input_paths: list[Path] = []
    for scale in scales:
        logger.info("%dm のテーブルを読み込みます", scale)
        table = load_scale_table(params_dir, scale)
        evaluated, counts = select_evaluation_cells(table)
        logger.info("%dm: 評価対象 %d / %d セル", scale, counts["evaluated"], counts["total"])
        result = evaluate_scale(evaluated, scale)
        result["cell_counts"] = counts
        scale_results.append(result)
        bin_tables.append(summarize_bins(evaluated, scale))
        category_tables.append(summarize_categories(evaluated, scale))
        input_paths.extend(input_table_paths(params_dir, scale))

    summary: dict[str, Any] = {
        "description": "GBA 建物被覆率を基準とした GLC_FCS30D・Esri 10m LULC の市街地率の対応",
        "parameters": {
            "city": CITY,
            "scales_m": list(scales),
            "grid_crs": "EPSG:5897（正準グリッド。面積率は既存のパラメータテーブルの値）",
            "min_valid_ratio": MIN_VALID_RATIO,
            "built_threshold": BUILT_THRESHOLD,
            "crop_threshold": CROP_THRESHOLD,
            "building_thresholds": list(BUILDING_THRESHOLDS),
            "building_bin_edges": list(BUILDING_BIN_EDGES),
            "tables": {"mask": MASK_TABLE, "building": BUILDING_TABLE, "lulc": LULC_TABLES},
        },
        "notes": [
            "評価対象は IN_ANALYSIS_AREA == 1 かつ GLC・Esri の LULC_VALID_RATIO が"
            " min_valid_ratio 以上で、値が欠測していないセル。",
            "市街地判定は LULC_BUILT_COV >= built_threshold。建物ありは BUILD_COV が閾値以上"
            "（閾値 0 は 0 より大きい）、建物なしは BUILD_COV == 0。",
            "omission_rate は建物ありのセルのうち市街地と判定されないセルの割合、"
            "commission_rate は市街地と判定されたセルのうち建物なしのセルの割合。",
            "building_area_capture_ratio は市街地と判定されたセルに含まれる建物面積の割合。",
            "GBA は道路・舗装面を含まず、検出漏れの有無も未検証で、元画像の時期も LULC と"
            "完全にはそろわないため、commission は誤分類を意味しない。",
            "BUILD_COV は建物を 10m の fine グリッドへ画素中心で判定してラスタ化し、平均した値"
            "（30m では 1/9 刻み）。fine 画素の中心に掛からない小さな建物は 0 として数えられる。",
            "セル区分は GLC・Esri の LULC_*_COV が閾値以上かで判定し、上から順に割り当てる。",
        ],
        "scales": scale_results,
        "categories": frame_to_records(pd.concat(category_tables, ignore_index=True)),
    }
    logger.info("来歴メタデータ（入力ファイルのハッシュ等）を記録します")
    summary["provenance"] = build_provenance(
        SCRIPT_MODULE, input_paths=input_paths, extra_watch_paths=WATCH_PATHS
    )

    output_paths["summary"].parent.mkdir(parents=True, exist_ok=True)
    save_summary(summary, output_paths["summary"])
    pd.concat(bin_tables, ignore_index=True).to_csv(
        output_paths["bins"], index=False, encoding="utf-8"
    )
    pd.concat(category_tables, ignore_index=True).to_csv(
        output_paths["categories"], index=False, encoding="utf-8"
    )
    return summary


def main(argv: list[str] | None = None) -> None:
    """パラメータテーブルを読み、評価結果を書き出す。

    Args:
        argv: コマンドライン引数のリスト（parse_arguments に渡す）。
    """
    configure_logging()
    args = parse_arguments(argv)
    output_paths = resolve_output_paths(args.output_dir, args.label)
    run(args.params_dir, args.scales, output_paths)
    for path in output_paths.values():
        print(f"書き出しました: {path}")


if __name__ == "__main__":
    main()
