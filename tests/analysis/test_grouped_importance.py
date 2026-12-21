"""src/analysis/grouped_importance.py のテスト。

グループの Permutation 重要度は scikit-learn の通常の重要度と手計算、グループの SHAP は
手計算と主結果の SHAP の処理（`compute_shap_outputs`）を参照値にして確かめる。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from sklearn.ensemble import RandomForestRegressor
from sklearn.inspection import permutation_importance
from sklearn.metrics import r2_score

from src.analysis import grouped_importance as target
from src.common.shap_report import compute_shap_outputs

SEED = 42
N_REPEATS = 3


@pytest.fixture(scope="module")
def correlated_case():
    """ほぼ同じ値の 2 変数（A・B）と独立な 1 変数（C）で学習した RF と評価データを返す。"""
    rng = np.random.default_rng(SEED)
    base = rng.normal(size=600)
    x = pd.DataFrame(
        {
            "A": base + rng.normal(scale=0.05, size=600),
            "B": base + rng.normal(scale=0.05, size=600),
            "C": rng.normal(size=600),
        }
    )
    y = pd.Series(3.0 * base + 0.5 * x["C"])
    # A・B の両方が分割に使われるよう、分割ごとの候補を 1 変数に絞る
    model = RandomForestRegressor(
        n_estimators=30, min_samples_leaf=5, max_features=1, random_state=SEED
    )
    model.fit(x.iloc[:400], y.iloc[:400])
    return model, x.iloc[400:], y.iloc[400:]


def test_single_feature_groups_match_sklearn(correlated_case):
    """1 変数ずつのグループなら、scikit-learn の通常の Permutation 重要度と一致する。"""
    model, x_test, y_test = correlated_case
    expected = permutation_importance(
        model, x_test, y_test, n_repeats=N_REPEATS, random_state=SEED, n_jobs=1
    )
    actual = target.compute_grouped_permutation_importance(
        model, x_test, y_test, {name: (name,) for name in x_test.columns}, N_REPEATS, SEED
    )
    assert [item["mean"] for item in actual.values()] == pytest.approx(
        expected.importances_mean, abs=1e-12
    )
    assert [item["std"] for item in actual.values()] == pytest.approx(
        expected.importances_std, abs=1e-12
    )


def test_group_is_permuted_with_the_same_rows(correlated_case):
    """グループ内の変数は同じ行の並べ替えで入れ替わる（手で並べ替えた値と一致する）。"""
    model, x_test, y_test = correlated_case
    # scikit-learn と同じ手順（同じ乱数で、前の回の並びをさらに並べ替える）で行をまとめて
    # 入れ替える
    seed = np.random.RandomState(SEED).randint(np.iinfo(np.int32).max + 1)
    shuffler = np.random.RandomState(seed)
    shuffled_positions = np.arange(len(x_test))
    rows = np.arange(len(x_test))
    baseline = r2_score(y_test, model.predict(x_test))
    drops = []
    for _ in range(N_REPEATS):
        shuffler.shuffle(shuffled_positions)
        rows = rows[shuffled_positions]
        permuted = x_test.copy()
        permuted[["A", "B"]] = x_test[["A", "B"]].to_numpy()[rows]
        drops.append(baseline - r2_score(y_test, model.predict(permuted)))

    actual = target.compute_grouped_permutation_importance(
        model, x_test, y_test, {"pair": ("A", "B")}, N_REPEATS, SEED
    )
    assert actual["pair"]["mean"] == pytest.approx(np.mean(drops), abs=1e-12)


def test_correlated_pair_is_large_only_as_a_group(correlated_case):
    """相関した 2 変数は、個々の重要度の合計よりグループの重要度が大きくなる。"""
    model, x_test, y_test = correlated_case
    single = target.compute_grouped_permutation_importance(
        model, x_test, y_test, {name: (name,) for name in x_test.columns}, N_REPEATS, SEED
    )
    grouped = target.compute_grouped_permutation_importance(
        model, x_test, y_test, {"pair": ("A", "B"), "other": ("C",)}, N_REPEATS, SEED
    )
    assert grouped["pair"]["mean"] > 1.5 * (single["A"]["mean"] + single["B"]["mean"])
    assert grouped["other"]["mean"] == pytest.approx(single["C"]["mean"], abs=1e-12)


def test_permutation_does_not_modify_inputs(correlated_case):
    """並べ替えで評価データの値が書き換わらない。"""
    model, x_test, y_test = correlated_case
    before = x_test.copy()
    target.compute_grouped_permutation_importance(
        model, x_test, y_test, {"pair": ("A", "B")}, N_REPEATS, SEED
    )
    pd.testing.assert_frame_equal(x_test, before)


def test_grouped_shap_adds_signed_values_before_abs():
    """符号つきで足してから絶対値を取る（手計算の値と一致する）。"""
    values = pd.DataFrame({"A": [1.0, 2.0], "B": [-1.0, 1.0], "C": [0.5, -0.5]})
    actual = target.summarize_grouped_shap(values, {"pair": ("A", "B"), "other": ("C",)})
    # pair: |1-1|=0・|2+1|=3 の平均 1.5。単純合計は 1.5+1.0=2.5
    assert actual["pair"] == {"mean_abs_of_sum": 1.5, "sum_of_mean_abs": 2.5}
    assert actual["other"] == {"mean_abs_of_sum": 0.5, "sum_of_mean_abs": 0.5}


def test_signed_shap_matches_main_result_and_prediction(correlated_case, tmp_path):
    """平均絶対 SHAP が主結果の処理と一致し、行の合計が予測の背景平均からの差になる。"""
    model, x_test, _ = correlated_case
    shap_features, background = x_test.iloc[:20], x_test.iloc[20:60]
    actual = target.compute_signed_shap(model, shap_features, background)
    main_result, _ = compute_shap_outputs(
        model, shap_features, background, tmp_path, "sample", "label", SEED
    )
    assert actual.abs().mean().to_dict() == pytest.approx(main_result["mean_abs_shap"], abs=1e-12)
    expected_sum = model.predict(shap_features) - model.predict(background).mean()
    assert actual.sum(axis=1).to_numpy() == pytest.approx(expected_sum, abs=1e-6)


def test_signed_shap_rejects_reordered_columns(correlated_case):
    """列の順序がモデルの学習時と違えばエラーにする。"""
    model, x_test, _ = correlated_case
    with pytest.raises(ValueError, match="学習時と一致しません"):
        target.compute_signed_shap(model, x_test[["B", "A", "C"]].iloc[:5], x_test.iloc[:5])


@pytest.mark.parametrize(
    ("groups", "message"),
    [
        ({"g1": ("A", "B"), "g2": ("B", "C")}, "複数回使われている"),
        ({"g1": ("A", "B")}, "どのグループにも入っていない"),
        ({"g1": ("A", "B"), "g2": ("C", "D")}, "対象の説明変数に無い"),
        ({"g1": ("A", "B", "C"), "g2": ()}, "変数の無いグループ"),
    ],
)
def test_validate_feature_groups_rejects_invalid(groups, message):
    """漏れ・重複・未知の変数・空のグループをエラーにする。"""
    with pytest.raises(ValueError, match=message):
        target.validate_feature_groups(groups, ["A", "B", "C"])


def test_importance_functions_reject_unknown_feature(correlated_case):
    """データに無い変数を含むグループは、どちらの重要度でもエラーにする。"""
    model, x_test, y_test = correlated_case
    groups = {"pair": ("A", "UNKNOWN")}
    with pytest.raises(ValueError, match="対象の説明変数に無い"):
        target.compute_grouped_permutation_importance(
            model, x_test, y_test, groups, N_REPEATS, SEED
        )
    with pytest.raises(ValueError, match="対象の説明変数に無い"):
        target.summarize_grouped_shap(x_test, groups)


def test_fixed_groups_cover_main_result_features():
    """固定したグループが主結果の 14 変数を、内訳が市街地系の 6 変数を漏れなく分ける。"""
    main_features = [
        "BUILD_COV",
        "BUILD_DEN",
        "BUILD_H_MEAN",
        "ROAD_DEN",
        "ELEV_MEAN",
        "POP_DEN_WORLDPOP2020",
        "NTL_MEAN",
        "NDVI",
        "NDBI",
        "LULC_WATER_COV",
        "LULC_TREE_COV",
        "LULC_BUILT_COV",
        "LULC_RANGE_COV",
        "LULC_WETLAND_COV",
    ]
    target.validate_feature_groups(target.FEATURE_GROUPS, main_features)
    target.validate_feature_groups(target.URBAN_BREAKDOWN, target.FEATURE_GROUPS["urban"])
