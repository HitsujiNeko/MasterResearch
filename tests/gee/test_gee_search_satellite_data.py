"""gee_search_satellite_data.py（観測選定指標の実効ROIカバー率）のテスト。

GEEへの接続を伴わない純粋関数（実効ROIカバー率の算出・再ランキング・
観測日時指定の日付範囲）のみを対象とし、`ee` 関連のシーン探索処理はテスト対象外とする。
例外として、観測日時指定の絞り込みは `ee.Filter` を差し替えて組み立て方のみを確かめる。
本来の格子での出力も、`Export.image.toDrive`・格子の取得を差し替えて、引数の受け渡し
（`scale` と `crsTransform` の切り替え・出力先・格子の不一致での停止）のみを確かめる。
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pandas as pd
import pytest

import src.gee.gee_search_satellite_data as search
from tests.helpers import INVALID_GEE_PROJECT_IDS, forbid_authenticate_gee, write_gee_config_csv


def test_calculate_effective_roi_coverage_converts_units() -> None:
    """0-1のシーン被覆率と0-100の有効ピクセル率から0-100の実効カバー率を得る。"""
    effective_roi_coverage = search.calculate_effective_roi_coverage(
        scene_coverage_ratio=0.5, valid_pixel_ratio=80.0
    )

    assert effective_roi_coverage == pytest.approx(40.0)


@pytest.mark.parametrize(
    ("scene_coverage_ratio", "valid_pixel_ratio"),
    [
        (None, 80.0),
        (0.5, None),
        (float("nan"), 80.0),
        (0.5, float("nan")),
    ],
)
def test_calculate_effective_roi_coverage_handles_missing_values(
    scene_coverage_ratio: float | None, valid_pixel_ratio: float | None
) -> None:
    """欠損（None/NaN）入力はNaNとして扱い、誤った実数値を返さない。"""
    effective_roi_coverage = search.calculate_effective_roi_coverage(
        scene_coverage_ratio=scene_coverage_ratio, valid_pixel_ratio=valid_pixel_ratio
    )

    assert math.isnan(effective_roi_coverage)


def test_build_effective_roi_coverage_result_selects_minimum() -> None:
    """選定キーはLST側・指標側の実効カバー率の最小値である。"""
    result = search.build_effective_roi_coverage_result(
        scene_coverage_ratio=0.5,
        lst_valid_pixel_ratio=90.0,
        indices_valid_pixel_ratio=80.0,
    )

    assert result["lst_effective_roi_coverage"] == pytest.approx(45.0)
    assert result["indices_effective_roi_coverage"] == pytest.approx(40.0)
    assert result["effective_roi_coverage"] == pytest.approx(40.0)


def test_build_effective_roi_coverage_result_propagates_nan() -> None:
    """LST・指標のどちらかが欠損している場合、選定キーもNaNとし過大評価しない。"""
    result = search.build_effective_roi_coverage_result(
        scene_coverage_ratio=0.5,
        lst_valid_pixel_ratio=float("nan"),
        indices_valid_pixel_ratio=80.0,
    )

    assert math.isnan(result["effective_roi_coverage"])


def test_add_effective_roi_coverage_columns_preserves_row_order() -> None:
    """列を追加するだけで、既存の行順は変更しない。"""
    results_df = pd.DataFrame(
        {
            "observation_datetime_utc": ["2023-01-01T00:00:00", "2023-01-02T00:00:00"],
            "scene_coverage_ratio": [0.9, 0.5],
            "lst_valid_pixel_ratio": [90.0, 95.0],
            "indices_valid_pixel_ratio": [80.0, 60.0],
        }
    )

    augmented_df = search.add_effective_roi_coverage_columns(results_df)

    assert list(augmented_df["observation_datetime_utc"]) == [
        "2023-01-01T00:00:00",
        "2023-01-02T00:00:00",
    ]
    assert augmented_df.loc[0, "effective_roi_coverage"] == pytest.approx(72.0)
    assert augmented_df.loc[1, "effective_roi_coverage"] == pytest.approx(30.0)


def test_add_effective_roi_coverage_columns_handles_empty_dataframe() -> None:
    """0行のDataFrameでもKeyErrorを送出せず、空の3列を追加して返す。"""
    empty_df = pd.DataFrame(
        columns=["scene_coverage_ratio", "lst_valid_pixel_ratio", "indices_valid_pixel_ratio"]
    )

    augmented_df = search.add_effective_roi_coverage_columns(empty_df)

    assert len(augmented_df) == 0
    assert list(augmented_df.columns) == [
        "scene_coverage_ratio",
        "lst_valid_pixel_ratio",
        "indices_valid_pixel_ratio",
        "lst_effective_roi_coverage",
        "indices_effective_roi_coverage",
        "effective_roi_coverage",
    ]


def test_add_effective_roi_coverage_columns_raises_when_required_column_missing() -> None:
    """必須列が欠けている場合は、生のKeyErrorではなく日本語メッセージのValueErrorを送出する。"""
    results_df = pd.DataFrame({"observation_datetime_utc": ["2023-01-01T00:00:00"]})

    with pytest.raises(ValueError, match="scene_coverage_ratio"):
        search.add_effective_roi_coverage_columns(results_df)


def test_run_rerank_only_updates_results_and_writes_sorted_ranking(tmp_path: Path) -> None:
    """結果CSVは行順維持のまま列追加、ランキングCSVは降順に並べ替えて出力する。"""
    results_csv_path = tmp_path / "results.csv"
    ranking_csv_path = tmp_path / "ranking.csv"
    pd.DataFrame(
        {
            "observation_datetime_utc": [
                "2023-07-07T03:23:05",
                "2023-07-07T03:23:29",
                "2024-11-30T03:23:36",
            ],
            "scene_coverage_ratio": [0.934884, 0.525702, 0.940320],
            "lst_valid_pixel_ratio": [95.571404, 99.600128, 99.903376],
            "indices_valid_pixel_ratio": [94.901696, 99.572892, 99.909538],
        }
    ).to_csv(results_csv_path, index=False, encoding="utf-8")

    search.run_rerank_only(results_csv_path=results_csv_path, ranking_csv_path=ranking_csv_path)

    updated_results_df = pd.read_csv(results_csv_path)
    assert list(updated_results_df["observation_datetime_utc"]) == [
        "2023-07-07T03:23:05",
        "2023-07-07T03:23:29",
        "2024-11-30T03:23:36",
    ]
    assert "effective_roi_coverage" in updated_results_df.columns

    ranked_df = pd.read_csv(ranking_csv_path)
    assert list(ranked_df["observation_datetime_utc"]) == [
        "2024-11-30T03:23:36",
        "2023-07-07T03:23:05",
        "2023-07-07T03:23:29",
    ]
    assert ranked_df["effective_roi_coverage"].is_monotonic_decreasing


def test_run_rerank_only_preserves_existing_column_precision(tmp_path: Path) -> None:
    """既定の高速CSVパーサーによる丸めが発生せず、既存列の値をそのまま保持する。

    pandas.read_csv はデフォルト（非 round-trip）パーサーだと、倍精度浮動小数点の
    最終桁が入力テキストと異なる値に丸められることがある。既存行は変更しない
    という要件のため、round-trip精度での読み込みを検証する。
    """
    results_csv_path = tmp_path / "results.csv"
    # デフォルトパーサーでは丸めが生じる、桁数の多い値を用いる。
    precise_value = "0.009340830889155879"
    results_csv_path.write_text(
        "observation_datetime_utc,scene_coverage_ratio,lst_valid_pixel_ratio,"
        "indices_valid_pixel_ratio\n"
        f"2023-01-05T03:17:38,{precise_value},0.0,0.0\n",
        encoding="utf-8",
    )

    search.run_rerank_only(
        results_csv_path=results_csv_path, ranking_csv_path=tmp_path / "ranking.csv"
    )

    updated_text = results_csv_path.read_text(encoding="utf-8")
    assert precise_value in updated_text


def test_run_rerank_only_raises_when_output_paths_are_identical(tmp_path: Path) -> None:
    """結果CSVとランキングCSVに同一パスを指定した場合、上書き事故を防ぐため例外を送出する。

    後から書き込むランキングCSV（降順ソート済み）が結果CSV（行順維持）を上書きすると、
    既存行順を保つ要件が壊れるため、書き込み前にパスの一致を検証する。
    """
    same_csv_path = tmp_path / "results.csv"
    pd.DataFrame(
        {
            "observation_datetime_utc": ["2023-07-07T03:23:05"],
            "scene_coverage_ratio": [0.934884],
            "lst_valid_pixel_ratio": [95.571404],
            "indices_valid_pixel_ratio": [94.901696],
        }
    ).to_csv(same_csv_path, index=False, encoding="utf-8")

    with pytest.raises(ValueError, match="異なるパス"):
        search.run_rerank_only(results_csv_path=same_csv_path, ranking_csv_path=same_csv_path)


def test_run_rerank_only_raises_when_results_csv_missing(tmp_path: Path) -> None:
    """探索結果CSVが存在しない場合は明示的に例外を送出する。"""
    missing_csv_path = tmp_path / "not_found.csv"

    with pytest.raises(FileNotFoundError):
        search.run_rerank_only(
            results_csv_path=missing_csv_path,
            ranking_csv_path=tmp_path / "ranking.csv",
        )


def test_parse_arguments_accepts_rerank_only_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """--rerank-only / --ranking-csv-path が正しく解析される。"""
    monkeypatch.setattr(
        "sys.argv",
        [
            "gee_search_satellite_data.py",
            "--rerank-only",
            "--ranking-csv-path",
            "custom_ranking.csv",
        ],
    )

    args = search.parse_arguments()

    assert args.rerank_only is True
    assert args.ranking_csv_path == Path("custom_ranking.csv")


def test_main_dispatches_to_rerank_only_without_calling_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """--rerank-only 指定時はGEE接続を伴う run() を呼ばず、rerank専用処理へ分岐する。"""
    calls: dict[str, object] = {}
    monkeypatch.setattr("sys.argv", ["gee_search_satellite_data.py", "--rerank-only"])
    monkeypatch.setattr(
        search,
        "run_rerank_only",
        lambda results_csv_path, ranking_csv_path: calls.__setitem__(
            "rerank_only", (results_csv_path, ranking_csv_path)
        ),
    )
    monkeypatch.setattr(search, "run", lambda **kwargs: calls.__setitem__("run", kwargs))

    search.main()

    assert "rerank_only" in calls
    assert "run" not in calls


def test_main_dispatches_to_run_when_rerank_only_not_specified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """--rerank-only 未指定時は従来通り run()（探索処理）へ分岐する。"""
    calls: dict[str, object] = {}
    monkeypatch.setattr("sys.argv", ["gee_search_satellite_data.py"])
    monkeypatch.setattr(
        search,
        "run_rerank_only",
        lambda **kwargs: calls.__setitem__("rerank_only", kwargs),
    )
    monkeypatch.setattr(search, "run", lambda **kwargs: calls.__setitem__("run", kwargs))

    search.main()

    assert "run" in calls
    assert "rerank_only" not in calls


def test_count_scenes_by_path_row_groups_and_sorts() -> None:
    """path/row は3桁ゼロ埋めの `PPP/RRR` で数え、キーの昇順に並べる（3要素目以降は無視）。"""
    scene_rows = [
        [127, 45, "LC08_127045_20230101"],
        [126, 46, "LC08_126046_20230102"],
        [127, 45, "LC08_127045_20230117"],
        [126.0, 46, "LC08_126046_20230118"],
    ]

    counts = search.count_scenes_by_path_row(scene_rows)

    assert counts == {"126/046": 2, "127/045": 2}
    assert list(counts) == ["126/046", "127/045"]


def test_count_scenes_by_path_row_handles_empty() -> None:
    """シーンが0件なら空の辞書を返す。"""
    assert search.count_scenes_by_path_row([]) == {}


def test_build_failure_summary_lines_reports_counts_per_sensor() -> None:
    """センサごとに対象・成功・失敗の件数を出し、失敗シーンを1件ずつ列挙する。"""
    failures = [
        {"sensor": "L9", "index": 3, "scene_index": "LC09_127045_20230101", "error": "boom"},
    ]

    lines = search.build_failure_summary_lines({"L8": 10, "L9": 5}, failures)

    assert lines == [
        "Landsat8: 対象 10 件 / 成功 10 件 / 失敗 0 件",
        "Landsat9: 対象 5 件 / 成功 4 件 / 失敗 1 件",
        "  失敗: index=3, scene_index=LC09_127045_20230101, error=boom",
    ]


def test_build_target_date_ranges_groups_same_date_and_sorts() -> None:
    """同じ日付の観測日時は1範囲にまとめ、開始日の昇順に（翌日を終了日として）並べる。"""
    ranges = search.build_target_date_ranges(
        {"2024-11-30T03:23:30", "2024-08-10T03:23:09", "2024-08-10T03:23:33"}
    )

    assert ranges == [("2024-08-10", "2024-08-11"), ("2024-11-30", "2024-12-01")]


def test_build_target_date_ranges_crosses_month_and_year_end() -> None:
    """月末・年末・閏日の翌日を正しく求める。"""
    ranges = search.build_target_date_ranges(
        {"2024-12-31T03:23:09", "2024-02-28T03:23:09", "2024-02-29T03:23:09"}
    )

    assert ranges == [
        ("2024-02-28", "2024-02-29"),
        ("2024-02-29", "2024-03-01"),
        ("2024-12-31", "2025-01-01"),
    ]


def test_build_target_date_ranges_handles_empty() -> None:
    """観測日時が0件なら空のリストを返す。"""
    assert search.build_target_date_ranges(set()) == []


@pytest.mark.parametrize("target_observation_datetimes", [None, set()])
def test_filter_collection_by_target_dates_returns_collection_when_unspecified(
    target_observation_datetimes: set[str] | None,
) -> None:
    """日時指定なしでは元のコレクションをそのまま返す（既存の探索結果の scene_index は不変）。"""
    collection = object()

    filtered = search.filter_collection_by_target_dates(
        collection,  # type: ignore[arg-type]
        target_observation_datetimes,
    )

    assert filtered is collection


class _RecordingCollection:
    """`filter` の呼び出しを記録し、`merge` を呼ぶと失敗する ImageCollection の代役。"""

    def __init__(self) -> None:
        self.filters: list[Any] = []

    def filter(self, ee_filter: Any) -> _RecordingCollection:
        """渡されたフィルタを記録して自身を返す。"""
        self.filters.append(ee_filter)
        return self

    def merge(self, other: Any) -> None:
        """merge は system:index に接頭辞を付けるため、呼ばれたらテストを失敗させる。"""
        raise AssertionError("merge は使わない")


@pytest.mark.parametrize(
    ("target_observation_datetimes", "expected_date_filters"),
    [
        (
            {"2022-09-06T03:23:58"},
            (("date", "2022-09-06", "2022-09-07"),),
        ),
        (
            {"2024-11-30T03:23:30", "2024-08-10T03:23:09", "2022-09-06T03:23:58"},
            (
                ("date", "2022-09-06", "2022-09-07"),
                ("date", "2024-08-10", "2024-08-11"),
                ("date", "2024-11-30", "2024-12-01"),
            ),
        ),
    ],
)
def test_filter_collection_by_target_dates_filters_once_without_merge(
    monkeypatch: pytest.MonkeyPatch,
    target_observation_datetimes: set[str],
    expected_date_filters: tuple[tuple[str, str, str], ...],
) -> None:
    """1日でも複数日でも merge せず、日付範囲の OR で1回だけ filter する。"""
    monkeypatch.setattr(
        search.ee.Filter, "date", staticmethod(lambda start, end: ("date", start, end))
    )
    monkeypatch.setattr(search.ee.Filter, "Or", staticmethod(lambda *filters: ("or", filters)))
    collection = _RecordingCollection()

    filtered = search.filter_collection_by_target_dates(
        collection,  # type: ignore[arg-type]
        target_observation_datetimes,
    )

    assert filtered is collection
    assert collection.filters == [("or", expected_date_filters)]


def test_build_failure_summary_lines_raises_on_unlisted_sensor() -> None:
    """件数の辞書にないセンサの失敗記録は、誤った件数を出さずに例外とする。"""
    failures = [{"sensor": "L9", "index": 0, "scene_index": "不明", "error": "x"}]

    with pytest.raises(ValueError, match="シーン数が不明なセンサ"):
        search.build_failure_summary_lines({"L8": 3}, failures)


class FakeLstImage:
    """`select`・`mask`・`updateMask` の呼び出しを記録する、LST 画像の代用。"""

    def __init__(self, operations: list[str] | None = None) -> None:
        """記録済みの操作を受け取る。

        Args:
            operations: これまでに行った操作の記録。
        """
        self.operations = operations or []

    def select(self, band: str) -> FakeLstImage:
        """バンドの選択を記録する。

        Args:
            band: バンド名。

        Returns:
            FakeLstImage: 操作を記録した画像。
        """
        return FakeLstImage([*self.operations, f"select:{band}"])

    def mask(self) -> FakeLstImage:
        """マスクの取り出しを記録する。

        Returns:
            FakeLstImage: 操作を記録した画像。
        """
        return FakeLstImage([*self.operations, "mask"])

    def updateMask(self, mask: FakeLstImage) -> FakeLstImage:
        """マスクの適用を記録する。

        Args:
            mask: 適用するマスク。

        Returns:
            FakeLstImage: 操作を記録した画像。
        """
        return FakeLstImage([*self.operations, f"updateMask({','.join(mask.operations)})"])


def patch_lst_dependencies(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """`build_lst_image` が呼ぶ GEE の処理を差し替え、SMW 法への引数を記録する。

    Args:
        monkeypatch: pytest の monkeypatch。

    Returns:
        list[dict[str, Any]]: `calculate_lst_smw` へ渡された引数の記録。
    """
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(search, "cloud_mask", lambda image: f"masked_{image}")
    monkeypatch.setattr(search, "get_matching_toa_image", lambda image, collection: "toa")

    def fake_calculate_lst_smw(image_sr: Any, image_toa: Any, roi: Any, **kwargs: Any) -> str:
        calls.append({"image_sr": image_sr, "image_toa": image_toa, "roi": roi, **kwargs})
        return FakeLstImage()

    monkeypatch.setattr(search, "calculate_lst_smw", fake_calculate_lst_smw)
    return calls


def test_build_lst_image_uses_ndvi_emissivity_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """既定では NDVI 由来の放射率を使う（分析に用いる LST の算出条件を変えない）。"""
    calls = patch_lst_dependencies(monkeypatch)

    image = search.build_lst_image("raw", "toa_collection", "roi", sensor="L9")

    assert image.operations == []
    assert calls == [
        {
            "image_sr": "masked_raw",
            "image_toa": "toa",
            "roi": "roi",
            "use_ndvi": True,
            "sensor": "L9",
        }
    ]


def test_build_lst_image_passes_static_emissivity_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """use_ndvi=False を指定すると、SMW 法へ ASTER の静的な放射率の指定が渡る。"""
    calls = patch_lst_dependencies(monkeypatch)

    search.build_lst_image("raw", "toa_collection", "roi", use_ndvi=False)

    assert calls[0]["use_ndvi"] is False
    assert calls[0]["sensor"] == "L8"


def test_build_lst_image_masks_static_emissivity_by_sr_validity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """EM0 版は、雲マスク後の SR から求めた NDVI の有効画素に全バンドを限る。"""
    patch_lst_dependencies(monkeypatch)

    image = search.build_lst_image("raw", "toa_collection", "roi", use_ndvi=False)

    assert image.operations == ["updateMask(select:NDVI,mask)"]


@pytest.mark.parametrize("gee_project_id", INVALID_GEE_PROJECT_IDS)
def test_run_stops_before_authentication_without_project_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gee_project_id: str
) -> None:
    """設定 CSV のプロジェクト ID が空欄（NaN）・プレースホルダなら、認証の前に止まる。"""
    config_path = write_gee_config_csv(tmp_path / "config.csv", gee_project_id)
    forbid_authenticate_gee(monkeypatch, search)

    with pytest.raises(ValueError, match="GEEプロジェクトID"):
        search.run(config_path=config_path, output_csv_path=tmp_path / "out.csv")
    assert not (tmp_path / "out.csv").exists()


# --- 本来の格子での出力 ---

NATIVE_TRANSFORM = [30.0, 0.0, 528885.0, 0.0, -30.0, 2373615.0]
NATIVE_GRID = search.NativeGrid(crs="EPSG:32648", transform=tuple(NATIVE_TRANSFORM))


def test_parse_projection_info_returns_grid() -> None:
    """`projection().getInfo()` の座標系と係数 6 個を取り出す。"""
    grid = search.parse_projection_info(
        {"type": "Projection", "crs": "EPSG:32648", "transform": [30, 0, 528885, 0, -30, 2373615]}
    )

    assert grid == NATIVE_GRID
    assert grid.to_record() == {"crs": "EPSG:32648", "transform": NATIVE_TRANSFORM}


@pytest.mark.parametrize(
    "projection_info",
    [
        {"wkt": "PROJCS[...]", "transform": NATIVE_TRANSFORM},
        {"crs": "", "transform": NATIVE_TRANSFORM},
        {"crs": "EPSG:32648"},
        {"crs": "EPSG:32648", "transform": NATIVE_TRANSFORM[:4]},
        {"crs": "EPSG:32648", "transform": [30, 0, "x", 0, -30, 0]},
    ],
)
def test_parse_projection_info_rejects_incomplete_projection(
    projection_info: dict[str, Any],
) -> None:
    """座標系の識別子・係数 6 個が揃わない投影は、格子として使わない。"""
    with pytest.raises(ValueError, match="投影"):
        search.parse_projection_info(projection_info)


def test_validate_same_grid_accepts_identical_grid() -> None:
    """座標系と係数が一致すれば止めない（許容差以内の丸めの差も一致とみなす）。"""
    nearly_same = search.NativeGrid(
        crs="EPSG:32648", transform=(30.0, 0.0, 528885.0 + 1e-9, 0.0, -30.0, 2373615.0)
    )

    search.validate_same_grid(NATIVE_GRID, NATIVE_GRID)
    search.validate_same_grid(NATIVE_GRID, nearly_same)


@pytest.mark.parametrize(
    "toa_grid",
    [
        search.NativeGrid(crs="EPSG:32647", transform=tuple(NATIVE_TRANSFORM)),
        search.NativeGrid(crs="EPSG:32648", transform=(30.0, 0.0, 528900.0, 0.0, -30.0, 2373615.0)),
        search.NativeGrid(
            crs="EPSG:32648", transform=(100.0, 0.0, 528885.0, 0.0, -100.0, 2373615.0)
        ),
    ],
)
def test_validate_same_grid_rejects_mismatch(toa_grid: search.NativeGrid) -> None:
    """座標系・原点・画素の大きさのどれかが違えば、格子の不一致として止める。"""
    with pytest.raises(search.GridMismatchError, match="格子が一致しない"):
        search.validate_same_grid(NATIVE_GRID, toa_grid)


def test_resolve_native_grid_uses_sr_and_matching_toa_bands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SR の反射バンドの格子を返し、同じシーンの TOA の熱赤外バンドと照合する。"""
    requested: list[tuple[str, str]] = []
    monkeypatch.setattr(search, "get_matching_toa_image", lambda image, collection: "toa_image")

    def fake_fetch_band_grid(image: str, band_name: str) -> search.NativeGrid:
        requested.append((image, band_name))
        return NATIVE_GRID

    monkeypatch.setattr(search, "fetch_band_grid", fake_fetch_band_grid)

    grid = search.resolve_native_grid("sr_image", "toa_collection")

    assert grid == NATIVE_GRID
    assert requested == [("sr_image", "SR_B4"), ("toa_image", "B10")]


