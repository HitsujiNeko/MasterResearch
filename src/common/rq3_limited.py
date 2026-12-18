"""RQ3 の衛星＋オープンGISデータ（limited）の定義（列・構成・既定の入出力先・有効母集団）。"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
from sklearn.decomposition import PCA
from sklearn.preprocessing import StandardScaler

from src.common.analysis_dataset import (
    ANALYSIS_AREA_ROI,
    DEFAULT_REQUIRED_MASK_COLUMNS,
    IN_ANALYSIS_AREA_COLUMN,
    LST_VALID_RATIO_COLUMN,
    analysis_area_output_part,
    filter_valid_rows,
    load_analysis_dataset,
    require_analysis_area_columns,
    resolve_analysis_area_mask_columns,
    valid_population_mask_column,
)
from src.common.config import PRIMARY_OBSERVATION_ID, PROJECT_ROOT

# 分析対象は30m・単一観測日（2022-09-06 03:23:58Z）に限定する
# （Satellite Onlyと同じ制約。他日時・他スケールの拡張は別途行う）。
DEFAULT_DATASET_PATH = (
    PROJECT_ROOT
    / "data"
    / "output"
    / "datasets"
    / f"dataset_limited_{PRIMARY_OBSERVATION_ID}_hanoi_30m.gpkg"
)


DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "data" / "output" / "limited" / PRIMARY_OBSERVATION_ID


# 説明変数はブロック単位で持ち、`resolve_feature_columns()` が変数セット・建物高さ
# 構成の指定に応じて組み立てる。比較軸を「分光指数 vs 被覆率型」に絞るため、変数
# セットで差し替えるのは SPECTRAL と LULC の2ブロックだけで、それ以外は全構成に
# 共通して入れる。建物高さブロックはこれとは独立に `--building-height` で差し替える
# （`resolve_building_height_columns` 参照）。
BUILDING_FOOTPRINT_FEATURE_COLUMNS = ["BUILD_COV", "BUILD_DEN"]


# 建物高さが取れる建物が1つも無いセルでNULLになる列（`_aggregate_heights`参照）。
BUILDING_HEIGHT_MEAN_COLUMN = "BUILD_H_MEAN"


BUILDING_HEIGHT_MAX_COLUMN = "BUILD_H_MAX"


BUILDING_HEIGHT_COLUMNS = [BUILDING_HEIGHT_MEAN_COLUMN, BUILDING_HEIGHT_MAX_COLUMN]


# 建物ブロック以外の共通ベース列。
OTHER_BASE_FEATURE_COLUMNS = ["ROAD_DEN", "ELEV_MEAN"]


# 共通ベースの既定の並び（建物高さ2列を投入する `both` 構成）。相関行列の対象列
# （`ALL_CANDIDATE_FEATURE_COLUMNS`）は建物高さ構成に依らずこの並びを使うため、
# 高さ2列を含んだ形のまま保つ。
BASE_FEATURE_COLUMNS = [
    *BUILDING_FOOTPRINT_FEATURE_COLUMNS,
    *BUILDING_HEIGHT_COLUMNS,
    *OTHER_BASE_FEATURE_COLUMNS,
]


VEGETATION_INDEX_COLUMN = "NDVI"


BUILT_UP_INDEX_COLUMN = "NDBI"


NDWI_COLUMN = "NDWI"


MNDWI_COLUMN = "MNDWI"


# 分光指数ブロックの既定（水指数 ndwi 構成）の並び。水指数の構成（`--water-index`）に
# 応じた投入列は `resolve_spectral_columns` が組み立てる。
SPECTRAL_FEATURE_COLUMNS = [VEGETATION_INDEX_COLUMN, BUILT_UP_INDEX_COLUMN, NDWI_COLUMN]


# 非NULLを要求する分光指数列。水指数の構成に依らず4列すべてを要求し、構成間で
# 母数・標本を揃える（`resolve_filter_columns` 参照）。
SPECTRAL_FILTER_COLUMNS = [*SPECTRAL_FEATURE_COLUMNS, MNDWI_COLUMN]


NIGHTLIGHT_FEATURE_COLUMNS = ["NTL_MEAN"]


# 土地被覆は雪氷を除く7クラスすべてがテーブルに出力される。7クラスの面積率の和は
# 有効セルで1になるため、そのまま投入するとダミー変数トラップと同一構造の完全な
# 線形従属になる。参照クラスを1つ除外して構成制約を解消する（除外するクラスは
# ROI で最大の農地。urban_structure_parameters.md §2.2 が正本）。
LULC_ALL_COVERAGE_COLUMNS = [
    "LULC_WATER_COV",
    "LULC_TREE_COV",
    "LULC_CROP_COV",
    "LULC_BUILT_COV",
    "LULC_RANGE_COV",
    "LULC_WETLAND_COV",
    "LULC_BARE_COV",
]


LULC_REFERENCE_COLUMN = "LULC_CROP_COV"


LULC_FEATURE_COLUMNS = [
    column for column in LULC_ALL_COVERAGE_COLUMNS if column != LULC_REFERENCE_COLUMN
]


# 人口密度のデータソース識別子と、対応する列名。3版は概念（居住人口／実効人口）も
# 観測年も異なる別変数であり、データセットには3版とも結合されている。モデルへ
# 投入する版は `--population-source` で選ぶ。
POPULATION_SOURCE_COLUMNS = {
    "worldpop2020": "POP_DEN_WORLDPOP2020",
    "landscan2020": "POP_DEN_LANDSCAN2020",
    "landscan2023": "POP_DEN_LANDSCAN2023",
}


# 人口を1変数も投入しない構成を指定するための値。他の値とは併用できない。
POPULATION_SOURCE_NONE = "none"


DEFAULT_POPULATION_SOURCES = ["worldpop2020"]


# 人口ソース識別子から、対応する有効域品質列名（`build_dataset.py` の
# `add_auxiliary_quality_columns` が付与する列）への対応。列名の生成規則は
# `src.common.analysis_dataset.valid_population_mask_column` を共有し、
# `build_dataset.py` 側と文字列として重複定義しない（列名が食い違う回帰を
# 構造的に防ぐ）。接尾辞はソース識別子の大文字形であり、`ParamSet.column_suffix`
# の命名規則（`src.analysis.urban_params.config.population_param_set` 参照）と
# 一致する。
POPULATION_SOURCE_MASK_COLUMNS = {
    source: valid_population_mask_column(source.upper()) for source in POPULATION_SOURCE_COLUMNS
}


# 夜間光の有効域品質列。`NIGHTLIGHT_FEATURE_COLUMNS` はどの変数セットでも常に
# 投入するため、人口ソースの選択に関わらず常に要求する。
VALID_NTL_MASK_COLUMN = "VALID_NTL_MASK"


# 変数セットの選択肢。spectral / coverage は分光指数と被覆率型のどちらが LST を
# よりよく説明するかを対比するための構成であり、both は両方を投入した構成。
VARIABLE_SET_SPECTRAL = "spectral"


VARIABLE_SET_COVERAGE = "coverage"


VARIABLE_SET_BOTH = "both"


VARIABLE_SETS = (VARIABLE_SET_SPECTRAL, VARIABLE_SET_COVERAGE, VARIABLE_SET_BOTH)


DEFAULT_VARIABLE_SET = VARIABLE_SET_BOTH


# 建物高さ構成の選択肢。`BUILD_H_MEAN` と `BUILD_H_MAX` は同一の建物ポリゴンから
# 集計した高さであり強く相関するため、2列とも投入するとVIFが危険水準へ達する。
# both は2列とも投入する構成、mean / max はどちらか1列だけを投入する構成、
# pc1 は2列を標準化して第1主成分へ合成した1列を投入する構成
# （`resolve_building_height_columns` / `add_building_height_pc1` 参照）。
BUILDING_HEIGHT_MODE_BOTH = "both"


BUILDING_HEIGHT_MODE_MEAN = "mean"


BUILDING_HEIGHT_MODE_MAX = "max"


BUILDING_HEIGHT_MODE_PC1 = "pc1"


BUILDING_HEIGHT_MODES = (
    BUILDING_HEIGHT_MODE_BOTH,
    BUILDING_HEIGHT_MODE_MEAN,
    BUILDING_HEIGHT_MODE_MAX,
    BUILDING_HEIGHT_MODE_PC1,
)


# 既定は mean。3構成を同一セル上で比較した結果、VIFはいずれも危険水準を大きく下回り
# （1.72〜1.83）、説明力・重要度・SHAPに区別できる差が無かったため、
# 「セル内の平均建物高さ」として物理的な意味が直接読める生の観測列を採った
# （比較の実測値と判断は
# `docs/03_results/limited_analysis/limited_analysis_multicollinearity.md` 6.4節を正本とする）。
# **出力名の省略基準は既定ではなく both という値であり**（`resolve_output_stem` 参照）、
# この既定変更で既存ランの出力ファイル名は動かない。
DEFAULT_BUILDING_HEIGHT_MODE = BUILDING_HEIGHT_MODE_MEAN


# 主成分構成でのみ作る合成列。入力データセットには存在しない
# （`add_building_height_pc1` が分析サンプル上で追加する）。
BUILDING_HEIGHT_PC1_COLUMN = "BUILD_H_PC1"


# 水指数ブロックの構成の選択肢。NDVI と NDWI はどちらも NIR を含み符号が逆であるため
# 構造的に強い負の相関を持ち、両方を投入すると VIF が危険水準（>10）に達する。
# ndwi は従来どおり NDVI・NDBI・NDWI を投入する構成、none は NDWI を除外する構成、
# pc1 は NDVI と NDWI を標準化して第1主成分へ合成した1列で2列を置き換える構成、
# mndwi は NDWI を NIR を含まない MNDWI（GREEN と SWIR1）へ差し替える構成
# （`resolve_spectral_columns` / `add_vegetation_water_pc1` 参照）。
WATER_INDEX_MODE_NDWI = "ndwi"


WATER_INDEX_MODE_NONE = "none"


WATER_INDEX_MODE_PC1 = "pc1"


WATER_INDEX_MODE_MNDWI = "mndwi"


WATER_INDEX_MODES = (
    WATER_INDEX_MODE_NDWI,
    WATER_INDEX_MODE_NONE,
    WATER_INDEX_MODE_PC1,
    WATER_INDEX_MODE_MNDWI,
)


# 既定は none（NDWI を除外）。4構成を同一セル上で比較した結果、none・pc1 は共線性を
# 解消する（VIF 最大 3.24）一方、mndwi は NDVI・NDBI との共線性が残った（MNDWI は
# 定義上 NDWI と NDBI からほぼ決まる）。none は pc1 と説明力が同程度で、物理的な意味を
# 直接読める列だけで構成できるため採った。事前に決めた採用手順（ndwi 維持）から外れた
# 経緯・根拠と比較の実測値は
# `docs/03_results/limited_analysis/limited_analysis_multicollinearity.md` 6.5節を正本とする。
# **出力名の省略基準は既定ではなく ndwi という値であり**（`resolve_output_stem` 参照）、
# この既定変更で既存ランの出力ファイル名は動かない（既定のランには `_wi_none` が付く）。
DEFAULT_WATER_INDEX_MODE = WATER_INDEX_MODE_NONE


# 水指数の主成分構成でのみ作る合成列。入力データセットには存在しない
# （`add_vegetation_water_pc1` が分析サンプル上で追加する）。
VEGETATION_WATER_PC1_COLUMN = "VEG_WATER_PC1"


# 相関行列の対象となる「拡張後の全候補列」。VIF が実際に投入した特徴量列を対象と
# するのに対し、相関行列は変数セットの選択によらず同じ範囲で算出する。人口3版
# どうし・参照クラスを含む土地被覆7クラス全部のように、特定の変数セットには同時に
# 入らない組み合わせも診断対象に含めるためである。
# MNDWI も水指数の構成に依らず対象に含め、`NDVI × MNDWI` を全ランで実測できるようにする。
ALL_CANDIDATE_FEATURE_COLUMNS = [
    *BASE_FEATURE_COLUMNS,
    *SPECTRAL_FILTER_COLUMNS,
    *LULC_ALL_COVERAGE_COLUMNS,
    *NIGHTLIGHT_FEATURE_COLUMNS,
    *POPULATION_SOURCE_COLUMNS.values(),
]


TARGET_COLUMN = "LST"


VALID_GIS_MASK_COLUMN = "VALID_GIS_MASK"
# 既定では VALID_GIS_MASK を課さない（`--require-valid-gis-mask` で課す）
DEFAULT_REQUIRE_VALID_GIS_MASK = False


# BUILDING_HEIGHT_COLUMNSの0補完可否を判定する基準列。両方0なら「建物が無い」ため
# 0mとみなす（BUILD_COV単独では小規模建物の取りこぼしを誤検出するため、
# BUILD_DENとのAND条件にする。fill_missing_building_heightsのdocstring参照）。
BUILD_COVERAGE_COLUMN = "BUILD_COV"


BUILD_DENSITY_COLUMN = "BUILD_DEN"


# 建物高さを補完した行を追跡するための内部一時列。フィルタ・サンプリングを経ても
# どのセルが補完対象だったかを追えるようにするための列で、`filter_valid_rows` /
# `sample_dataset` は列を素通りさせる（`.loc[mask]` / `.sample()` は他の列を
# 保持するため）。最終的な戻り値（`sampled`）には残さない（内部実装の詳細のため）。
BUILDING_HEIGHT_FILLED_COLUMN = "_BUILDING_HEIGHT_FILLED"


# 建物の有無を表す2値列（1.0: 建物あり、0.0: 建物なし）。入力データセットには無く、
# `compute_building_existence` が分析時に `BUILD_COV > 0 OR BUILD_DEN > 0` から導出する
# （`build_valid_population` が補完後の全行へ付ける）。
# 建物高さの0補完（`fill_missing_building_heights`）が「建物が無い」とみなす条件の
# ちょうど否定であり、有効母集団では「補完したセル ⇔ BUILD_EXISTS == 0」が成り立つ
# （`validate_building_existence_matches_fill` が検査する）。
BUILD_EXISTS_COLUMN = "BUILD_EXISTS"


# 建物の有無の扱いの構成。0補完した建物高さ0mには「建物が無い」ことと「低い建物」
# が混ざって入るため、`BUILD_H_MEAN` の寄与を「建物の有無」と「高さ」に分けて読む
# ための構成を切り替えられるようにする。
# none は従来どおり（0補完のみ・有無の列を投入しない）、flag は `BUILD_EXISTS` を
# 説明変数に加える、stratify は `BUILD_EXISTS == 1` のセルだけで学習・評価する。
BUILDING_EXISTENCE_MODE_NONE = "none"


BUILDING_EXISTENCE_MODE_FLAG = "flag"


BUILDING_EXISTENCE_MODE_STRATIFY = "stratify"


BUILDING_EXISTENCE_MODES = (
    BUILDING_EXISTENCE_MODE_NONE,
    BUILDING_EXISTENCE_MODE_FLAG,
    BUILDING_EXISTENCE_MODE_STRATIFY,
)


# 既定は none（主結果のランと同じ構成）。出力名の省略基準も none という値であり
# （`resolve_output_stem` 参照）、既存ランの出力ファイル名は動かない。
DEFAULT_BUILDING_EXISTENCE_MODE = BUILDING_EXISTENCE_MODE_NONE


def resolve_population_columns(population_sources: Sequence[str]) -> list[str]:
    """人口密度のデータソース指定を列名へ変換する。

    Args:
        population_sources: `--population-source` の値
            （`POPULATION_SOURCE_COLUMNS` のキー、または `POPULATION_SOURCE_NONE`）。
    Returns:
        投入する人口密度の列名リスト。`POPULATION_SOURCE_NONE` を指定した場合は空。
    Raises:
        ValueError: 未知のデータソース識別子が含まれる場合、または
            `POPULATION_SOURCE_NONE` が他の値と併用されている場合。
    """
    if list(population_sources) == [POPULATION_SOURCE_NONE]:
        return []

    # 併用は `parse_arguments` でも弾いているが、本関数を直接呼ぶ経路では
    # 「未知のデータソース」という誤った理由のエラーになるため、ここでも判定する。
    if POPULATION_SOURCE_NONE in population_sources:
        raise ValueError(
            f"{POPULATION_SOURCE_NONE} は他の人口密度データソースと併用できません: "
            f"{list(population_sources)}。"
        )

    unknown = [source for source in population_sources if source not in POPULATION_SOURCE_COLUMNS]
    if unknown:
        raise ValueError(
            f"未知の人口密度データソースです: {unknown}"
            f"（対応: {', '.join(POPULATION_SOURCE_COLUMNS)}）。"
        )
    return [POPULATION_SOURCE_COLUMNS[source] for source in population_sources]


def resolve_auxiliary_mask_columns(population_sources: Sequence[str]) -> list[str]:
    """人口・夜間光の有効域品質列を、選択した人口ソースに応じて組み立てる。

    人口・夜間光は非NULL要求（`feature_columns`）ではなくこの品質列でフィルタする
    （理由は `resolve_filter_columns` のdocstring参照）。夜間光
    （`NIGHTLIGHT_FEATURE_COLUMNS`）は `--population-source` の値に関わらず
    常に投入するため、`VALID_NTL_MASK_COLUMN` は無条件で含める。

    Args:
        population_sources: `--population-source` の値。
    Returns:
        `filter_valid_rows` の `required_mask_columns` へ追加する品質列名の
        リスト（選択した人口ソースごとの品質列 + `VALID_NTL_MASK_COLUMN`）。
        `POPULATION_SOURCE_NONE` を指定した場合は `VALID_NTL_MASK_COLUMN` のみ。
    Raises:
        ValueError: 未知のデータソース識別子が含まれる場合、または
            `POPULATION_SOURCE_NONE` が他の値と併用されている場合
            （`resolve_population_columns` の検証を再利用する）。
    """
    # 列名自体は使わないが、`resolve_population_columns` の検証（未知のデータ
    # ソース・NONEの併用）を再利用し、同じ検証ロジックを二重に持たない。
    resolve_population_columns(population_sources)
    if list(population_sources) == [POPULATION_SOURCE_NONE]:
        return [VALID_NTL_MASK_COLUMN]
    return [
        *(POPULATION_SOURCE_MASK_COLUMNS[source] for source in population_sources),
        VALID_NTL_MASK_COLUMN,
    ]


def resolve_building_height_columns(building_height_mode: str) -> list[str]:
    """建物高さ構成の指定から、モデルへ投入する建物高さ列の列名を求める。

    `BUILD_H_MEAN` と `BUILD_H_MAX` は同一の建物ポリゴンから集計した高さであり
    強く相関する。2列とも投入するとVIFが危険水準（>10）に達し、標準化係数を
    個別の寄与として読めなくなるため、投入する高さ列を切り替えられるようにする。

    **`BUILDING_HEIGHT_MODE_PC1` が返す `BUILDING_HEIGHT_PC1_COLUMN` は入力データ
    セットには存在しない合成列である**（`add_building_height_pc1` が分析サンプル上で
    作る）。そのため非NULL要求のフィルタ列には使えず、`resolve_filter_columns` は
    構成に依らず `BUILDING_HEIGHT_MODE_BOTH` を渡す。

    Args:
        building_height_mode: `BUILDING_HEIGHT_MODES` のいずれか。
    Returns:
        投入する建物高さ列の列名リスト。
    Raises:
        ValueError: `building_height_mode` が対応外の場合。
    """
    if building_height_mode not in BUILDING_HEIGHT_MODES:
        raise ValueError(
            f"対応していない建物高さ構成です: {building_height_mode}"
            f"（対応: {', '.join(BUILDING_HEIGHT_MODES)}）。"
        )
    if building_height_mode == BUILDING_HEIGHT_MODE_BOTH:
        return list(BUILDING_HEIGHT_COLUMNS)
    if building_height_mode == BUILDING_HEIGHT_MODE_MEAN:
        return [BUILDING_HEIGHT_MEAN_COLUMN]
    if building_height_mode == BUILDING_HEIGHT_MODE_MAX:
        return [BUILDING_HEIGHT_MAX_COLUMN]
    return [BUILDING_HEIGHT_PC1_COLUMN]


def resolve_spectral_columns(water_index_mode: str) -> list[str]:
    """水指数の構成の指定から、モデルへ投入する分光指数ブロックの列名を求める。

    NDVI と NDWI はどちらも NIR を含み符号が逆であるため、構造的に強い負の相関を
    持つ（両方を投入すると VIF が危険水準に達する）。この共線性への対処を構成として
    切り替えられるようにする。NDBI はどの構成にも入る。

    **`WATER_INDEX_MODE_PC1` が返す `VEGETATION_WATER_PC1_COLUMN` は入力データ
    セットには存在しない合成列である**（`add_vegetation_water_pc1` が分析サンプル上で
    作る）。そのため非NULL要求のフィルタ列には使えず、`resolve_filter_columns` は
    構成に依らず元の4列（`SPECTRAL_FILTER_COLUMNS`）を要求する。

    Args:
        water_index_mode: `WATER_INDEX_MODES` のいずれか。
    Returns:
        投入する分光指数の列名リスト。
    Raises:
        ValueError: `water_index_mode` が対応外の場合。
    """
    if water_index_mode not in WATER_INDEX_MODES:
        raise ValueError(
            f"対応していない水指数の構成です: {water_index_mode}"
            f"（対応: {', '.join(WATER_INDEX_MODES)}）。"
        )
    if water_index_mode == WATER_INDEX_MODE_NDWI:
        return list(SPECTRAL_FEATURE_COLUMNS)
    if water_index_mode == WATER_INDEX_MODE_NONE:
        return [VEGETATION_INDEX_COLUMN, BUILT_UP_INDEX_COLUMN]
    if water_index_mode == WATER_INDEX_MODE_PC1:
        return [BUILT_UP_INDEX_COLUMN, VEGETATION_WATER_PC1_COLUMN]
    return [VEGETATION_INDEX_COLUMN, BUILT_UP_INDEX_COLUMN, MNDWI_COLUMN]


def validate_building_existence_mode(building_existence_mode: str) -> None:
    """建物の有無の扱いの構成が対応する値かを確かめる。

    Args:
        building_existence_mode: `BUILDING_EXISTENCE_MODES` のいずれか。
    Raises:
        ValueError: `building_existence_mode` が対応外の場合。
    """
    if building_existence_mode not in BUILDING_EXISTENCE_MODES:
        raise ValueError(
            f"対応していない建物の有無の構成です: {building_existence_mode}"
            f"（対応: {', '.join(BUILDING_EXISTENCE_MODES)}）。"
        )


def resolve_feature_columns(
    variable_set: str,
    population_sources: Sequence[str],
    building_height_mode: str = DEFAULT_BUILDING_HEIGHT_MODE,
    water_index_mode: str | None = DEFAULT_WATER_INDEX_MODE,
    building_existence_mode: str = DEFAULT_BUILDING_EXISTENCE_MODE,
) -> list[str]:
    """変数セット・建物高さ構成・水指数構成・人口ソース・建物の有無の構成から、モデルへ投入する説明変数の列名を組み立てる。

    共通ベース（建物・道路・標高・人口・夜間光）を先に並べ、差し替え対象の
    ブロック（分光指数・土地被覆クラス別面積率）を後ろに置く。列順は
    重要度CSV・VIF・SHAPの並び順にそのまま現れるため、構成間で共通部分の
    並びが揃うようにしている。建物高さブロックも共通ベースの位置のまま
    差し替えるため、`building_height_mode` を変えても他の列の並びは動かない。
    分光指数ブロックの中身は `water_index_mode` で差し替える
    （`resolve_spectral_columns` 参照）。

    `building_existence_mode` が flag のときは、建物ブロックの末尾（建物高さ列の後ろ）に
    `BUILD_EXISTS_COLUMN` を加える。他の列の相対的な並びは変えない。この列は入力
    データセットに無い導出列であり（`build_valid_population` が
    `compute_building_existence` で付ける）、非NULL要求のフィルタ列には使わない。
    stratify は投入列を変えない（`BUILD_EXISTS == 1` のセルに絞るため、加えても定数列に
    なる）。

    Args:
        variable_set: `VARIABLE_SETS` のいずれか。
        population_sources: `--population-source` の値。
        building_height_mode: `BUILDING_HEIGHT_MODES` のいずれか。既定は
            `DEFAULT_BUILDING_HEIGHT_MODE`。
        water_index_mode: `WATER_INDEX_MODES` のいずれか。既定は
            `DEFAULT_WATER_INDEX_MODE`。分光指数ブロックを投入しない `coverage` では
            参照しない（CLIでは `coverage` との明示的な併用を `parse_arguments` が拒否し、
            `None` を渡す）。
        building_existence_mode: `BUILDING_EXISTENCE_MODES` のいずれか。既定は
            `DEFAULT_BUILDING_EXISTENCE_MODE`。
    Returns:
        説明変数の列名リスト。
    Raises:
        ValueError: `variable_set`・`building_height_mode`・`water_index_mode`
            （分光指数ブロックを投入する場合）・`building_existence_mode` が対応外の
            場合、または `population_sources` に未知のデータソース識別子が含まれる場合。
    """
    if variable_set not in VARIABLE_SETS:
        raise ValueError(
            f"対応していない変数セットです: {variable_set}（対応: {', '.join(VARIABLE_SETS)}）。"
        )
    validate_building_existence_mode(building_existence_mode)

    existence_columns = (
        [BUILD_EXISTS_COLUMN] if building_existence_mode == BUILDING_EXISTENCE_MODE_FLAG else []
    )
    feature_columns = [
        *BUILDING_FOOTPRINT_FEATURE_COLUMNS,
        *resolve_building_height_columns(building_height_mode),
        *existence_columns,
        *OTHER_BASE_FEATURE_COLUMNS,
        *resolve_population_columns(population_sources),
        *NIGHTLIGHT_FEATURE_COLUMNS,
    ]
    if variable_set in (VARIABLE_SET_SPECTRAL, VARIABLE_SET_BOTH):
        feature_columns.extend(resolve_spectral_columns(water_index_mode))
    if variable_set in (VARIABLE_SET_COVERAGE, VARIABLE_SET_BOTH):
        feature_columns.extend(LULC_FEATURE_COLUMNS)
    return feature_columns


def resolve_filter_columns() -> list[str]:
    """非NULLを要求してフィルタに使う列名を、変数セットに依らず一定に組み立てる。

    **モデルへ投入する列（`resolve_feature_columns`）とは別物である。** フィルタ列を
    投入列と一致させると、変数セットごとにフィルタ後の母数が変わり、`analysis_rq3_limited` の
    目的である「分光指数 vs 被覆率型のどちらが LST をよりよく説明するか」の比較が
    母数差の影響と混ざる。比較軸（`--variable-set`）で母数を揃えるため、3構成の
    和集合＝`both` の列を常に要求する。

    これは衛星有効性の担保も兼ねる。`filter_valid_rows` は `VALID_SATELLITE_MASK`
    を独立の条件として課さず、「分光指数の非NULL要求が包含する」ことを前提にして
    いる。投入列でフィルタすると `coverage` 構成でこの前提が崩れ、分光指数が
    すべてNULLのセル（雲マスク由来の欠測）が `coverage` のときだけ母集団へ
    混入する。

    建物高さ構成（`--building-height`）についても同じ理由で `both` を固定し、
    **投入する高さ列が1本でも `BUILD_H_MEAN`・`BUILD_H_MAX` の両方に非NULLを要求
    する**。片方だけを要求すると、もう片方だけが欠測のセルが構成によって出入りし、
    3構成の比較が母数差と混ざる。主成分構成で投入する `BUILD_H_PC1` は入力データ
    セットに存在しない合成列であり、そもそもフィルタ列には使えない。

    水指数の構成（`--water-index`）についても同じ理由で、**投入する水指数に依らず
    NDVI・NDBI・NDWI・MNDWI の4列すべてに非NULLを要求する**
    （`SPECTRAL_FILTER_COLUMNS`）。このため MNDWI 列を持たないデータセット
    （MNDWI 追加前の衛星指標から作ったもの）は、どの構成でも実行できない。
    主成分構成の `VEG_WATER_PC1` も合成列であり、フィルタ列には使えない。

    **人口・夜間光はここに含めない。** 両者はROIクリップと粗い画素（LandScan約
    920m・VIIRS約460m）に起因する境界帯状の欠測を持ち、この欠測を「非NULL要求の
    副作用」ではなく明示的な有効域として扱う方針にしたため、`build_dataset.py` が
    付与する品質列（`VALID_POP_<ソース>_MASK` / `VALID_NTL_MASK`）で判定する
    （`resolve_auxiliary_mask_columns` 参照。呼び出し側が `required_mask_columns`
    へ追加する）。人口だけ選択した版のみを要求する（3版すべてを要求すると、
    投入しない版の欠測で母数が減る）という既存の考え方は、判定材料を品質列へ
    移してもそのまま引き継ぐ。

    **ここに残す（`feature_columns` で非NULLを要求し続ける）理由**: 品質列へ
    移すと `filter_valid_rows` の判定順序が変わり（`required_mask_columns` は
    `target_available` より前の段階で課される）、`summarize_filter_dropout` の
    列別・要因グループ別の内訳集計（`target_available` を基準とする）から見えなく
    なる。建物・道路・標高・分光指数・土地被覆はラン単位の欠測要因として内訳を
    追う価値があるため、影響範囲をここに限定する。人口・夜間光のROI全域での
    要因別内訳は `diagnose_nodata_dropout.py` が別途担う。

    Returns:
        非NULLを要求する列名リスト。
    """
    return [
        *BUILDING_FOOTPRINT_FEATURE_COLUMNS,
        *BUILDING_HEIGHT_COLUMNS,
        *OTHER_BASE_FEATURE_COLUMNS,
        *SPECTRAL_FILTER_COLUMNS,
        *LULC_FEATURE_COLUMNS,
    ]


def resolve_required_mask_columns(
    population_sources: Sequence[str],
    analysis_area: str = ANALYSIS_AREA_ROI,
    require_valid_gis_mask: bool = False,
) -> tuple[str, ...]:
    """`== 1` を要求する品質列名を、人口ソース・分析対象範囲・感度分析の指定から組み立てる。

    有効母集団の定義の一部であり、`prepare_run` と、シナリオ間で共通の評価セル集合を
    作る処理の両方がこの関数を呼ぶ（条件を呼び出し側で書き直さないため）。
    人口・夜間光は非NULL要求ではなく有効域品質列で判定する
    （`resolve_filter_columns` / `resolve_auxiliary_mask_columns` のdocstring参照）。

    Args:
        population_sources: `--population-source` の値。
        analysis_area: 分析対象範囲（`ANALYSIS_AREAS` のいずれか）。既定は `roi`。
        require_valid_gis_mask: `--require-valid-gis-mask` の値。`True` なら
            `VALID_GIS_MASK_COLUMN` を末尾に加える（感度分析）。
    Returns:
        品質列名のタプル（既定の品質列・分析対象範囲・人口/夜間光・GISマスクの順）。
    Raises:
        ValueError: `analysis_area` が対応外の場合、または `population_sources` が
            不正な場合（`resolve_auxiliary_mask_columns` 参照）。
    """
    required_mask_columns = (
        *DEFAULT_REQUIRED_MASK_COLUMNS,
        *resolve_analysis_area_mask_columns(analysis_area),
        *resolve_auxiliary_mask_columns(population_sources),
    )
    if require_valid_gis_mask:
        required_mask_columns = (*required_mask_columns, VALID_GIS_MASK_COLUMN)
    return required_mask_columns


def drop_constant_features(
    dataframe: pd.DataFrame, feature_columns: Sequence[str]
) -> tuple[list[str], list[str]]:
    """分散が0の特徴量列を、モデル学習・VIF算出の対象から外す。

    定数列を残すと、分散0の列は決定係数を定義できないため `compute_vif` が `inf` を
    返し、**完全共線と同じ形で報告される**。これは実体のある共線性ではなく定数列に
    起因する偽陽性であり、多重共線性の診断そのものを汚染する。

    データ依存の判定にするのは、ソース固定の除外リストでは対応できないためである。
    たとえば主ソース GLC_FCS30D はハノイROIに裸地クラスの画素を1つも持たないため
    `LULC_BARE_COV` が全セルで厳密に0.0になるが、副ソース Esri では非0になりうる。

    **判定は母集団ではなく、渡されたデータフレーム（実運用では分析サンプル）を
    対象に行う。** VIF も同じサンプルで算出するため、判定対象を揃えないと
    「母集団では非定数だがサンプルでは定数」の列が残って VIF が `inf` になる。
    代償として、母集団での出現頻度が低いクラスは `--sample-size` /
    `--random-state` によって除外されたりされなかったりしうる。ラン間で構成が
    変わったことを後から追えるよう、除外した列名は結果JSONへ記録する。

    Args:
        dataframe: 判定対象のデータフレーム（`feature_columns` を含む）。
        feature_columns: 判定する説明変数の列名。
    Returns:
        （残した列名リスト, 除外した列名リスト）のタプル。順序は
        `feature_columns` の並びを保つ。
    """
    kept: list[str] = []
    dropped: list[str] = []
    for column in feature_columns:
        # nunique() は既定でNaNを数えない。ここへ来る時点で filter_valid_rows により
        # 特徴量列は非NULLに揃っているため、0または1なら定数列とみなせる。
        if dataframe[column].nunique(dropna=True) <= 1:
            dropped.append(column)
            continue
        kept.append(column)
    return kept, dropped


def resolve_output_stem(
    dataset_path: Path,
    variable_set: str,
    population_sources: Sequence[str],
    require_valid_gis_mask: bool,
    building_height_mode: str = DEFAULT_BUILDING_HEIGHT_MODE,
    water_index_mode: str | None = DEFAULT_WATER_INDEX_MODE,
    analysis_area: str = ANALYSIS_AREA_ROI,
    building_existence_mode: str = DEFAULT_BUILDING_EXISTENCE_MODE,
) -> str:
    """データセットパスと実行条件から出力ファイル名の接頭辞を求める。

    構成の異なるランを同一ディレクトリへ出力しても上書きしないよう、
    `{データセットstem}_{変数セット}[_bh_{建物高さ}][_wi_{水指数}][_be_{建物の有無}][_pop_{ソース}...][_gismask][_area_{範囲}]`
    の順で組み立てる。これにより出力ファイル名自体が実行条件を示す。

    **省略の基準が人口ソースと建物高さ・水指数で異なる。**

    - **人口ソースは既定（`DEFAULT_POPULATION_SOURCES`）の場合は付けない。**
      既定から変えたランだけが名前に現れるようにして、既存の出力名との差分を
      変数セットの追加だけに抑えるためである。
    - **建物高さは既定ではなく `BUILDING_HEIGHT_MODE_BOTH` という値の場合に付けない。**
      建物高さは比較の結果しだいで `DEFAULT_BUILDING_HEIGHT_MODE` そのものが
      変わりうる軸である。既定を基準に省略すると、既定を変えた瞬間に新しい既定
      （例: `mean`）の出力名が `_bh_mean` 無しの形へ移り、**`both` で実行済みの
      既存ランの出力ファイルと衝突して上書きする**。値を基準にすれば既定を
      変えても既存の出力名は動かない。
    - **水指数も同じ理由で、既定ではなく `WATER_INDEX_MODE_NDWI` という値の場合に
      付けない。** 水指数を持たない `coverage`（`water_index_mode` が `None`）にも
      付けない。
    - **建物の有無も値を基準にし、`BUILDING_EXISTENCE_MODE_NONE` の場合に付けない。**
      none は構成を足す前の主結果のランと同じ処理であり、既存の出力名を動かさない。
    - **`_gismask` は末尾に置く。** 感度分析の印を末尾に付ける既存の規約を保つ。
    - **分析対象範囲は `roi` という値の場合に付けず、それ以外は `_gismask` の後ろに
      `_area_{範囲}` を付ける。** 建物高さ・水指数と同じく値を基準に省略し、
      既存の出力名を動かさない。範囲の絞り込みも感度分析の印として末尾に置く。
      部品の規則は `analysis_area_output_part` に一本化し、Satellite Only と共有する。

    Args:
        dataset_path: 分析用データセットGeoPackageのパス。
        variable_set: `VARIABLE_SETS` のいずれか。
        population_sources: `--population-source` の値。
        require_valid_gis_mask: `VALID_GIS_MASK == 1` を課す感度分析かどうか。
        building_height_mode: `BUILDING_HEIGHT_MODES` のいずれか。既定は
            `DEFAULT_BUILDING_HEIGHT_MODE`。
        water_index_mode: `WATER_INDEX_MODES` のいずれか、または水指数を持たない
            構成での `None`。既定は `DEFAULT_WATER_INDEX_MODE`。
        analysis_area: `ANALYSIS_AREAS` のいずれか。既定は `ANALYSIS_AREA_ROI`。
        building_existence_mode: `BUILDING_EXISTENCE_MODES` のいずれか。既定は
            `DEFAULT_BUILDING_EXISTENCE_MODE`。
    Returns:
        出力ファイル名の接頭辞。
    Raises:
        ValueError: `building_existence_mode` が対応外の場合。
    """
    validate_building_existence_mode(building_existence_mode)
    parts = [dataset_path.stem, variable_set]
    if building_height_mode != BUILDING_HEIGHT_MODE_BOTH:
        parts.append(f"bh_{building_height_mode}")
    if water_index_mode is not None and water_index_mode != WATER_INDEX_MODE_NDWI:
        parts.append(f"wi_{water_index_mode}")
    if building_existence_mode != BUILDING_EXISTENCE_MODE_NONE:
        parts.append(f"be_{building_existence_mode}")
    if list(population_sources) != list(DEFAULT_POPULATION_SOURCES):
        parts.extend(f"pop_{source}" for source in population_sources)
    if require_valid_gis_mask:
        parts.append("gismask")
    area_part = analysis_area_output_part(analysis_area)
    if area_part:
        parts.append(area_part)
    return "_".join(parts)


def fill_missing_building_heights(dataframe: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """建物が存在しないセルに限り、建物高さ列のNULLを0で補完する。

    `BUILD_H_MEAN`/`BUILD_H_MAX` は、高さが取れる建物が1つも無いセルでNULLになる
    （`src.analysis.urban_params.params.buildings._aggregate_heights`）。この
    NULLには「建物が無い」場合と「建物はあるが高さが得られない」場合の2種類が
    混在する。前者のみ「建物が無い ⇒ 建物高さ0m」として0補完し、後者は真の欠落
    として補完せず、後段の `filter_valid_rows` の非NULL要求で除外させる。

    「建物が無い」の判定は `BUILD_COV == 0`（被覆率）単独ではなく
    `BUILD_COV == 0 AND BUILD_DEN == 0`（棟数密度も0）で行う。`BUILD_COV` と
    `BUILD_DEN` は逆方向に取りこぼすため、どちらか一方だけでは「建物が無い」
    を判定できない。`BUILD_COV` はfineグリッドへのラスタ化による近似であり、
    `docs/01_planning/gis_data/gis_data_buildings.md`「小さい建物の取りこぼし」
    に実測があるとおり、30mでは建物の重心が存在するセル（`BUILD_DEN > 0`）の
    14.0%で `BUILD_COV == 0` になる（GBAの建物の80.7%が100m²未満で、fine 10m
    セルの中心を1つも含まない場合に被覆率へ寄与しないため）。逆に `BUILD_DEN`
    は建物重心の帰属方式であるため、輪郭だけが隣セルへ張り出した大きい建物を
    取りこぼす（重心は隣セルに帰属する）。両者のANDを取ることで、どちらか
    一方が拾えれば「建物が無い」とは判定しない実用上の近似としている
    （AND条件も論理的な証明ではなく近似であり、重心が隣セルにあり、かつ
    当該セル内でfineセル中心を1つも覆わない薄い張り出しは両方0になりうる）。

    9変数構成を維持したまま有効域を最大化するためのLimited固有の判断であり、
    シナリオ非依存の `filter_valid_rows` へ暗黙に波及させないよう、共通モジュール
    ではなくこのエントリスクリプト側に置く。呼び出し側は `filter_valid_rows` の
    **前**にこの関数を適用する必要がある。

    **前提（未対応の既知の制約）**: 建物データがROI全域をカバーしていることを
    前提とし、建物データ固有のカバレッジ確認（データが届いていない領域かどうか）
    は行わない。現在の主ソース（GBA）はROI全域取得済みでこの前提が成立している
    （`docs/01_planning/available_gis_data.md` 参照）が、カバレッジが不完全な
    建物データソースへ切り替えた場合、カバレッジ外のセルを「建物が無い」として
    誤って0.0補完しうる。詳細は `docs/02_methods/analysis_workflow.md` の
    該当節を参照。

    Args:
        dataframe: `load_analysis_dataset` の戻り値
            （`BUILDING_HEIGHT_COLUMNS`・`BUILD_COVERAGE_COLUMN`・
            `BUILD_DENSITY_COLUMN` を含む）。
    Returns:
        補完後のデータフレームと、補完したセル数（`BUILDING_HEIGHT_COLUMNS` の
        いずれかを補完した行数。両列とも同時にNULL/非NULLになる想定のため、
        実質的にはどちらの列で数えても同じ値になる）のタプル。
    Raises:
        ValueError: `dataframe` に `BUILDING_HEIGHT_COLUMNS`・
            `BUILD_COVERAGE_COLUMN`・`BUILD_DENSITY_COLUMN` のいずれかの列が
            存在しない場合。
    """
    required_columns = [*BUILDING_HEIGHT_COLUMNS, BUILD_COVERAGE_COLUMN, BUILD_DENSITY_COLUMN]
    missing_columns = [column for column in required_columns if column not in dataframe.columns]
    if missing_columns:
        raise ValueError(f"次の列がデータセットに存在しません: {missing_columns}")

    filled = dataframe.copy()
    # BUILD_COV・BUILD_DENはいずれも建物が1つも無いセルで演算を経ずに厳密な0.0
    # になる（BUILD_COVはfine grid二値マスクの平均、BUILD_DENは建物カウントの
    # 面積除算。いずれも分子が整数0であり丸め誤差は生じない）ため、「==0」の
    # 完全一致比較で「建物が無い」ケースを検出できる。
    no_building_mask = (filled[BUILD_COVERAGE_COLUMN] == 0) & (filled[BUILD_DENSITY_COLUMN] == 0)
    fillable_mask = pd.Series(False, index=filled.index)
    for column in BUILDING_HEIGHT_COLUMNS:
        column_mask = no_building_mask & filled[column].isna()
        fillable_mask |= column_mask
        filled.loc[column_mask, column] = 0.0

    # フィルタ・サンプリング後も「どのセルが補完対象だったか」を追跡できるよう、
    # マスクを列としても残す（呼び出し側の build_filtered_sample が、最終的な
    # 分析サンプルに残った補完セル数を集計するために使う）。
    filled[BUILDING_HEIGHT_FILLED_COLUMN] = fillable_mask
    return filled, int(fillable_mask.sum())


def compute_building_existence(dataframe: pd.DataFrame) -> pd.Series:
    """建物被覆率と建物密度から、建物の有無の2値列（`BUILD_EXISTS_COLUMN`）を求める。

    `BUILD_COV > 0 OR BUILD_DEN > 0` を「建物あり」（1.0）、両方が0を「建物なし」
    （0.0）とする。建物高さの0補完の条件（`fill_missing_building_heights` の
    `BUILD_COV == 0 AND BUILD_DEN == 0`）のちょうど否定であり、2つの判定を
    食い違わせないため、条件をここ以外で書き直さない。判定の取りこぼし
    （両方0だが実際には小さい建物があるセル）は `fill_missing_building_heights` の
    docstring にあるとおり残る。

    **`BUILD_COV`・`BUILD_DEN` のどちらかが NULL のセルは NaN にする。** 片方が
    NULL では「両方0」かどうかを決められないためである。これらのセルは非NULL要求の
    フィルタ（`resolve_filter_columns` は両列を含む）で母集団から外れるため、有効
    母集団には NaN は残らない（主採用の観測の 10 m 版・5 m 版のデータセットでは、
    どちらかが NULL のセルは 0 件だった）。

    Args:
        dataframe: `BUILD_COVERAGE_COLUMN`・`BUILD_DENSITY_COLUMN` を含むデータフレーム。
    Returns:
        `dataframe` と同じインデックスを持つ float の Series（1.0・0.0・NaN）。
        名前は `BUILD_EXISTS_COLUMN`。
    Raises:
        ValueError: `BUILD_COVERAGE_COLUMN`・`BUILD_DENSITY_COLUMN` のいずれかが無い場合。
    """
    required_columns = [BUILD_COVERAGE_COLUMN, BUILD_DENSITY_COLUMN]
    missing_columns = [column for column in required_columns if column not in dataframe.columns]
    if missing_columns:
        raise ValueError(f"次の列がデータセットに存在しません: {missing_columns}")

    coverage = dataframe[BUILD_COVERAGE_COLUMN]
    density = dataframe[BUILD_DENSITY_COLUMN]
    exists = ((coverage > 0) | (density > 0)).astype(float)
    exists = exists.mask(coverage.isna() | density.isna())
    return exists.rename(BUILD_EXISTS_COLUMN)


def validate_building_existence_matches_fill(population: pd.DataFrame) -> None:
    """有効母集団で「建物高さを補完したセル ⇔ 建物なし」が成り立つかを検査する。

    建物の有無を分けて読む構成（flag・stratify）は、「0補完した建物高さ0mのセルが
    ちょうど建物なしのセルである」ことを前提にする。建物高さは建物が1つも無い
    セルでだけ NULL になり補完されるため、非NULL要求のフィルタの後では両者が
    一致するはずである。崩れる例は、建物なしのセルに高さの値が入っているデータ
    （高さ0mで保存された等）や、判定の条件を片方だけ書き換えた場合である。

    Args:
        population: 有効母集団（`BUILDING_HEIGHT_FILLED_COLUMN`・`BUILD_EXISTS_COLUMN`
            を含む）。
    Raises:
        ValueError: 列が無い場合、`BUILD_EXISTS_COLUMN` に NaN がある場合、または
            補完の印と建物の有無が食い違うセルがある場合。
    """
    required_columns = [BUILDING_HEIGHT_FILLED_COLUMN, BUILD_EXISTS_COLUMN]
    missing_columns = [column for column in required_columns if column not in population.columns]
    if missing_columns:
        raise ValueError(f"次の列が有効母集団に存在しません: {missing_columns}")

    exists = population[BUILD_EXISTS_COLUMN]
    missing_count = int(exists.isna().sum())
    if missing_count:
        raise ValueError(
            f"有効母集団に建物の有無を決められないセルが {missing_count} 件あります"
            "（BUILD_COV・BUILD_DEN の非NULL要求がフィルタ列から外れていないか確認してください）。"
        )
    filled = population[BUILDING_HEIGHT_FILLED_COLUMN].astype(bool)
    # 補完したのに建物あり、または補完していないのに建物なしのセルが食い違い。
    mismatch = filled == (exists == 1.0)
    mismatch_count = int(mismatch.sum())
    if mismatch_count:
        filled_with_building = int((filled & (exists == 1.0)).sum())
        kept_without_building = int((~filled & (exists == 0.0)).sum())
        raise ValueError(
            "有効母集団で、建物高さの補完の印と建物の有無が食い違うセルが "
            f"{mismatch_count} 件あります（補完したのに建物あり: {filled_with_building} 件、"
            f"補完していないのに建物なし: {kept_without_building} 件）。"
            "建物なしのセルに高さの値が入っていないか、データセットを確認してください。"
        )


def select_building_existence_stratum(population: pd.DataFrame) -> pd.DataFrame:
    """有効母集団から、建物があるセル（`BUILD_EXISTS == 1`）だけを取り出す。

    stratify 構成で使う。非NULL要求のフィルタの後に絞るため、フィルタ脱落の診断
    （`summarize_filter_dropout`）は絞る前の母集団のまま集計される。

    Args:
        population: 有効母集団（`BUILD_EXISTS_COLUMN` を含む）。
    Returns:
        `BUILD_EXISTS == 1` の行（インデックスと行の並びは入力のまま）。
    Raises:
        ValueError: `BUILD_EXISTS_COLUMN` が無い場合。
    """
    if BUILD_EXISTS_COLUMN not in population.columns:
        raise ValueError(f"次の列が有効母集団に存在しません: {[BUILD_EXISTS_COLUMN]}")
    return population.loc[population[BUILD_EXISTS_COLUMN] == 1.0]


def _finite_or_none(value: float) -> float | None:
    """有限値なら float、非有限（NaN・Inf）なら None を返す（結果JSONへ書くため）。

    Args:
        value: 変換する値。
    Returns:
        有限なら `float`、非有限なら `None`。
    """
    return float(value) if math.isfinite(value) else None


def summarize_building_existence(dataframe: pd.DataFrame) -> dict[str, object]:
    """建物があるセルの数と、そのセルでの平均建物高さの要約統計を求める。

    0補完したセルを除いた `BUILD_H_MEAN` の分布を、構成間で並べて読めるようにする
    ための記録である。分位点は線形補間（pandas の既定）で求める。

    Args:
        dataframe: 集計対象（有効母集団または分析サンプル）。
            `BUILD_EXISTS_COLUMN`・`BUILDING_HEIGHT_MEAN_COLUMN` を含む。
    Returns:
        `cell_count`（全セル数）・`exists_cell_count`（`BUILD_EXISTS == 1` のセル数）・
        `height_mean_summary`（建物があるセルでの `BUILD_H_MEAN` の件数・平均・
        標準偏差（不偏）・最小・25%点・中央値・75%点・最大。値が定義できない場合は
        None）の辞書。
    Raises:
        ValueError: 必要な列が無い場合。
    """
    required_columns = [BUILD_EXISTS_COLUMN, BUILDING_HEIGHT_MEAN_COLUMN]
    missing_columns = [column for column in required_columns if column not in dataframe.columns]
    if missing_columns:
        raise ValueError(f"次の列が集計対象に存在しません: {missing_columns}")

    heights = dataframe.loc[dataframe[BUILD_EXISTS_COLUMN] == 1.0, BUILDING_HEIGHT_MEAN_COLUMN]
    heights = heights.dropna()
    quantiles = heights.quantile([0.25, 0.5, 0.75]) if len(heights) else None
    height_mean_summary = {
        "count": int(len(heights)),
        "mean": _finite_or_none(heights.mean()) if len(heights) else None,
        "std": _finite_or_none(heights.std()) if len(heights) else None,
        "min": _finite_or_none(heights.min()) if len(heights) else None,
        "q25": _finite_or_none(quantiles.loc[0.25]) if quantiles is not None else None,
        "median": _finite_or_none(quantiles.loc[0.5]) if quantiles is not None else None,
        "q75": _finite_or_none(quantiles.loc[0.75]) if quantiles is not None else None,
        "max": _finite_or_none(heights.max()) if len(heights) else None,
    }
    return {
        "cell_count": int(len(dataframe)),
        "exists_cell_count": int((dataframe[BUILD_EXISTS_COLUMN] == 1.0).sum()),
        "height_mean_summary": height_mean_summary,
    }


def load_scenario_dataset(
    dataset_path: Path,
    population_sources: Sequence[str],
    analysis_area: str = ANALYSIS_AREA_ROI,
) -> pd.DataFrame:
    """Limited の分析に使う列だけを読み込み、フィルタに必要な列の有無を検査する。

    相関行列は全候補列を対象とするため、モデルへ投入しない候補列も読み込む。
    分析対象範囲の品質列は、フィルタ条件（`resolve_required_mask_columns`）だけで
    なく読込列にも加える。読込列に無いと列が読まれず、
    `require_analysis_area_columns` が常に停止する。

    Args:
        dataset_path: 分析用データセットGeoPackageのパス。
        population_sources: `--population-source` の値。複数の人口ソースの有効
            母集団を1回の読込から求める場合は、それらをまとめて渡す。
        analysis_area: 分析対象範囲（`ANALYSIS_AREAS` のいずれか）。既定は `roi`。
    Returns:
        読み込んだデータフレーム（建物高さ補完前・フィルタ前の全行）。
    Raises:
        ValueError: `analysis_area`・`population_sources` が不正な場合、分析対象範囲の
            品質列が無い場合、またはフィルタに必要な列がデータセットに無い場合。
    """
    filter_columns = resolve_filter_columns()
    auxiliary_mask_columns = resolve_auxiliary_mask_columns(population_sources)
    analysis_area_mask_columns = resolve_analysis_area_mask_columns(analysis_area)
    # 人口・夜間光の実測値列。品質列（auxiliary_mask_columns）が「揃っているか」を
    # 判定するのに対し、モデルへの投入に使うのはこちらの実測値列である。
    # `filter_columns` から人口・夜間光を除いた分、以下の欠損列チェックだけでは
    # 実測値列自体の欠落を検出できなくなるため、個別に持つ
    # （`resolve_filter_columns` のdocstring参照）。
    auxiliary_value_columns = [
        *resolve_population_columns(population_sources),
        *NIGHTLIGHT_FEATURE_COLUMNS,
    ]

    # 実際に使う列だけを読み込み、他シナリオ用の品質列等の読込コストを避ける
    # （dict.fromkeys で順序を保ったまま重複を除く）。
    required_columns = [
        "cell_id",
        "lon",
        "lat",
        *dict.fromkeys([*filter_columns, *ALL_CANDIDATE_FEATURE_COLUMNS]),
        TARGET_COLUMN,
        IN_ANALYSIS_AREA_COLUMN,
        LST_VALID_RATIO_COLUMN,
        VALID_GIS_MASK_COLUMN,
        *auxiliary_mask_columns,
        *analysis_area_mask_columns,
    ]
    dataframe = load_analysis_dataset(dataset_path, columns=required_columns)
    # 存在しない列は読込時に黙って読み飛ばされるため、読込後に検査する。
    require_analysis_area_columns(dataframe, analysis_area, dataset_path)
    # フィルタ列・有効域品質列・人口/夜間光の実測値列はいずれも投入列の上位集合で
    # あり、変数セットに依らず全て必要になる。
    missing_columns = [
        column
        for column in (*filter_columns, *auxiliary_mask_columns, *auxiliary_value_columns)
        if column not in dataframe.columns
    ]
    if missing_columns:
        raise ValueError(
            f"フィルタに必要な列がデータセットに存在しません: {missing_columns}"
            f"（{dataset_path}）。--variable-set・--water-index の選択に関わらず、"
            "構成間で母数を揃えるため分光指数（MNDWI を含む4列）・土地被覆の両方を"
            "要求します。--population-source の指定と、データセットの生成時に結合した"
            "テーブルを確認してください（MNDWI が無い場合は、MNDWI を含む衛星指標から"
            "idx テーブルとデータセットを再生成する必要があります）。"
        )
    return dataframe


@dataclass(frozen=True)
class ValidPopulationResult:
    """build_valid_population の戻り値。

    有効母集団に加え、フィルタ脱落診断が対象とする補完後の全行（`filled`）も
    返す。補完を2回走らせずに `build_filtered_sample` が両方を使えるようにする
    ためである。

    Attributes:
        population: 有効母集団（建物高さ0補完の後に品質列フィルタを適用した行。
            行の並びは入力のまま）。補完セルの印 `BUILDING_HEIGHT_FILLED_COLUMN`
            （内部用の列）と、建物の有無 `BUILD_EXISTS_COLUMN`（導出列）を持つ。
        filled: 建物高さ0補完の後・品質列フィルタの前の全行（`BUILD_EXISTS_COLUMN`
            を持つ）。
        dataset_filled_cell_count: `filled` での建物高さ補完セル数。
    """

    population: pd.DataFrame
    filled: pd.DataFrame
    dataset_filled_cell_count: int


def build_valid_population(
    dataframe: pd.DataFrame,
    filter_columns: Sequence[str],
    lst_valid_ratio_threshold: float,
    required_mask_columns: tuple[str, ...] = DEFAULT_REQUIRED_MASK_COLUMNS,
) -> ValidPopulationResult:
    """建物高さの補完→品質列フィルタの順に適用し、サンプリング前の有効母集団を求める。

    `fill_missing_building_heights` は `filter_valid_rows` より前に適用する
    必要がある（先に非NULL要求で欠損域を除外すると、補完すべきだった行まで
    落ちてしまうため）。この順序依存を本関数に閉じ込め、`build_filtered_sample`
    と、シナリオ間で共通の評価セル集合を作る処理の両方から呼ぶ
    （有効母集団の定義を呼び出し側で書き直さないため）。

    建物の有無の列（`BUILD_EXISTS_COLUMN`）も補完後の全行へここで付け、品質列
    フィルタの後に「補完したセル ⇔ 建物なし」を検査する
    （`validate_building_existence_matches_fill`）。補完で作った写し（`filled`）へ
    列を足すため、データフレームの写しを余分に作らない。列は投入列ではないため、
    構成（none 等）に依らず有効母集団の行の集合は変わらない。

    Args:
        dataframe: `load_scenario_dataset` の戻り値（未加工。補完前でよい）。
        filter_columns: 非NULLを要求する列名（`resolve_filter_columns` の戻り値）。
        lst_valid_ratio_threshold: `LST_VALID_RATIO` の下限。
        required_mask_columns: `== 1` を要求する品質列名
            （`resolve_required_mask_columns` の戻り値）。
    Returns:
        `ValidPopulationResult`。
    Raises:
        ValueError: 有効母集団で補完の印と建物の有無が食い違う場合
            （`validate_building_existence_matches_fill` 参照）。
    """
    filled, dataset_filled_cell_count = fill_missing_building_heights(dataframe)
    # filled は fill_missing_building_heights が作った写しのため、その場で列を足してよい。
    filled[BUILD_EXISTS_COLUMN] = compute_building_existence(filled)
    population = filter_valid_rows(
        filled,
        feature_columns=list(filter_columns),
        target_column=TARGET_COLUMN,
        lst_valid_ratio_threshold=lst_valid_ratio_threshold,
        required_mask_columns=required_mask_columns,
    )
    validate_building_existence_matches_fill(population)
    return ValidPopulationResult(
        population=population,
        filled=filled,
        dataset_filled_cell_count=dataset_filled_cell_count,
    )


def _sanitize_finite_value(value: float, non_finite_keys: list[str], key: str) -> float | None:
    """非有限値（Inf・NaN）を `None` へ置き換え、該当したキーを記録する。

    `src.common.summary.save_summary` は `allow_nan=False` でありInf・NaNを例外に
    するため、そのまま渡すとフル実行の**最終保存時**に落ちる（モデル学習・SHAPを
    すべて終えた後であり、どの値が原因かも分からない）。`sanitize_vif_for_json` と
    同じ方針で、値は `None` に落としつつ「非有限だった項目名」を別に残す。

    Args:
        value: 検査する値。
        non_finite_keys: 非有限だった場合にキー名を追記するリスト（副作用あり）。
        key: 記録するキー名。**診断辞書の中でのパス**（例: `standardization.means.BUILD_H_MEAN`）
            を渡す。値だけを見て該当箇所を辿れるようにするため、辞書の入れ子構造を
            省略しない。
    Returns:
        有限なら `float`、非有限なら `None`。
    """
    if math.isfinite(value):
        return float(value)
    non_finite_keys.append(key)
    return None


def add_standardized_pc1(
    dataframe: pd.DataFrame,
    source_columns: Sequence[str],
    output_column: str,
    sign_reference_column: str,
    label: str,
    note_subject: str,
) -> tuple[pd.DataFrame, dict[str, object]]:
    """強く相関する2列を標準化し、第1主成分に合成した列を追加する。

    標準化した2変数の相関行列は `[[1, r], [r, 1]]` であり、第1主成分の固有ベクトルは
    `r > 0` のとき `(1/√2, 1/√2)`、`r < 0` のとき `(1/√2, -1/√2)`、寄与率は
    `(1 + |r|) / 2` になる。つまり主成分化は、2列が共有する変動を1本に束ねる操作で
    あり、2列の共線性を残さずに情報を保持する構成になる。

    **fitは分析サンプル全体で1回だけ行い、Spatial CVのfold内では行わない。**
    平均・尺度に由来するリークは既存パイプラインが既に除いており
    （`src.common.regression_models.fit_linear_regression` は学習側だけで
    `StandardScaler` をfitする）、全体fitのPC1が持ち込むfold依存は「2列の
    標準偏差の比」だけに限られる。この差による決定係数の変化は実測でモデル自身の
    数値的なばらつきより小さく、共通モジュールへfold内変換の仕組みを持ち込む
    コストに見合わないと判断した（判断の根拠は
    `docs/03_results/limited_analysis/limited_analysis_multicollinearity.md` 6.4.4節を正本とする）。

    **主成分の符号は実装依存で不定なため、`sign_reference_column` に対する寄与が
    正になる向きへ揃える。** 揃えないと合成列の向きが偶発的に反転し、標準化係数・
    SHAP値の符号解釈が反転する。単一主成分では `cov(PC1, z_j) = λ * loadings[j]`
    （`λ > 0`）であり、相関の符号と loadings の符号は一致するため、loadings の
    符号で判定する。

    Args:
        dataframe: `source_columns` を非NULLで含むデータフレーム
            （`build_filtered_sample` の戻り値 `sampled` を想定）。
        source_columns: 合成する2列の列名。
        output_column: 追加する合成列の列名。
        sign_reference_column: 符号の基準列（`source_columns` のいずれか）。
        label: 例外メッセージに使う、2列を指す名称（例: 「建物高さ」）。
        note_subject: 診断情報の note で縮退を説明する際の主語
            （例: 「高さ2列」）。
    Returns:
        `output_column` を追加したデータフレーム（入力は変更しない）と、
        主成分の診断情報（loadings・寄与率・標準化統計・元2列の相関・符号反転の
        有無）の辞書のタプル。**診断情報の数値が非有限（2列が定数に近く主成分が
        縮退した場合）なら `None` へ置き換え、該当項目名を `non_finite_items` に
        残す**（`_sanitize_finite_value` 参照）。
    Raises:
        ValueError: `source_columns` が2列でない場合、`sign_reference_column` が
            `source_columns` に含まれない場合、列が存在しない場合、または
            欠測が残っている場合。
    """
    source_columns = list(source_columns)
    if len(source_columns) != 2:
        raise ValueError(f"{label}の主成分化は2列を対象とします: {source_columns}")
    if sign_reference_column not in source_columns:
        raise ValueError(
            f"符号の基準列 {sign_reference_column} が合成対象の列に含まれていません: "
            f"{source_columns}"
        )

    missing_columns = [column for column in source_columns if column not in dataframe.columns]
    if missing_columns:
        raise ValueError(
            f"{label}の主成分化に必要な列がありません: {missing_columns}"
            f"（必要: {source_columns}）。"
        )

    values = dataframe[source_columns]
    if bool(values.isna().to_numpy().any()):
        raise ValueError(
            f"{label}列に欠測が残っているため主成分化できません。"
            "補完（建物高さは fill_missing_building_heights）とフィルタ（filter_valid_rows）を"
            "通した後のデータフレームを渡してください。"
        )

    scaler = StandardScaler()
    standardized = scaler.fit_transform(values.to_numpy(dtype=float))
    pca = PCA(n_components=1)
    scores = pca.fit_transform(standardized)[:, 0]
    loadings = pca.components_[0]

    reference_index = source_columns.index(sign_reference_column)
    sign_flipped = bool(loadings[reference_index] < 0)
    if sign_flipped:
        loadings = -loadings
        scores = -scores

    with_pc1 = dataframe.copy()
    with_pc1[output_column] = scores

    # 2列がともに定数の場合、標準化後が全て0になりPCAの寄与率・元2列の相関が
    # NaNになる。そのまま残すと save_summary（allow_nan=False）がフル実行の最終保存
    # 時に落ちるため、VIFと同じ方針で None へ落として項目名を別に残す。
    non_finite_keys: list[str] = []
    diagnostics: dict[str, object] = {
        "column": output_column,
        "source_columns": source_columns,
        # fit対象は分析サンプル（既定10万件）であり、フィルタ前の母集団ではない。
        # 記録する寄与率・loadingsもこのサンプル上の値である。
        "fit_row_count": int(len(dataframe)),
        "loadings": {
            column: _sanitize_finite_value(value, non_finite_keys, f"loadings.{column}")
            for column, value in zip(source_columns, loadings, strict=True)
        },
        "explained_variance_ratio": _sanitize_finite_value(
            pca.explained_variance_ratio_[0], non_finite_keys, "explained_variance_ratio"
        ),
        "source_correlation_pearson": _sanitize_finite_value(
            values[source_columns[0]].corr(values[source_columns[1]]),
            non_finite_keys,
            "source_correlation_pearson",
        ),
        "standardization": {
            "means": {
                column: _sanitize_finite_value(
                    value, non_finite_keys, f"standardization.means.{column}"
                )
                for column, value in zip(source_columns, scaler.mean_, strict=True)
            },
            "scales": {
                column: _sanitize_finite_value(
                    value, non_finite_keys, f"standardization.scales.{column}"
                )
                for column, value in zip(source_columns, scaler.scale_, strict=True)
            },
        },
        "sign_flipped": sign_flipped,
        "non_finite_items": non_finite_keys,
        "note": (
            "主成分は分析サンプル全体で1回fitしており、Spatial CVのfold内では"
            "fitし直していない。標準化はfitと同じサンプル上の平均・標準偏差による。"
            f"符号は{sign_reference_column}への寄与が正になる向きへ揃えてある。"
            f"non_finite_items が空でない場合、{note_subject}が定数に近く主成分が縮退している"
            "（該当項目の値は null に置き換えてある）。"
        ),
    }
    return with_pc1, diagnostics


def add_building_height_pc1(dataframe: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, object]]:
    """建物高さ2列を標準化し、第1主成分に合成した列を追加する。

    `BUILD_H_MEAN` と `BUILD_H_MAX` は正に相関する（r > 0）ため、第1主成分の
    固有ベクトルは `(1/√2, 1/√2)`・寄与率は `(1 + r) / 2` になり、「2列の平均的な
    高さ水準」を1本に束ねる操作になる。**`r < 0` では第1主成分が
    `(1/√2, -1/√2)` へ入れ替わるため、この形は無条件の恒等式ではない。**
    符号は `BUILD_H_MEAN` への寄与が正になる向きへ揃える（「PC1が大きいほど建物が
    高い」）。計算・fitの方針・診断情報の内容は `add_standardized_pc1` を参照する。

    Args:
        dataframe: 建物高さ2列を非NULLで含むデータフレーム
            （`build_filtered_sample` の戻り値 `sampled` を想定）。
    Returns:
        `BUILDING_HEIGHT_PC1_COLUMN` を追加したデータフレームと、主成分の診断情報の
        辞書のタプル（`add_standardized_pc1` の戻り値）。
    Raises:
        ValueError: 建物高さ列が存在しない場合、または欠測が残っている場合。
    """
    return add_standardized_pc1(
        dataframe,
        source_columns=BUILDING_HEIGHT_COLUMNS,
        output_column=BUILDING_HEIGHT_PC1_COLUMN,
        sign_reference_column=BUILDING_HEIGHT_MEAN_COLUMN,
        label="建物高さ",
        note_subject="高さ2列",
    )


def add_vegetation_water_pc1(dataframe: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, object]]:
    """NDVI と NDWI を標準化し、第1主成分に合成した列を追加する。

    NDVI と NDWI はどちらも NIR を含み符号が逆であるため、**負に相関する**
    （r < 0）。このため第1主成分の固有ベクトルは `(1/√2, -1/√2)` 側になり、
    合成列は「植生が多く、水・湿潤の信号が弱い」向きの1軸になる。符号は NDVI への
    寄与が正になる向きへ揃える（「PC1が大きいほど植生が多い」）。計算・fitの方針
    （fold内でfitし直さない判断を含む）・診断情報の内容は `add_standardized_pc1` を
    参照する。

    Args:
        dataframe: NDVI・NDWI を非NULLで含むデータフレーム
            （`build_filtered_sample` の戻り値 `sampled` を想定）。
    Returns:
        `VEGETATION_WATER_PC1_COLUMN` を追加したデータフレームと、主成分の診断情報の
        辞書のタプル（`add_standardized_pc1` の戻り値）。
    Raises:
        ValueError: NDVI・NDWI 列が存在しない場合、または欠測が残っている場合。
    """
    return add_standardized_pc1(
        dataframe,
        source_columns=[VEGETATION_INDEX_COLUMN, NDWI_COLUMN],
        output_column=VEGETATION_WATER_PC1_COLUMN,
        sign_reference_column=VEGETATION_INDEX_COLUMN,
        label="NDVI・NDWI",
        note_subject="NDVI・NDWI の2列",
    )
