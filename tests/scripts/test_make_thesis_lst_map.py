"""scripts/make_thesis_lst_map.py のテスト。

作図そのもの（``main``）は QGIS 同梱の Python でしか動かないため、ここでは QGIS に
依存しない部分（引数・座標系の確認）だけを検証する。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "make_thesis_lst_map.py"


def _load_target() -> ModuleType:
    """対象スクリプトをモジュールとして読み込む。"""
    spec = importlib.util.spec_from_file_location("make_thesis_lst_map", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


target = _load_target()


class _FakeCrs:
    """``QgsCoordinateReferenceSystem`` の代わり（authid と PROJ 文字列だけを持つ）。"""

    def __init__(self, authid: str = "", proj: str = "") -> None:
        self._authid = authid
        self._proj = proj

    def authid(self) -> str:
        """EPSG の識別子を返す。"""
        return self._authid

    def toProj(self) -> str:  # QGIS の API 名に合わせる
        """PROJ 文字列を返す。"""
        return self._proj


class _FakeLayer:
    """``QgsVectorLayer`` の代わり（座標系の取得と設定だけを持つ）。"""

    def __init__(self, crs: _FakeCrs) -> None:
        self._crs = crs
        self.assigned: _FakeCrs | None = None

    def crs(self) -> _FakeCrs:
        """座標系を返す。"""
        return self._crs

    def setCrs(self, crs: _FakeCrs) -> None:  # QGIS の API 名に合わせる
        """座標系を設定する。"""
        self.assigned = crs


class TestSetWgs84Crs:
    """座標系の明示を検証する。"""

    def test_keeps_layer_already_epsg4326(self) -> None:
        """EPSG:4326 と読めているレイヤはそのままにする。"""
        layer = _FakeLayer(_FakeCrs("EPSG:4326"))
        target.set_wgs84_crs(layer, _FakeCrs)
        assert layer.assigned is None

    def test_sets_epsg4326_for_unnamed_wgs84(self) -> None:
        """EPSG の番号なしで読まれた WGS84 の経緯度には EPSG:4326 を設定する。"""
        layer = _FakeLayer(_FakeCrs("", "+proj=longlat +datum=WGS84 +no_defs"))
        target.set_wgs84_crs(layer, _FakeCrs)
        assert layer.assigned is not None
        assert layer.assigned.authid() == "EPSG:4326"

    def test_rejects_projected_crs(self) -> None:
        """投影座標系（変換前の EPSG:5897 など）は取り違えとして止める。"""
        layer = _FakeLayer(_FakeCrs("", "+proj=tmerc +lat_0=0 +lon_0=105 +ellps=WGS84 +units=m"))
        with pytest.raises(ValueError, match="EPSG:4326 に変換"):
            target.set_wgs84_crs(layer, _FakeCrs)
        assert layer.assigned is None


class TestParseArguments:
    """引数の解析を検証する。"""

    def test_requires_survey_extent(self) -> None:
        """都心部の範囲は省略できない。"""
        with pytest.raises(SystemExit):
            target.parse_arguments(["repo"])

    def test_output_defaults_to_none(self) -> None:
        """出力先を省略すると既定（images/results/）に任せる。"""
        args = target.parse_arguments(["repo", "--survey-extent", "extent.gpkg"])
        assert args.output is None
        assert args.survey_extent == Path("extent.gpkg")


class TestResolveOutput:
    """出力先の決め方を検証する。"""

    def test_default_is_under_images_results(self, tmp_path: Path) -> None:
        """省略時はリポジトリの images/results/ に出力する。"""
        output = target.resolve_output(None, tmp_path)
        assert output.parent == tmp_path / "images" / "results"

    def test_relative_path_is_based_on_repo_root(self, tmp_path: Path) -> None:
        """相対パスはカレントディレクトリではなくリポジトリのルートを基準にする。"""
        assert (
            target.resolve_output(Path("out") / "map.png", tmp_path) == tmp_path / "out" / "map.png"
        )

    def test_absolute_path_is_kept(self, tmp_path: Path) -> None:
        """絶対パスはそのまま使う。"""
        absolute = tmp_path / "elsewhere" / "map.png"
        assert target.resolve_output(absolute, tmp_path / "repo") == absolute


class TestQgisPrefixPath:
    """QGIS の接頭辞パスの取得を検証する。"""

    def test_returns_value(self) -> None:
        """環境変数の値を返す。"""
        assert target.qgis_prefix_path({"QGIS_PREFIX_PATH": "C:/qgis"}) == "C:/qgis"

    def test_missing_variable_explains_cause(self) -> None:
        """環境変数が無い場合は、QGIS 同梱の Python で実行するよう案内する。"""
        with pytest.raises(RuntimeError, match="python-qgis-ltr.bat"):
            target.qgis_prefix_path({})

    def test_main_explains_before_importing_qgis(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """QGIS 同梱でない Python では、qgis.core の import で落ちる前に案内を出す。"""
        monkeypatch.delenv("QGIS_PREFIX_PATH", raising=False)
        with pytest.raises(RuntimeError, match="QGIS_PREFIX_PATH"):
            target.main(["repo", "--survey-extent", "extent.gpkg"])


def test_survey_extent_relative_path_is_based_on_repo_root(tmp_path: Path) -> None:
    """都心部の範囲の相対パスも、出力先と同じくリポジトリのルートを基準にする。"""
    assert target.resolve_from_root(Path("extent.gpkg"), tmp_path) == tmp_path / "extent.gpkg"


class TestObservationPaths:
    """観測の指定から入出力のパスと日付の表記を作る処理を検証する。"""

    def test_primary_observation_keeps_previous_paths(self) -> None:
        """既定（主採用の観測）では、観測を選べるようにする前と同じ入出力のパスになる。"""
        args = target.parse_arguments(["repo", "--survey-extent", "extent.gpkg"])
        assert args.observation == "20220906_032358"
        assert target.lst_relative_path(args.observation) == (
            Path("data") / "satellite" / "lst" / "2022" / "LST_Landsat8_20220906_032358Z.tif"
        )
        assert target.output_relative_path(args.observation) == (
            Path("images") / "results" / "lst_landsat8_hanoi_20220906_032358.png"
        )

    def test_lst_path_uses_observation_year_folder(self) -> None:
        """LST は観測の年のフォルダから読む（比較用の観測は 2023・2024 年のフォルダ）。"""
        assert target.lst_relative_path("20241130_032336") == (
            Path("data") / "satellite" / "lst" / "2024" / "LST_Landsat8_20241130_032336Z.tif"
        )

    def test_default_output_is_named_after_observation(self, tmp_path: Path) -> None:
        """出力先を省略すると、観測ごとに別のファイル名で images/results/ に出力する。"""
        output = target.resolve_output(None, tmp_path, "20230707_032305")
        assert output == tmp_path / "images" / "results" / "lst_landsat8_hanoi_20230707_032305.png"

    def test_label_is_date_of_observation(self) -> None:
        """論文での日付の表記は YYYY-MM-DD にする。"""
        assert target.parse_observation_id("20230707_032305") == ("2023", "2023-07-07")

    @pytest.mark.parametrize(
        "observation_id", ["2023-07-07", "20230707", "20230707_0323", "x20230707_032305"]
    )
    def test_rejects_malformed_observation_id(self, observation_id: str) -> None:
        """形式の違う識別子は、存在しないパスを作る前に止める。"""
        with pytest.raises(ValueError, match="YYYYMMDD_HHMMSS"):
            target.lst_relative_path(observation_id)

    def test_main_rejects_malformed_observation_before_qgis(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """形式の誤りは、QGIS の環境の確認より先に止める。"""
        monkeypatch.delenv("QGIS_PREFIX_PATH", raising=False)
        with pytest.raises(ValueError, match="YYYYMMDD_HHMMSS"):
            target.main(["repo", "--survey-extent", "extent.gpkg", "--observation", "2024-11-30"])

    def test_stretch_defaults_to_off(self) -> None:
        """色の段階の割り当て直しは、指定したときだけ行う（主採用の図はスタイルのまま）。"""
        args = target.parse_arguments(["repo", "--survey-extent", "extent.gpkg"])
        assert args.stretch is False
        args = target.parse_arguments(["repo", "--survey-extent", "extent.gpkg", "--stretch"])
        assert args.stretch is True


class TestStretchedStops:
    """色の段階の値の作り方を検証する。"""

    def test_dry_season_observation(self) -> None:
        """乾季の観測（平均 24.99 °C・標準偏差 2.03 °C）では 3 °C 間隔で 16〜34 °C になる。"""
        assert target.stretched_stops(24.99, 2.03) == [16, 19, 22, 25, 28, 31, 34]

    def test_covers_three_standard_deviations(self) -> None:
        """両端は平均 ± 3 標準偏差を含む（間隔を標準偏差の切り上げにするため）。"""
        for mean, std in [(35.47, 2.54), (24.99, 2.03), (32.21, 2.66), (30.0, 3.0), (10.4, 0.2)]:
            stops = target.stretched_stops(mean, std)
            assert stops[0] <= mean - 3 * std
            assert stops[-1] >= mean + 3 * std

    def test_returns_seven_increasing_integers(self) -> None:
        """スタイルと同じ 7 段の、昇順の整数を返す。"""
        stops = target.stretched_stops(35.47, 2.54)
        assert len(stops) == 7
        assert all(isinstance(value, int) for value in stops)
        assert stops == sorted(stops)
        assert len(set(stops)) == 7

    def test_offset_of_rounded_center_is_covered(self) -> None:
        """四捨五入した中心が平均からずれる場合も、両端は平均 ± 3 標準偏差を含む。

        平均 30.25 °C・標準偏差 3 °C では、中心は 30 °C になる。間隔を標準偏差の切り上げ
        （3 °C）にすると上端は 39 °C で、平均 + 3 標準偏差（39.25 °C）に届かない。
        """
        stops = target.stretched_stops(30.25, 3.0)
        assert stops[0] <= 30.25 - 9.0
        assert stops[-1] >= 30.25 + 9.0
        assert stops == [18, 22, 26, 30, 34, 38, 42]

    @pytest.mark.parametrize("mean", [20.5, 21.5, 30.49, 30.51, -0.5])
    def test_half_degree_centers_are_covered(self, mean: float) -> None:
        """中心がちょうど 0.5 °C ずれる境界（偶数への丸めを含む）でも両端が範囲を含む。"""
        stops = target.stretched_stops(mean, 2.0)
        assert stops[0] <= mean - 6.0
        assert stops[-1] >= mean + 6.0

    def test_step_is_at_least_one_degree(self) -> None:
        """標準偏差が 1 °C 未満でも、間隔は 1 °C にとどめる（凡例を整数で読めるようにする）。"""
        assert target.stretched_stops(10.4, 0.2) == [7, 8, 9, 10, 11, 12, 13]

    @pytest.mark.parametrize("mean", [float("nan"), float("inf")])
    def test_rejects_non_finite_mean(self, mean: float) -> None:
        """平均が有限でない（統計の失敗）場合は止める。"""
        with pytest.raises(ValueError, match="平均"):
            target.stretched_stops(mean, 2.0)

    @pytest.mark.parametrize("std", [0.0, -1.0, float("nan")])
    def test_rejects_non_positive_std(self, std: float) -> None:
        """標準偏差が正でない（一様な値・統計の失敗）場合は止める。"""
        with pytest.raises(ValueError, match="標準偏差"):
            target.stretched_stops(25.0, std)


class _FakeItem:
    """``QgsColorRampShader.ColorRampItem`` の代わり（値・色・表記だけを持つ）。"""

    def __init__(self, value: float, color: str, label: str) -> None:
        """値・色・凡例の表記を持たせる。

        Args:
            value: 段の値（°C）。
            color: 段の色（``#rrggbb``）。
            label: 凡例の表記。
        """
        self.value = value
        self.color = color
        self.label = label


class _FakeShaderFunction:
    """``QgsColorRampShader`` の代わり。"""

    def __init__(self, items: list[_FakeItem]) -> None:
        """色の段階の項目を持たせ、最小値・最大値は未設定（``None``）にする。

        Args:
            items: 色の段階の項目。
        """
        self.items = items
        self.minimum: float | None = None
        self.maximum: float | None = None

    def colorRampItemList(self) -> list[_FakeItem]:  # QGIS の API 名に合わせる
        """色の段階の項目を返す。"""
        return self.items

    def setColorRampItemList(self, items: list[_FakeItem]) -> None:  # QGIS の API 名に合わせる
        """色の段階の項目を設定する。"""
        self.items = items

    def setMinimumValue(self, value: float) -> None:  # QGIS の API 名に合わせる
        """最小値を設定する。"""
        self.minimum = value

    def setMaximumValue(self, value: float) -> None:  # QGIS の API 名に合わせる
        """最大値を設定する。"""
        self.maximum = value


class _FakeShader:
    """``QgsRasterShader`` の代わり。"""

    def __init__(self, function: _FakeShaderFunction) -> None:
        """色の段階の関数を持たせる。

        Args:
            function: 色の段階の関数。
        """
        self.function = function

    def rasterShaderFunction(self) -> _FakeShaderFunction:  # QGIS の API 名に合わせる
        """色の段階の関数を返す。"""
        return self.function


class _FakeRenderer:
    """``QgsSingleBandPseudoColorRenderer`` の代わり。"""

    def __init__(self, function: _FakeShaderFunction) -> None:
        """色の段階の関数を包んだシェーダを持たせ、分類の最小値・最大値は未設定にする。

        Args:
            function: シェーダに持たせる色の段階の関数。
        """
        self._shader = _FakeShader(function)
        self.classification_min: float | None = None
        self.classification_max: float | None = None

    def shader(self) -> _FakeShader:
        """シェーダを返す。"""
        return self._shader

    def setClassificationMin(self, value: float) -> None:  # QGIS の API 名に合わせる
        """分類の最小値を設定する。"""
        self.classification_min = value

    def setClassificationMax(self, value: float) -> None:  # QGIS の API 名に合わせる
        """分類の最大値を設定する。"""
        self.classification_max = value


class _FakeRasterLayer:
    """``QgsRasterLayer`` の代わり（レンダラだけを持つ）。"""

    def __init__(self, renderer: _FakeRenderer) -> None:
        """レンダラを持たせる。

        Args:
            renderer: レイヤのレンダラ。
        """
        self._renderer = renderer

    def renderer(self) -> _FakeRenderer:
        """レンダラを返す。"""
        return self._renderer


STYLE_COLORS = ["#2166ac", "#67a9cf", "#d1e5f0", "#fddbc7", "#ef8a62", "#d6604d", "#b2182b"]


def _style_layer() -> tuple[_FakeRasterLayer, _FakeShaderFunction, _FakeRenderer]:
    """スタイル（20〜50 °C の 7 段）を読み込んだ状態のレイヤを作る。"""
    items = [
        _FakeItem(20 + 5 * k, color, f"{20 + 5 * k}°C") for k, color in enumerate(STYLE_COLORS)
    ]
    function = _FakeShaderFunction(items)
    renderer = _FakeRenderer(function)
    return _FakeRasterLayer(renderer), function, renderer


class TestRestretchColorRamp:
    """色の段階の割り当て直しを検証する。"""

    def test_keeps_colors_and_replaces_values_and_labels(self) -> None:
        """配色はスタイルのまま、段の値・凡例の表記・最小値と最大値を置き換える。"""
        layer, function, renderer = _style_layer()
        stops = [16, 19, 22, 25, 28, 31, 34]
        target.restretch_color_ramp(layer, stops, _FakeItem)
        assert [item.color for item in function.items] == STYLE_COLORS
        assert [item.value for item in function.items] == stops
        assert [item.label for item in function.items] == [f"{value}°C" for value in stops]
        assert (function.minimum, function.maximum) == (16, 34)
        assert (renderer.classification_min, renderer.classification_max) == (16, 34)

    def test_rejects_different_number_of_stops(self) -> None:
        """段の数がスタイルと違う場合は、配色がずれるため止める。"""
        layer, function, _ = _style_layer()
        with pytest.raises(ValueError, match="段の数"):
            target.restretch_color_ramp(layer, [20, 30, 40], _FakeItem)
        assert [item.value for item in function.items] == [20, 25, 30, 35, 40, 45, 50]


class TestFiniteMeanStd:
    """有効な画素の平均と標準偏差の求め方を検証する。"""

    def test_ignores_nan_pixels(self) -> None:
        """NaN の画素（GEE の出力の無効な画素）は除いて求める。"""
        nan = float("nan")
        mean, std = target.finite_mean_std([[20.0, nan], [30.0, nan]])
        assert mean == pytest.approx(25.0)
        assert std == pytest.approx(5.0)

    def test_ignores_nodata_value(self) -> None:
        """バンドの無効値の画素も除く。"""
        mean, std = target.finite_mean_std([20.0, -9999.0, 30.0], nodata=-9999.0)
        assert (mean, std) == (pytest.approx(25.0), pytest.approx(5.0))

    def test_rejects_no_valid_pixels(self) -> None:
        """有効な画素が無い場合は止める。"""
        with pytest.raises(ValueError, match="有効な画素"):
            target.finite_mean_std([float("nan"), float("nan")])
