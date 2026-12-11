"""都市構造パラメータの計算タスクの組み立てと、計算した列の検査。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from types import ModuleType

import numpy as np
from pyproj import CRS

from src.analysis.urban_params.config import PARAM_SETS, ParamSet
from src.analysis.urban_params.grid import GridSpec
from src.analysis.urban_params.io import (
    LayerResource,
    RasterResource,
    get_layer_resource,
    get_optional_raster_resource,
)
from src.analysis.urban_params.params import (
    buildings,
    elevation,
    lulc,
    mask,
    nightlight,
    population,
    roads,
)
from src.common.geo_metadata import BBox

# ``ParamSet.module_name`` から実体への対応。config.py が直接モジュールを保持すると
# params/* -> io -> config の循環importになるため、解決はここで行う。
PARAM_MODULES = {
    "buildings": buildings,
    "roads": roads,
    "elevation": elevation,
    "population": population,
    "nightlight": nightlight,
    "lulc": lulc,
    "mask": mask,
}


@dataclass(frozen=True)
class ParamTask:
    """1テーブル分の算出タスク。

    ``params/*.py`` の ``compute()`` はモジュールごとにシグネチャが異なる
    （衛星指標は ``bbox_analysis`` を取らずラスタ辞書を受け取る）。呼び出し側で
    分岐を持たずに済むよう、ここで ``(bbox, grid_spec) -> 列辞書`` の形へ揃える。

    Attributes:
        table_name: 出力するテーブル名（ファイル名・レイヤ名の双方に使う）。
        compute: 解析BBoxとグリッド仕様から列辞書を返す関数。
        expected_columns: 期待する出力列。実際の戻り値と突き合わせて検証する。
    """

    table_name: str
    compute: Callable[[BBox, GridSpec], dict[str, np.ndarray]]
    expected_columns: tuple[str, ...]


def resolve_param_resource(
    city_cfg: dict[str, object],
    param_set: ParamSet,
    analysis_crs: CRS,
) -> LayerResource | RasterResource:
    """パラメータセットの入力を解決する。

    Args:
        city_cfg: ``CITY_CONFIG`` の対象都市エントリ。
        param_set: 解決するパラメータセットの定義。
        analysis_crs: 解析用CRS。

    Returns:
        解決済みの入力（ベクタレイヤまたはラスタ）。

    Raises:
        ValueError: ``input_kind`` が未知の場合、または設定にキーが無い場合。
        FileNotFoundError: 入力ファイルが存在しない場合。
    """
    if param_set.input_kind == "layer":
        return get_layer_resource(city_cfg, param_set.input_key, analysis_crs)
    if param_set.input_kind == "raster":
        resource = get_optional_raster_resource(city_cfg, param_set.input_key)
        if resource is None:  # pragma: no cover - input_key が None の場合のみ
            raise ValueError(f"ラスタ入力を解決できません: {param_set.input_key}")
        return resource
    raise ValueError(f"未知の入力種別です: {param_set.input_kind}")


def validate_param_resource(module: ModuleType, resource: LayerResource | RasterResource) -> None:
    """算出モジュールが入力固有の検証を持つ場合に、それを実行する。

    **入力解決と同じ段階で呼ぶ。** バンド番号の取り違えのような設定の誤りは、算出を
    始める前に、他の入力検証とまとめて報告されるべきである。``compute()`` の中で
    確かめるとスケールごとの進捗出力に紛れるうえ、同じファイルをスケールの数だけ
    開き直すことになる。

    検証を持つかどうかはモジュール側の任意とする。すべての算出モジュールに空の
    ``validate_resource()`` を置かせると、検証が要るモジュールと要らないモジュールの
    区別が付かなくなるためである。

    Args:
        module: ``PARAM_MODULES`` が保持する算出モジュール。
        resource: ``resolve_param_resource()`` が解決した入力。
    """
    validator = getattr(module, "validate_resource", None)
    if validator is not None:
        validator(resource)


def apply_column_suffix(columns: dict[str, np.ndarray], suffix: str) -> dict[str, np.ndarray]:
    """算出結果の列名へ、データソース由来の接尾辞を付ける。

    **付与をここで一手に引き受けるのは、算出モジュールを入力データセットから独立に
    保つためである。** ``params/population.py`` は「密度ラスタを集約して人/haにする」
    以上のことを知らずに済み、WorldPopとLandScanのどちらを処理しているかで分岐しない。

    接尾辞は ``config.PARAM_SETS`` の宣言（``column_suffix``）に基づく明示的なもので
    あり、``build_dataset.py`` の ``join_tables()`` が拒否する「衝突時の暗黙リネーム」
    とは別物である。付与後の列名は ``ParamSet.columns`` として宣言され、
    ``validate_computed_columns()`` が突き合わせる。

    Args:
        columns: 算出モジュールが返した列名から配列への辞書。
        suffix: 付ける接尾辞。空文字列の場合は何もしない。

    Returns:
        接尾辞を付けた列名の辞書（``suffix`` が空なら引数をそのまま返す）。
    """
    if not suffix:
        return columns
    return {f"{name}_{suffix}": values for name, values in columns.items()}


def build_param_tasks(
    param_names: list[str],
    city_cfg: dict[str, object],
    analysis_crs: CRS,
) -> list[ParamTask]:
    """パラメータセット名の一覧から算出タスクを組み立てる。

    **入力の解決はすべてのタスク分をまとめて先に行う。** 1つ目の出力を書き終えてから
    2つ目の入力が見つからずに失敗すると、中途半端な出力が残るためである。バンド番号の
    取り違えのような入力固有の検証（``validate_param_resource()``）も同じ理由でここに
    置き、算出を始める前にまとめて報告する。

    Args:
        param_names: 算出するパラメータセット名の一覧。
        city_cfg: ``CITY_CONFIG`` の対象都市エントリ。
        analysis_crs: 解析用CRS。

    Returns:
        算出タスクの一覧（``param_names`` と同じ順序）。
    """
    tasks: list[ParamTask] = []
    for table_name in param_names:
        param_set = PARAM_SETS[table_name]
        module = PARAM_MODULES[param_set.module_name]
        resource = resolve_param_resource(city_cfg, param_set, analysis_crs)
        validate_param_resource(module, resource)

        def compute(
            bbox_analysis: BBox,
            grid_spec: GridSpec,
            _module: ModuleType = module,
            _resource: LayerResource | RasterResource = resource,
            _suffix: str = param_set.column_suffix,
        ) -> dict[str, np.ndarray]:
            """標準シグネチャの ``compute()`` を呼び、宣言された接尾辞を付ける。"""
            return apply_column_suffix(
                _module.compute(_resource, bbox_analysis, grid_spec), _suffix
            )

        tasks.append(ParamTask(table_name, compute, param_set.columns))
    return tasks


def validate_computed_columns(task: ParamTask, columns: dict[str, np.ndarray]) -> None:
    """``compute()`` の戻り値が期待した列と一致するかを検証する。

    同じ列名を持つべき別ソース版（``build_gba`` と ``build_dc`` など）が食い違うと、
    感度分析で結合先を差し替えたときに列が揃わない。算出モジュール側の列名変更を
    出力前に検知するための確認である。

    Args:
        task: 検証対象のタスク。
        columns: ``compute()`` が返した列辞書。

    Raises:
        ValueError: 列の集合が期待と一致しない場合。
    """
    actual = set(columns)
    expected = set(task.expected_columns)
    if actual != expected:
        raise ValueError(
            f"{task.table_name} の出力列が期待と一致しません"
            f"（不足: {sorted(expected - actual)} / 余分: {sorted(actual - expected)}）。"
            " 算出モジュールの列名と config.py の PARAM_SETS を確認してください。"
        )
