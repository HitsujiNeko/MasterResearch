"""`gee_scene_export` のテスト。"""

from __future__ import annotations

from typing import Any

import pytest

import src.gee.gee_search_satellite_data as search
from src.common import gee_scene_export
from tests.helpers_gee_scene_export import NATIVE_GRID, NATIVE_TRANSFORM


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
    monkeypatch.setattr(gee_scene_export, "cloud_mask", lambda image: f"masked_{image}")
    monkeypatch.setattr(gee_scene_export, "get_matching_toa_image", lambda image, collection: "toa")

    def fake_calculate_lst_smw(image_sr: Any, image_toa: Any, roi: Any, **kwargs: Any) -> str:
        calls.append({"image_sr": image_sr, "image_toa": image_toa, "roi": roi, **kwargs})
        return FakeLstImage()

    monkeypatch.setattr(gee_scene_export, "calculate_lst_smw", fake_calculate_lst_smw)
    return calls


def test_build_lst_image_uses_ndvi_emissivity_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """既定では NDVI 由来の放射率を使う（分析に用いる LST の算出条件を変えない）。"""
    calls = patch_lst_dependencies(monkeypatch)

    image = gee_scene_export.build_lst_image("raw", "toa_collection", "roi", sensor="L9")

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

    gee_scene_export.build_lst_image("raw", "toa_collection", "roi", use_ndvi=False)

    assert calls[0]["use_ndvi"] is False
    assert calls[0]["sensor"] == "L8"


def test_build_lst_image_masks_static_emissivity_by_sr_validity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """EM0 版は、雲マスク後の SR から求めた NDVI の有効画素に全バンドを限る。"""
    patch_lst_dependencies(monkeypatch)

    image = gee_scene_export.build_lst_image("raw", "toa_collection", "roi", use_ndvi=False)

    assert image.operations == ["updateMask(select:NDVI,mask)"]


def test_parse_projection_info_returns_grid() -> None:
    """`projection().getInfo()` の座標系と係数 6 個を取り出す。"""
    grid = gee_scene_export.parse_projection_info(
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
        gee_scene_export.parse_projection_info(projection_info)


def test_validate_same_grid_accepts_identical_grid() -> None:
    """座標系と係数が一致すれば止めない（許容差以内の丸めの差も一致とみなす）。"""
    nearly_same = gee_scene_export.NativeGrid(
        crs="EPSG:32648", transform=(30.0, 0.0, 528885.0 + 1e-9, 0.0, -30.0, 2373615.0)
    )

    gee_scene_export.validate_same_grid(NATIVE_GRID, NATIVE_GRID)
    gee_scene_export.validate_same_grid(NATIVE_GRID, nearly_same)


@pytest.mark.parametrize(
    "toa_grid",
    [
        gee_scene_export.NativeGrid(crs="EPSG:32647", transform=tuple(NATIVE_TRANSFORM)),
        gee_scene_export.NativeGrid(
            crs="EPSG:32648", transform=(30.0, 0.0, 528900.0, 0.0, -30.0, 2373615.0)
        ),
        gee_scene_export.NativeGrid(
            crs="EPSG:32648", transform=(100.0, 0.0, 528885.0, 0.0, -100.0, 2373615.0)
        ),
    ],
)
def test_validate_same_grid_rejects_mismatch(toa_grid: gee_scene_export.NativeGrid) -> None:
    """座標系・原点・画素の大きさのどれかが違えば、格子の不一致として止める。"""
    with pytest.raises(gee_scene_export.GridMismatchError, match="格子が一致しない"):
        gee_scene_export.validate_same_grid(NATIVE_GRID, toa_grid)


def _fake_toa_image(image: Any, collection: Any) -> str:
    """SR に対応する TOA 画像の代わりに固定の名前を返す。"""
    return "toa_image"


def test_resolve_native_grid_uses_sr_and_matching_toa_bands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SR の反射バンドの格子を返し、同じシーンの TOA の熱赤外バンドと照合する。"""
    requested: list[tuple[str, str]] = []
    monkeypatch.setattr(gee_scene_export, "get_matching_toa_image", _fake_toa_image)

    def fake_fetch_band_grid(image: str, band_name: str) -> gee_scene_export.NativeGrid:
        requested.append((image, band_name))
        return NATIVE_GRID

    monkeypatch.setattr(gee_scene_export, "fetch_band_grid", fake_fetch_band_grid)

    grid = gee_scene_export.resolve_native_grid("sr_image", "toa_collection")

    assert grid == NATIVE_GRID
    assert requested == [("sr_image", "SR_B4"), ("toa_image", "B10")]


def test_resolve_native_grid_raises_when_toa_grid_differs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TOA の格子が SR と違えば、格子を返さずに止める。"""
    shifted = gee_scene_export.NativeGrid(
        crs="EPSG:32648", transform=(30.0, 0.0, 528900.0, 0.0, -30.0, 2373615.0)
    )
    monkeypatch.setattr(gee_scene_export, "get_matching_toa_image", _fake_toa_image)
    monkeypatch.setattr(
        gee_scene_export,
        "fetch_band_grid",
        lambda image, band_name: NATIVE_GRID if image == "sr_image" else shifted,
    )

    with pytest.raises(gee_scene_export.GridMismatchError):
        gee_scene_export.resolve_native_grid("sr_image", "toa_collection")


def test_build_export_grid_parameters_keeps_default_grid() -> None:
    """格子を指定しなければ、従来どおり output_epsg・30 m で出力する。"""
    assert gee_scene_export.build_export_grid_parameters(4326, None) == {
        "crs": "EPSG:4326",
        "scale": 30,
    }


def test_build_export_grid_parameters_uses_native_grid_without_scale() -> None:
    """本来の格子では crs と crsTransform を渡し、scale は渡さない（GEE が同時指定を拒むため）。"""
    parameters = gee_scene_export.build_export_grid_parameters(4326, NATIVE_GRID)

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
    export = gee_scene_export.export_lst_to_drive
    if export_name == "indices":
        common["band_names"] = ["NDVI"]
        export = gee_scene_export.export_indices_to_drive

    export(**common)
    export(**common, native_grid=NATIVE_GRID)

    assert calls[0]["crs"] == "EPSG:4326"
    assert calls[0]["scale"] == 30
    assert "crsTransform" not in calls[0]
    assert calls[1]["crs"] == "EPSG:32648"
    assert calls[1]["crsTransform"] == NATIVE_TRANSFORM
    assert "scale" not in calls[1]
    assert all(call["started"] for call in calls)
