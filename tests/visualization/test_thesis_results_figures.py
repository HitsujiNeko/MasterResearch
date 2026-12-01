"""src/visualization/thesis_results_figures.py のテスト。"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
import pytest
from matplotlib.figure import Figure
from matplotlib.text import Text

from src.common.config import PROJECT_ROOT
from src.visualization.thesis_results_figures import (
    AREAS,
    FEATURE_LABELS,
    LIMITED,
    RQ1_SHAP_NAME,
    RQ2_RELATIVE_RMSE_NAME,
    RQ2_SHAP_SHARE_NAME,
    RQ3_DIFFERENCE_NAME,
    RQ3_PANELS,
    SATELLITE_ONLY,
    SCALES_M,
    SCENARIOS,
    SURVEY,
    build_relative_rmse_figure,
    build_scenario_difference_figure,
    build_shap_importance_figure,
    build_shap_share_figure,
    feature_label,
    highlighted_features,
    load_rq2_relative_rmse,
    load_rq2_shap_shares,
    load_rq3_intervals,
    load_shap_importance,
    main,
    require_feature_labels,
    save_figure,
)

SCENARIO_FEATURES = {
    SATELLITE_ONLY: ["NDBI", "NDWI", "NDVI"],
    LIMITED: ["NDBI", "LULC_BUILT_COV", "POP_DEN_WORLDPOP2020", "BUILD_COV"],
}
# 図に残ってはならない識別子（列名・シナリオ・範囲）。NDVI 等は論文でもそのまま使うため除く
IDENTIFIERS = [column for column, label in FEATURE_LABELS.items() if column != label] + [
    *SCENARIOS,
    *AREAS,
]
REPRODUCIBILITY_TARGETS = PROJECT_ROOT / "scripts" / "reproducibility_targets.json"
# テストでは和文フォントを設定しない（rcParams を他のテストに持ち越さないため）。
# 日本語の字形が無い旨の警告は図の検証に関係しないため抑える
pytestmark = pytest.mark.filterwarnings("ignore:Glyph .* missing from font")


def _write_shap_csv(path: Path, values: dict[str, float]) -> Path:
    """SHAP 重要度の CSV を書く。"""
    pd.DataFrame({"feature": list(values), "mean_abs_shap": list(values.values())}).to_csv(
        path, index=False
    )
    return path


def _runs() -> pd.DataFrame:
    """RQ2 のラン一覧を模した表（本体のランと、除外されるべき別の群）を作る。"""
    rows = []
    for scenario in SCENARIOS:
        for area in AREAS:
            for scale in SCALES_M:
                base = {
                    "scenario": scenario,
                    "analysis_area": area,
                    "scale_m": scale,
                    "reference_only": area == SURVEY and scale == 300,
                }
                rows.append(
                    {
                        **base,
                        "group": "main",
                        "block_size_m": 2700,
                        "random_state": 42,
                        "cv_rf_rmse_over_lst_std": 0.5 - scale / 1000,
                    }
                )
                rows.append(
                    {
                        **base,
                        "group": "seeds",
                        "block_size_m": 2700,
                        "random_state": 43,
                        "cv_rf_rmse_over_lst_std": 9.9,
                    }
                )
    return pd.DataFrame(rows)


def _shap_ranks() -> pd.DataFrame:
    """RQ2 の SHAP の順位の表を模した表を作る。"""
    rows = []
    for group, seed in (("main", 42), ("seeds", 43)):
        for scenario in SCENARIOS:
            features = SCENARIO_FEATURES[scenario]
            shares = [0.6, 0.25, 0.1, 0.05][: len(features)]
            total = sum(shares)
            for area in AREAS:
                for scale in SCALES_M:
                    for rank, (feature, share) in enumerate(
                        zip(features, shares, strict=True), start=1
                    ):
                        rows.append(
                            {
                                "scenario": scenario,
                                "group": group,
                                "scale_m": scale,
                                "analysis_area": area,
                                "block_size_m": 2700,
                                "random_state": seed,
                                "feature": feature,
                                "shap_share": share / total,
                                "shap_rank": rank,
                            }
                        )
    return pd.DataFrame(rows)


def _stability() -> pd.DataFrame:
    """都心部の順位の安定性の表を模した表を作る。"""
    rows = []
    for scenario in SCENARIOS:
        for scale in SCALES_M:
            for feature in SCENARIO_FEATURES[scenario]:
                rows.append(
                    {
                        "scenario": scenario,
                        "scale_m": scale,
                        "analysis_area": SURVEY,
                        "block_size_m": 2700,
                        "feature": feature,
                        "share_min": 0.01,
                        "share_max": 0.7,
                    }
                )
    return pd.DataFrame(rows)


def _repeated_json(path: Path, area: str, shift: float = 0.0) -> Path:
    """20 シードの反復比較の結果 JSON を模したファイルを書く。"""
    metrics = {}
    for _, _, panel_metrics in RQ3_PANELS:
        for metric in panel_metrics:
            mean = (0.08 if metric.endswith("r2") else -0.25) + shift
            metrics[metric] = {
                "mean_difference": mean,
                "corrected": {"lower": mean - 0.01, "upper": mean + 0.01},
            }
    payload = {"analysis_area": area, "repeated_kfold": {"metrics": metrics}}
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _figure_texts(fig: Figure) -> list[str]:
    """図に含まれる文字列（目盛り・軸ラベル・題目・凡例・注記）をすべて集める。"""
    return [text.get_text() for text in fig.findobj(Text) if text.get_text()]


def _assert_no_identifiers(fig: Figure) -> None:
    """図の文字列にコード上の識別子が残っていないことを確かめる。"""
    texts = _figure_texts(fig)
    leaked = [(text, ident) for text in texts for ident in IDENTIFIERS if ident in text]
    plt.close(fig)
    assert not leaked


class TestFeatureLabel:
    """変数名の対応表を検証する。"""

    def test_returns_japanese_label(self) -> None:
        """列名を論文での呼び方に変える。"""
        assert feature_label("LULC_BUILT_COV") == "市街地の面積率"

    def test_rejects_unknown_column(self) -> None:
        """対応表に無い列名は例外にする（列名のまま図に残さないため）。"""
        with pytest.raises(KeyError, match="対応表に無い"):
            feature_label("UNKNOWN_COLUMN")

    def test_covers_all_adopted_features(self) -> None:
        """採用構成の保存済み結果に投入した全変数が対応表にある。"""
        targets = json.loads(REPRODUCIBILITY_TARGETS.read_text(encoding="utf-8"))["targets"]
        paths = [PROJECT_ROOT / target["reference_results"] for target in targets]
        existing = [path for path in paths if path.is_file()]
        if not existing:
            pytest.skip("採用構成の保存済み結果が無い環境のため確かめられない")
        features = {
            feature
            for path in existing
            for feature in json.loads(path.read_text(encoding="utf-8"))["features"]
        }
        assert features <= set(FEATURE_LABELS)


class TestLoadShapImportance:
    """SHAP 重要度の読み込みを検証する。"""

    def test_sorts_descending_with_labels(self, tmp_path: Path) -> None:
        """平均絶対 SHAP の大きい順に並べ、日本語名を付ける。"""
        path = _write_shap_csv(tmp_path / "shap.csv", {"NDVI": 0.2, "NDBI": 1.0, "ROAD_DEN": 0.5})
        table = load_shap_importance(path)
        assert table["feature"].tolist() == ["NDBI", "ROAD_DEN", "NDVI"]
        assert table["label"].tolist() == ["NDBI", "道路密度", "NDVI"]

    def test_rejects_missing_column(self, tmp_path: Path) -> None:
        """必要な列が無い CSV は例外にする。"""
        path = tmp_path / "shap.csv"
        pd.DataFrame({"feature": ["NDBI"]}).to_csv(path, index=False)
        with pytest.raises(ValueError, match="必要な列"):
            load_shap_importance(path)

    def test_rejects_empty(self, tmp_path: Path) -> None:
        """変数の行が無い CSV は例外にする。"""
        path = _write_shap_csv(tmp_path / "shap.csv", {})
        with pytest.raises(ValueError, match="行がありません"):
            load_shap_importance(path)

    def test_rejects_duplicated_feature(self, tmp_path: Path) -> None:
        """同じ変数が複数ある CSV は例外にする。"""
        path = tmp_path / "shap.csv"
        pd.DataFrame({"feature": ["NDBI", "NDBI"], "mean_abs_shap": [1.0, 0.5]}).to_csv(
            path, index=False
        )
        with pytest.raises(ValueError, match="複数"):
            load_shap_importance(path)

    def test_rejects_unknown_feature(self, tmp_path: Path) -> None:
        """対応表に無い変数がある CSV は例外にする。"""
        path = _write_shap_csv(tmp_path / "shap.csv", {"NEW_VAR": 1.0})
        with pytest.raises(KeyError):
            load_shap_importance(path)


class TestLoadRq2RelativeRmse:
    """RQ2 の主指標の読み込みを検証する。"""

    def test_keeps_only_main_runs(self, tmp_path: Path) -> None:
        """本体・区画長 2,700 m・シード 42 のランだけを残す。"""
        path = tmp_path / "runs.csv"
        _runs().to_csv(path, index=False)
        table = load_rq2_relative_rmse(path)
        assert len(table) == len(SCENARIOS) * len(AREAS) * len(SCALES_M)
        assert (table["relative_rmse"] < 1).all()
        assert table.loc[table["reference_only"], ["analysis_area", "scale_m"]].values.tolist() == [
            [SURVEY, 300],
            [SURVEY, 300],
        ]

    def test_rejects_non_boolean_reference_flag(self, tmp_path: Path) -> None:
        """参考値の列が真偽値として読めない一覧は例外にする（"False" を真と誤読しないため）。"""
        runs = _runs().astype({"reference_only": str})
        runs.loc[0, "reference_only"] = "yes"
        path = tmp_path / "runs.csv"
        runs.to_csv(path, index=False)
        with pytest.raises(ValueError, match="真偽値"):
            load_rq2_relative_rmse(path)

    def test_rejects_missing_condition(self, tmp_path: Path) -> None:
        """条件が欠けた一覧は例外にする。"""
        runs = _runs()
        lacking = runs[~((runs["group"] == "main") & (runs["scale_m"] == 90))]
        path = tmp_path / "runs.csv"
        lacking.to_csv(path, index=False)
        with pytest.raises(ValueError, match="そろっていません"):
            load_rq2_relative_rmse(path)

    def test_rejects_duplicated_condition(self, tmp_path: Path) -> None:
        """同じ条件のランが重複した一覧は例外にする。"""
        runs = _runs()
        path = tmp_path / "runs.csv"
        pd.concat([runs, runs[runs["group"] == "main"].head(1)]).to_csv(path, index=False)
        with pytest.raises(ValueError, match="重複"):
            load_rq2_relative_rmse(path)


class TestLoadRq2ShapShares:
    """RQ2 の SHAP の割合の読み込みを検証する。"""

    def _paths(
        self,
        tmp_path: Path,
        ranks: pd.DataFrame | None = None,
        stability: pd.DataFrame | None = None,
    ) -> tuple[Path, Path]:
        """入力の CSV を書く。"""
        ranks_path = tmp_path / "ranks.csv"
        stability_path = tmp_path / "stability.csv"
        (_shap_ranks() if ranks is None else ranks).to_csv(ranks_path, index=False)
        (_stability() if stability is None else stability).to_csv(stability_path, index=False)
        return ranks_path, stability_path

    def test_rejects_missing_survey_range(self, tmp_path: Path) -> None:
        """都心部の変数に反復の幅が無い場合は例外にする（縦棒が黙って消えるのを防ぐ）。"""
        stability = _stability()
        dropped = (
            (stability["scenario"] == LIMITED)
            & (stability["scale_m"] == 90)
            & (stability["feature"] == "NDBI")
        )
        with pytest.raises(ValueError, match="反復の幅"):
            load_rq2_shap_shares(*self._paths(tmp_path, stability=stability[~dropped]))

    def test_adds_seed_range_only_for_survey(self, tmp_path: Path) -> None:
        """都心部にだけ反復の幅が付き、全域は欠損値になる。"""
        table = load_rq2_shap_shares(*self._paths(tmp_path))
        survey = table[table["analysis_area"] == SURVEY]
        roi = table[table["analysis_area"] != SURVEY]
        assert survey["share_min"].notna().all()
        assert roi["share_min"].isna().all()
        expected = _shap_ranks().query("group == 'main'")["shap_share"]
        assert sorted(table["share"]) == pytest.approx(sorted(expected))

    def test_rejects_inconsistent_feature_sets(self, tmp_path: Path) -> None:
        """条件によって変数の組が違う表は例外にする（割合の比較ができないため）。"""
        ranks = _shap_ranks()
        dropped = (
            (ranks["scenario"] == LIMITED)
            & (ranks["scale_m"] == 300)
            & (ranks["feature"] == "BUILD_COV")
        )
        with pytest.raises(ValueError, match="変数の組"):
            load_rq2_shap_shares(*self._paths(tmp_path, ranks[~dropped]))

    def test_rejects_duplicated_feature(self, tmp_path: Path) -> None:
        """同じ条件・同じ変数の行が重複した表は例外にする。"""
        ranks = _shap_ranks()
        with pytest.raises(ValueError, match="複数"):
            load_rq2_shap_shares(*self._paths(tmp_path, pd.concat([ranks, ranks.head(1)])))

    def test_rejects_unknown_feature(self, tmp_path: Path) -> None:
        """対応表に無い変数がある表は例外にする（列名のまま図に残さないため）。"""
        ranks = _shap_ranks()
        ranks.loc[ranks["feature"] == "BUILD_COV", "feature"] = "NEW_VAR"
        with pytest.raises(KeyError, match="NEW_VAR"):
            load_rq2_shap_shares(*self._paths(tmp_path, ranks))


class TestRequireFeatureLabels:
    """変数名の対応の一括確認を検証する。"""

    def test_accepts_known_features(self) -> None:
        """すべて対応表にあれば何もしない（重複していてもよい）。"""
        require_feature_labels(["NDBI", "LULC_BUILT_COV", "NDBI"])

    def test_rejects_unknown_feature(self) -> None:
        """1 つでも対応表に無い列名があれば例外にする。"""
        with pytest.raises(KeyError, match="NEW_VAR"):
            require_feature_labels(["NDBI", "NEW_VAR"])


class TestLoadRq3Intervals:
    """RQ3 の反復比較の読み込みを検証する。"""

    def test_reads_corrected_intervals(self, tmp_path: Path) -> None:
        """両範囲の差と補正 t 区間を読む。"""
        paths = {area: _repeated_json(tmp_path / f"{area}.json", area) for area in AREAS}
        table = load_rq3_intervals(paths)
        metrics = [metric for _, _, panel in RQ3_PANELS for metric in panel]
        assert len(table) == len(AREAS) * len(metrics)
        assert (table["lower"] < table["mean_difference"]).all()
        assert (table["mean_difference"] < table["upper"]).all()

    def test_rejects_missing_area(self, tmp_path: Path) -> None:
        """範囲が片方しか無い場合は例外にする。"""
        path = _repeated_json(tmp_path / "roi.json", "roi")
        with pytest.raises(ValueError, match="両方"):
            load_rq3_intervals({"roi": path})

    def test_rejects_area_mismatch(self, tmp_path: Path) -> None:
        """ファイルに記録された範囲が指定と違う場合は例外にする（取り違えの防止）。"""
        paths = {area: _repeated_json(tmp_path / f"{area}.json", "roi") for area in AREAS}
        with pytest.raises(ValueError, match="範囲が survey ではありません"):
            load_rq3_intervals(paths)

    def test_rejects_missing_metric(self, tmp_path: Path) -> None:
        """指標の区間が無い場合は例外にする。"""
        paths = {area: _repeated_json(tmp_path / f"{area}.json", area) for area in AREAS}
        payload = json.loads(paths["roi"].read_text(encoding="utf-8"))
        del payload["repeated_kfold"]["metrics"]["rf_rmse"]
        paths["roi"].write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(ValueError, match="rf_rmse"):
            load_rq3_intervals(paths)


def test_highlighted_features_orders_by_base_share(tmp_path: Path) -> None:
    """閾値以上の変数を 30 m・全域の割合の大きい順に選ぶ。"""
    ranks_path = tmp_path / "ranks.csv"
    stability_path = tmp_path / "stability.csv"
    _shap_ranks().to_csv(ranks_path, index=False)
    _stability().to_csv(stability_path, index=False)
    table = load_rq2_shap_shares(ranks_path, stability_path)
    # BUILD_COV の割合は 0.05 ÷ 1.0 = 5% で閾値ちょうど、描画の設定が無いため「その他」に入る
    assert highlighted_features(table, LIMITED) == [
        "NDBI",
        "LULC_BUILT_COV",
        "POP_DEN_WORLDPOP2020",
    ]


def test_highlighted_features_warns_unstyled(caplog: pytest.LogCaptureFixture) -> None:
    """割合が閾値以上でも描画の設定が無い変数は、警告して「その他」に回す。"""
    rows = [
        {
            "scenario": LIMITED,
            "analysis_area": area,
            "scale_m": scale,
            "feature": feature,
            "share": share,
        }
        for area in AREAS
        for scale in SCALES_M
        for feature, share in (("NDBI", 0.7), ("ROAD_DEN", 0.3))
    ]
    with caplog.at_level("WARNING"):
        features = highlighted_features(pd.DataFrame(rows), LIMITED)
    assert features == ["NDBI"]
    assert "ROAD_DEN" in caplog.text


class TestFigures:
    """描画関数を検証する。"""

    def test_shap_importance_figure(self, tmp_path: Path) -> None:
        """RQ1 の図に識別子が残らない。"""
        tables = {
            scenario: load_shap_importance(
                _write_shap_csv(
                    tmp_path / f"{scenario}.csv",
                    {feature: 1.0 / (no + 1) for no, feature in enumerate(features)},
                )
            )
            for scenario, features in SCENARIO_FEATURES.items()
        }
        fig = build_shap_importance_figure(tables)
        assert "市街地の面積率" in _figure_texts(fig)
        _assert_no_identifiers(fig)

    def test_shap_importance_figure_requires_both_scenarios(self, tmp_path: Path) -> None:
        """シナリオが片方しか無い場合は例外にする。"""
        table = load_shap_importance(_write_shap_csv(tmp_path / "s.csv", {"NDBI": 1.0}))
        with pytest.raises(ValueError, match="両方"):
            build_shap_importance_figure({SATELLITE_ONLY: table})

    def test_relative_rmse_figure(self, tmp_path: Path) -> None:
        """RQ2 の主指標の図に識別子が残らない。"""
        path = tmp_path / "runs.csv"
        _runs().to_csv(path, index=False)
        fig = build_relative_rmse_figure(load_rq2_relative_rmse(path))
        assert "都心部の 300 m（参考値）" in _figure_texts(fig)
        _assert_no_identifiers(fig)

    def test_relative_rmse_figure_follows_reference_flag(self, tmp_path: Path) -> None:
        """参考値の凡例はラン一覧の列から作り、定数に頼らない。"""
        runs = _runs()
        runs["reference_only"] = (runs["analysis_area"] == "roi") & (runs["scale_m"] == 300)
        path = tmp_path / "runs.csv"
        runs.to_csv(path, index=False)
        fig = build_relative_rmse_figure(load_rq2_relative_rmse(path))
        texts = _figure_texts(fig)
        plt.close(fig)
        assert "全域の 300 m（参考値）" in texts

    def test_relative_rmse_figure_rejects_reference_before_main(self, tmp_path: Path) -> None:
        """参考値のランが系列の途中にある場合は例外にする（点線でつなげないため）。"""
        runs = _runs()
        runs["reference_only"] = (runs["analysis_area"] == SURVEY) & (runs["scale_m"] == 90)
        path = tmp_path / "runs.csv"
        runs.to_csv(path, index=False)
        with pytest.raises(ValueError, match="細かい解像度"):
            build_relative_rmse_figure(load_rq2_relative_rmse(path))
        plt.close("all")

    def test_shap_share_figure(self, tmp_path: Path) -> None:
        """RQ2 の割合の図に識別子が残らず、その他の変数の合計が凡例に載る。"""
        ranks_path = tmp_path / "ranks.csv"
        stability_path = tmp_path / "stability.csv"
        _shap_ranks().to_csv(ranks_path, index=False)
        _stability().to_csv(stability_path, index=False)
        fig = build_shap_share_figure(load_rq2_shap_shares(ranks_path, stability_path))
        assert "その他の変数の合計" in _figure_texts(fig)
        _assert_no_identifiers(fig)

    def test_scenario_difference_figure(self, tmp_path: Path) -> None:
        """RQ3 の図に識別子が残らない。"""
        paths = {area: _repeated_json(tmp_path / f"{area}.json", area) for area in AREAS}
        _assert_no_identifiers(build_scenario_difference_figure(load_rq3_intervals(paths)))

    def test_save_figure_writes_png(self, tmp_path: Path) -> None:
        """図を PNG で保存する。"""
        fig, _ = plt.subplots()
        output = save_figure(fig, tmp_path / "sub" / "figure.png")
        assert output.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_main_writes_four_figures(tmp_path: Path) -> None:
    """保存済みの結果を模したファイルから 4 枚の図を書く。"""
    for scenario, features in SCENARIO_FEATURES.items():
        _write_shap_csv(tmp_path / f"{scenario}.csv", dict.fromkeys(features, 0.5))
    _runs().to_csv(tmp_path / "runs.csv", index=False)
    _shap_ranks().to_csv(tmp_path / "ranks.csv", index=False)
    _stability().to_csv(tmp_path / "stability.csv", index=False)
    for area in AREAS:
        _repeated_json(tmp_path / f"{area}.json", area)
    output_dir = tmp_path / "out"
    saved = main(
        [
            "--output-dir",
            str(output_dir),
            "--satellite-only-shap-csv",
            str(tmp_path / f"{SATELLITE_ONLY}.csv"),
            "--limited-shap-csv",
            str(tmp_path / f"{LIMITED}.csv"),
            "--rq2-runs-csv",
            str(tmp_path / "runs.csv"),
            "--rq2-shap-ranks-csv",
            str(tmp_path / "ranks.csv"),
            "--rq2-stability-csv",
            str(tmp_path / "stability.csv"),
            "--rq3-roi-json",
            str(tmp_path / "roi.json"),
            "--rq3-survey-json",
            str(tmp_path / "survey.json"),
        ]
    )
    names = {RQ1_SHAP_NAME, RQ2_RELATIVE_RMSE_NAME, RQ2_SHAP_SHARE_NAME, RQ3_DIFFERENCE_NAME}
    assert {path.name for path in saved} == names
    assert all((output_dir / name).is_file() for name in names)