def test_resolve_native_grid_raises_when_toa_grid_differs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TOA の格子が SR と違えば、格子を返さずに止める。"""
    shifted = search.NativeGrid(
        crs="EPSG:32648", transform=(30.0, 0.0, 528900.0, 0.0, -30.0, 2373615.0)
    )
    monkeypatch.setattr(search, "get_matching_toa_image", lambda image, collection: "toa_image")
    monkeypatch.setattr(
        search,
        "fetch_band_grid",
        lambda image, band_name: NATIVE_GRID if image == "sr_image" else shifted,
    )

    with pytest.raises(search.GridMismatchError):
        search.resolve_native_grid("sr_image", "toa_collection")


def test_build_export_grid_parameters_keeps_default_grid() -> None:
    """格子を指定しなければ、従来どおり output_epsg・30 m で出力する。"""
    assert search.build_export_grid_parameters(4326, None) == {"crs": "EPSG:4326", "scale": 30}


def test_build_export_grid_parameters_uses_native_grid_without_scale() -> None:
    """本来の格子では crs と crsTransform を渡し、scale は渡さない（GEE が同時指定を拒むため）。"""
    parameters = search.build_export_grid_parameters(4326, NATIVE_GRID)

    assert parameters == {"crs": "EPSG:32648", "crsTransform": NATIVE_TRANSFORM}
    assert "scale" not in parameters


class FakeExportImage:
    """`clip`・`select`・`set` を受け付ける、出力する画像の代用。"""

    def clip(self, roi: Any) -> FakeExportImage:
        """ROI でのクリップの代用。

        Args:
            roi: ROI。

        Returns:
            FakeExportImage: 自身。
        """
        return self

    def select(self, bands: Any) -> FakeExportImage:
        """バンドの選択の代用。

        Args:
            bands: バンド名。

        Returns:
            FakeExportImage: 自身。
        """
        return self

    def set(self, properties: dict[str, Any]) -> FakeExportImage:
        """属性の設定の代用。

        Args:
            properties: 属性。

        Returns:
            FakeExportImage: 自身。
        """
        return self


def patch_export_to_drive(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """`Export.image.toDrive` を差し替え、渡された引数を記録する。

    Args:
        monkeypatch: pytest の monkeypatch。

    Returns:
        list[dict[str, Any]]: `toDrive` へ渡された引数の記録。
    """
    calls: list[dict[str, Any]] = []

    class FakeTask:
        def start(self) -> None:
            calls[-1]["started"] = True

    def fake_to_drive(**kwargs: Any) -> FakeTask:
        calls.append(kwargs)
        return FakeTask()

    monkeypatch.setattr(search.ee.batch.Export.image, "toDrive", fake_to_drive)
    return calls


@pytest.mark.parametrize("export_name", ["lst", "indices"])
def test_export_functions_switch_grid_parameters(
    monkeypatch: pytest.MonkeyPatch, export_name: str
) -> None:
    """LST・指標の出力関数は、既定では scale=30、本来の格子では crsTransform を渡す。"""
    calls = patch_export_to_drive(monkeypatch)
    common = {
        "image": FakeExportImage(),
        "roi": "roi",
        "output_epsg": 4326,
        "folder_name": "folder",
        "description": "name",
        "observation_datetime_utc": "2022-09-06T03:23:58",
    }
    export = search.export_lst_to_drive
    if export_name == "indices":
        common["band_names"] = ["NDVI"]
        export = search.export_indices_to_drive

    export(**common)
    export(**common, native_grid=NATIVE_GRID)

    assert calls[0]["crs"] == "EPSG:4326"
    assert calls[0]["scale"] == 30
    assert "crsTransform" not in calls[0]
    assert calls[1]["crs"] == "EPSG:32648"
    assert calls[1]["crsTransform"] == NATIVE_TRANSFORM
    assert "scale" not in calls[1]
    assert all(call["started"] for call in calls)


def test_build_scene_drive_folders_separates_native_grid() -> None:
    """本来の格子では、LST・指標とも既定のフォルダ名に接尾辞を付けて分ける。"""
    config = {"drive_export_folder": "LST_hanoi_2022to2024"}

    assert search.build_scene_drive_folders(config, "2022-09-06", native_grid=False) == (
        "LST_hanoi_2022to2024",
        "INDICES_hanoi_2022to2024",
    )
    assert search.build_scene_drive_folders(config, "2022-09-06", native_grid=True) == (
        "LST_hanoi_2022to2024_native_grid",
        "INDICES_hanoi_2022to2024_native_grid",
    )


def test_build_empty_export_record_adds_grid_columns_only_for_native_grid() -> None:
    """格子の列は本来の格子の実行でだけ加え、既定の結果 CSV の列は変えない。"""
    default_record = search.build_empty_export_record(native_grid=False)
    native_record = search.build_empty_export_record(native_grid=True)

    assert list(default_record) == [
        "lst_drive_folder",
        "indices_drive_folder",
        "lst_export_description",
        "indices_export_description",
    ]
    assert list(native_record) == [*default_record, "native_grid_crs", "native_grid_transform"]
    assert set(native_record.values()) == {""}


def patch_scene_exports(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """`start_scene_exports` が呼ぶ出力関数を差し替え、引数を記録する。

    Args:
        monkeypatch: pytest の monkeypatch。

    Returns:
        tuple[list[dict[str, Any]], list[dict[str, Any]]]: LST・指標の出力関数への引数の記録。
    """
    lst_calls: list[dict[str, Any]] = []
    indices_calls: list[dict[str, Any]] = []
    monkeypatch.setattr(search, "export_lst_to_drive", lambda **kwargs: lst_calls.append(kwargs))
    monkeypatch.setattr(
        search, "export_indices_to_drive", lambda **kwargs: indices_calls.append(kwargs)
    )
    return lst_calls, indices_calls


def start_exports_for_test(native_grid: bool) -> dict[str, str]:
    """テスト用の引数で `start_scene_exports` を呼ぶ。

    Args:
        native_grid: 本来の格子で出力するか。

    Returns:
        dict[str, str]: 結果 CSV に記録する列。
    """
    return search.start_scene_exports(
        lst_image="lst",
        indices_image="indices",
        raw_sr_image="sr",
        collection_toa="toa",
        roi="roi",
        config={"drive_export_folder": "LST_hanoi_2022to2024", "output_epsg": 4326},
        band_names=["NDVI"],
        observation_datetime_utc="2022-09-06T03:23:58",
        sensor="L8",
        native_grid=native_grid,
    )


def test_start_scene_exports_passes_native_grid_and_records_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """本来の格子では、取得した格子を LST・指標の両方に渡し、結果の列に記録する。"""
    lst_calls, indices_calls = patch_scene_exports(monkeypatch)
    monkeypatch.setattr(search, "resolve_native_grid", lambda image, collection: NATIVE_GRID)

    record = start_exports_for_test(native_grid=True)

    assert lst_calls[0]["native_grid"] == NATIVE_GRID
    assert indices_calls[0]["native_grid"] == NATIVE_GRID
    assert lst_calls[0]["folder_name"] == "LST_hanoi_2022to2024_native_grid"
    assert lst_calls[0]["description"] == "LST_Landsat8_20220906_032358Z"
    assert record["native_grid_crs"] == "EPSG:32648"
    assert json.loads(record["native_grid_transform"]) == NATIVE_TRANSFORM


def test_start_scene_exports_keeps_default_grid(monkeypatch: pytest.MonkeyPatch) -> None:
    """既定では格子を取得せず、従来の出力先・列のまま出力する。"""
    lst_calls, indices_calls = patch_scene_exports(monkeypatch)

    def fail_if_called(image: Any, collection: Any) -> None:
        raise AssertionError("既定の出力で格子を取得してはならない")

    monkeypatch.setattr(search, "resolve_native_grid", fail_if_called)

    record = start_exports_for_test(native_grid=False)

    assert lst_calls[0]["native_grid"] is None
    assert indices_calls[0]["folder_name"] == "INDICES_hanoi_2022to2024"
    assert "native_grid_crs" not in record


def test_start_scene_exports_starts_no_task_on_grid_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """格子が一致しなければ、LST・指標のどちらのタスクも起動しない。"""
    lst_calls, indices_calls = patch_scene_exports(monkeypatch)

    def raise_mismatch(image: Any, collection: Any) -> None:
        raise search.GridMismatchError("格子が一致しない")

    monkeypatch.setattr(search, "resolve_native_grid", raise_mismatch)

    with pytest.raises(search.GridMismatchError):
        start_exports_for_test(native_grid=True)
    assert lst_calls == []
    assert indices_calls == []


@pytest.mark.parametrize(
    ("export_enabled", "export_eligible", "forced_export", "native_grid", "expected"),
    [
        (False, True, True, False, False),
        (False, True, True, True, False),
        (True, True, False, False, True),
        (True, False, True, False, True),
        (True, False, False, False, False),
        (True, True, False, True, False),
        (True, False, True, True, True),
        (True, True, True, True, True),
    ],
    ids=[
        "export_disabled",
        "export_disabled_native",
        "eligible",
        "forced",
        "neither",
        "native_eligible_only",
        "native_forced",
        "native_eligible_and_forced",
    ],
)
def test_should_start_export(
    export_enabled: bool,
    export_eligible: bool,
    forced_export: bool,
    native_grid: bool,
    expected: bool,
) -> None:
    """本来の格子では、条件を満たすだけのシーンは出力せず、指定した観測だけを出力する。"""
    assert (
        search.should_start_export(export_enabled, export_eligible, forced_export, native_grid)
        is expected
    )


class _FakeInfo:
    """`getInfo()` で値を返すだけの GEE オブジェクトの代役。"""

    def __init__(self, value: Any) -> None:
        self.value = value

    def getInfo(self) -> Any:  # noqa: N802 - GEE の API 名に合わせる
        return self.value


class _FakeSrCollection:
    """2シーンを持つ SR コレクションの代役。"""

    scene_rows = [[127, 45, "scene_a"], [127, 45, "scene_b"]]

    def size(self) -> _FakeInfo:
        return _FakeInfo(len(self.scene_rows))

    def reduceColumns(  # noqa: N802 - GEE の API 名に合わせる
        self, reducer: Any, selectors: list[str]
    ) -> dict[str, Any]:
        return {"list": self.scene_rows}

    def toList(self, count: int) -> _FakeImageList:  # noqa: N802 - GEE の API 名に合わせる
        return _FakeImageList([row[2] for row in self.scene_rows[:count]])


class _FakeImageList:
    """`get(index)` でシーンを返す ee.List の代役。"""

    def __init__(self, images: list[str]) -> None:
        self.images = images

    def get(self, index: int) -> str:
        return self.images[index]


def _patch_sensor_scene_inputs(monkeypatch: pytest.MonkeyPatch, process_scene: Any) -> None:
    """`process_sensor_scenes` が GEE へ問い合わせる部分を代役に差し替える。"""
    monkeypatch.setattr(
        search,
        "get_raw_landsat_collections",
        lambda *args, **kwargs: ("toa", _FakeSrCollection()),
    )
    monkeypatch.setattr(
        search, "filter_collection_by_target_dates", lambda collection, targets: collection
    )
    monkeypatch.setattr(
        search,
        "ee",
        SimpleNamespace(
            List=_FakeInfo,
            Reducer=SimpleNamespace(toList=lambda count: None),
            Image=lambda image: image,
        ),
    )
    monkeypatch.setattr(search, "process_scene", process_scene)


def test_process_sensor_scenes_stops_on_grid_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    """格子の不一致は失敗シーンとして記録せず、残りのシーンを処理せずに止める。"""
    calls: list[Any] = []

    def raise_grid_mismatch(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs["raw_sr_image"])
        raise search.GridMismatchError("SR と TOA の格子が一致しない")

    _patch_sensor_scene_inputs(monkeypatch, raise_grid_mismatch)

    with pytest.raises(search.GridMismatchError):
        search.process_sensor_scenes(
            sensor="L8",
            roi="roi",
            config={"start_date": "2022-01-01", "end_date": "2023-01-01"},
            band_names=["NDVI"],
            export_enabled=True,
            native_grid=True,
        )

    assert calls == ["scene_a"]


def test_process_sensor_scenes_records_other_errors_and_continues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """格子の不一致以外の例外は、失敗シーンとして記録して次のシーンへ進む（対照）。"""
    calls: list[Any] = []

    def raise_value_error(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs["raw_sr_image"])
        raise ValueError("その他の失敗")

    _patch_sensor_scene_inputs(monkeypatch, raise_value_error)

    results, failures, image_count = search.process_sensor_scenes(
        sensor="L8",
        roi="roi",
        config={"start_date": "2022-01-01", "end_date": "2023-01-01"},
        band_names=["NDVI"],
        export_enabled=True,
        native_grid=True,
    )

    assert calls == ["scene_a", "scene_b"]
    assert results == []
    assert [failure["scene_index"] for failure in failures] == ["scene_a", "scene_b"]
    assert image_count == 2


NATIVE_GRID_BASE_ARGV = [
    "gee_search_satellite_data.py",
    "--native-grid",
    "--export",
    "--target-observation-datetimes",
    "2022-09-06T03:23:58",
    "--output-csv-path",
    "native.csv",
]


def test_parse_arguments_accepts_native_grid(monkeypatch: pytest.MonkeyPatch) -> None:
    """出力・観測日時・既定と別の結果 CSV が揃えば --native-grid を受け付ける。"""
    monkeypatch.setattr("sys.argv", NATIVE_GRID_BASE_ARGV)

    args = search.parse_arguments()

    assert args.native_grid is True
    assert args.output_csv_path == Path("native.csv")


@pytest.mark.parametrize(
    "argv",
    [
        [arg for arg in NATIVE_GRID_BASE_ARGV if arg != "--export"],
        NATIVE_GRID_BASE_ARGV[:3] + NATIVE_GRID_BASE_ARGV[5:],
        NATIVE_GRID_BASE_ARGV[:5],
        [*NATIVE_GRID_BASE_ARGV[:5], "--output-csv-path", str(search.DEFAULT_OUTPUT_CSV)],
        [*NATIVE_GRID_BASE_ARGV, "--rerank-only"],
        [*NATIVE_GRID_BASE_ARGV[:4], " ", *NATIVE_GRID_BASE_ARGV[5:]],
        [*NATIVE_GRID_BASE_ARGV[:5], "2023-07-07T03:23:05", *NATIVE_GRID_BASE_ARGV[5:]],
    ],
    ids=[
        "no_export",
        "no_target",
        "default_csv",
        "explicit_default_csv",
        "rerank_only",
        "blank_target",
        "multiple_targets",
    ],
)
def test_parse_arguments_rejects_invalid_native_grid_combination(
    monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    """既定の結果 CSV を上書きしうる・全シーンを出力しうる組み合わせは受け付けない。"""
    monkeypatch.setattr("sys.argv", argv)

    with pytest.raises(SystemExit):
        search.parse_arguments()


def test_parse_arguments_accepts_repeated_same_target_with_native_grid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """同じ観測日時の重複・前後の空白は1つの観測として受け付ける。"""
    monkeypatch.setattr(
        "sys.argv",
        [*NATIVE_GRID_BASE_ARGV[:5], " 2022-09-06T03:23:58 ", *NATIVE_GRID_BASE_ARGV[5:]],
    )

    args = search.parse_arguments()

    assert args.native_grid is True


def test_main_passes_native_grid_to_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """--native-grid の指定を run() へ渡す（未指定時は False）。"""
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(search, "run", lambda **kwargs: calls.append(kwargs))

    monkeypatch.setattr("sys.argv", NATIVE_GRID_BASE_ARGV)
    search.main()
    monkeypatch.setattr("sys.argv", ["gee_search_satellite_data.py"])
    search.main()

    assert [call["native_grid"] for call in calls] == [True, False]
