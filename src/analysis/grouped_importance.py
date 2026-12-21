"""相関の強い説明変数をまとめたグループ単位の重要度を求める関数。

相関の強い変数（`NDBI` と市街地の面積率など）は、SHAP の寄与を分け合い、1 変数ずつ
並べ替える Permutation 重要度では互いに代わりを務めるため、個々の値と順位が
ぶれやすい。変数をグループにまとめ、次の 2 種類の重要度を求める。

- グループの Permutation 重要度: グループ内の変数を同じ並べ替えで一緒に入れ替えたときの
  R² の低下。グループ内の値の組み合わせは実際のセルのまま保たれる
- グループの SHAP: セルごとに符号つきの SHAP をグループ内で足してから、絶対値を平均した値

グループ分け（`FEATURE_GROUPS`・`URBAN_BREAKDOWN`）は、グループ単位の重要度を計算する前に
固定した。並べ替えで実際には現れない値の組み合わせができる問題は、グループの Permutation
重要度ではグループ内で避けられるが、グループをまたぐ相関があるため、グループの間では残る。
SHAP は変数ごとに計算してから足すため、この問題はグループ内でも残る。

`src/common/` に置かないのは、`src/common/` への追加・変更が全分析結果の陳腐化チェックで
「コード変更」として扱われるためである（使うスクリプトは来歴の監視パスに本モジュールを加える）。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence

import numpy as np
import pandas as pd
import shap
from sklearn.ensemble import RandomForestRegressor
from sklearn.inspection import permutation_importance
from sklearn.metrics import r2_score

# グループ -> 説明変数。衛星＋オープンGISデータの主結果の 14 変数を重複なく分ける
FEATURE_GROUPS: dict[str, tuple[str, ...]] = {
    # 人工被覆を表す変数（建物・道路・市街地の面積率と、それらと相関の強い NDBI）
    "urban": (
        "NDBI",
        "LULC_BUILT_COV",
        "BUILD_COV",
        "BUILD_DEN",
        "BUILD_H_MEAN",
        "ROAD_DEN",
    ),
    # 植生と水面を表す変数
    "vegetation_water": (
        "NDVI",
        "LULC_TREE_COV",
        "LULC_RANGE_COV",
        "LULC_WATER_COV",
        "LULC_WETLAND_COV",
    ),
    "terrain": ("ELEV_MEAN",),
    # 人の分布と活動を表す変数
    "population_activity": ("POP_DEN_WORLDPOP2020", "NTL_MEAN"),
}

# 市街地系は変数が 6 個と多いため、内訳でも重要度を求める
URBAN_BREAKDOWN: dict[str, tuple[str, ...]] = {
    "urban_ndbi_built": ("NDBI", "LULC_BUILT_COV"),
    "urban_buildings": ("BUILD_COV", "BUILD_DEN", "BUILD_H_MEAN"),
    "urban_roads": ("ROAD_DEN",),
}


def validate_feature_groups(
    groups: Mapping[str, Sequence[str]], expected_features: Sequence[str]
) -> None:
    """グループが、対象の変数を漏れ・重複なく分けていることを確かめる。

    Args:
        groups: グループ名 -> 変数名。
        expected_features: 分ける対象の変数名（モデルの説明変数など）。

    Raises:
        ValueError: 空のグループがある、変数が重複している、対象に無い変数を含む、
            またはどのグループにも入っていない変数がある場合。
    """
    empty = [name for name, columns in groups.items() if not columns]
    if empty:
        raise ValueError(f"変数の無いグループがあります: {empty}")
    counts = Counter(column for columns in groups.values() for column in columns)
    duplicated = sorted(column for column, count in counts.items() if count > 1)
    if duplicated:
        raise ValueError(f"複数回使われている変数があります: {duplicated}")
    unknown = sorted(set(counts) - set(expected_features))
    if unknown:
        raise ValueError(f"対象の説明変数に無い変数がグループに含まれています: {unknown}")
    missing = sorted(set(expected_features) - set(counts))
    if missing:
        raise ValueError(f"どのグループにも入っていない説明変数があります: {missing}")


def _restore_features(
    features: pd.DataFrame, groups: Mapping[str, Sequence[str]], row_table: np.ndarray
) -> pd.DataFrame:
    """グループごとの行番号の表から、並べ替えた説明変数の表を作る。

    Args:
        features: 元の説明変数。
        groups: グループ名 -> 変数名。含まれない変数は元の値のまま残す。
        row_table: 行番号の表（行はセル、列は `groups` の並び順のグループ）。

    Returns:
        pd.DataFrame: 各グループの変数を、行番号の指す行の値に入れ替えた表。
    """
    restored = features.copy()
    for position, columns in enumerate(groups.values()):
        rows = row_table[:, position]
        for column in columns:
            restored[column] = features[column].to_numpy()[rows]
    return restored


def compute_grouped_permutation_importance(
    model: RandomForestRegressor,
    x_test: pd.DataFrame,
    y_test: pd.Series,
    groups: Mapping[str, Sequence[str]],
    n_repeats: int,
    random_state: int,
) -> dict[str, dict[str, float]]:
    """グループ内の変数を一緒に並べ替えたときの R² の低下を求める。

    scikit-learn の `permutation_importance` に、説明変数の代わりに「グループごとの
    行番号の表」を渡す。1 列を並べ替えることが 1 グループの行を入れ替えることに当たり、
    採点の直前に元の変数へ戻す。1 変数ずつのグループなら、通常の Permutation 重要度と
    同じ値になる（並べ替えの乱数は scikit-learn のものをそのまま使う）。

    Args:
        model: 学習済みモデル。
        x_test: 評価用の説明変数。
        y_test: 評価用の目的変数。
        groups: グループ名 -> 変数名。含まれない変数は並べ替えない。
        n_repeats: 並べ替えの反復回数。
        random_state: 乱数シード。

    Returns:
        dict[str, dict[str, float]]: グループ名 -> R² の低下の平均（`mean`）と
            反復の間の標準偏差（`std`）。

    Raises:
        ValueError: グループの変数が重複しているか、`x_test` に無い場合。
    """
    grouped_columns = {column for columns in groups.values() for column in columns}
    # 一部の変数だけのグループ（内訳）も受け付けるため、漏れは検査の対象から外す
    validate_feature_groups(groups, [name for name in x_test.columns if name in grouped_columns])

    def score_rows(
        estimator: RandomForestRegressor, row_table: np.ndarray, y_true: pd.Series
    ) -> float:
        """行番号の表を説明変数へ戻して予測し、R² を返す。"""
        return r2_score(y_true, estimator.predict(_restore_features(x_test, groups, row_table)))

    row_table = np.tile(np.arange(len(x_test))[:, np.newaxis], (1, len(groups)))
    result = permutation_importance(
        model,
        row_table,
        y_test,
        scoring=score_rows,
        n_repeats=n_repeats,
        random_state=random_state,
        n_jobs=1,
    )
    return {
        name: {"mean": float(mean), "std": float(std)}
        for name, mean, std in zip(
            groups, result.importances_mean, result.importances_std, strict=True
        )
    }


def compute_signed_shap(
    model: RandomForestRegressor, shap_features: pd.DataFrame, background_features: pd.DataFrame
) -> pd.DataFrame:
    """主結果と同じ TreeExplainer で、セル・変数ごとの符号つきの SHAP を求める。

    主結果の `src.common.shap_report.compute_shap_outputs` は平均絶対 SHAP だけを残す。
    グループ内で足すには符号つきの値が要るため、同じ設定で計算し直す。

    Args:
        model: DataFrame で学習したモデル。
        shap_features: SHAP を計算するセルの説明変数。
        background_features: 背景データの説明変数。

    Returns:
        pd.DataFrame: 符号つきの SHAP（目的変数の単位。行と列は `shap_features` と同じ）。

    Raises:
        ValueError: 列の名前・順序がモデルの学習時と違う場合（値と変数名の対応がずれるため）。
    """
    expected = list(model.feature_names_in_)
    for label, table in (
        ("shap_features", shap_features),
        ("background_features", background_features),
    ):
        if list(table.columns) != expected:
            raise ValueError(
                f"{label} の列がモデルの学習時と一致しません: {list(table.columns)} / {expected}"
            )
    explainer = shap.TreeExplainer(model, data=background_features, feature_names=expected)
    return pd.DataFrame(
        explainer(shap_features).values, index=shap_features.index, columns=expected
    )


def summarize_grouped_shap(
    shap_values: pd.DataFrame, groups: Mapping[str, Sequence[str]]
) -> dict[str, dict[str, float]]:
    """符号つきの SHAP をグループ内で足し、絶対値の平均を求める。

    変数ごとの平均絶対 SHAP の単純合計も並べる。単純合計は、グループ内で符号の違う寄与が
    打ち消し合わない場合の値で、グループの SHAP の上限に当たる。

    Args:
        shap_values: 符号つきの SHAP（行はセル、列は変数）。
        groups: グループ名 -> 変数名。

    Returns:
        dict[str, dict[str, float]]: グループ名 -> グループの SHAP（`mean_abs_of_sum`）と
            単純合計（`sum_of_mean_abs`）。

    Raises:
        ValueError: グループの変数が重複しているか、`shap_values` に無い場合。
    """
    grouped_columns = {column for columns in groups.values() for column in columns}
    # 一部の変数だけのグループ（内訳）も受け付けるため、漏れは検査の対象から外す
    validate_feature_groups(
        groups, [name for name in shap_values.columns if name in grouped_columns]
    )
    return {
        name: {
            "mean_abs_of_sum": float(shap_values[list(columns)].sum(axis=1).abs().mean()),
            "sum_of_mean_abs": float(shap_values[list(columns)].abs().mean().sum()),
        }
        for name, columns in groups.items()
    }
