"""src/analysis/building_sensitivity_helpers.py（建物の感度分析の共有関数）のテスト。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import shapely

import src.analysis.building_sensitivity_helpers as helpers
from src.common.config import PROJECT_ROOT


def test_to_absolute_resolves_relative_paths_from_project_root(tmp_path: Path) -> None:
    """相対パスはプロジェクトルート基準にし、絶対パスはそのまま返す。"""
    assert helpers.to_absolute(Path("data/output")) == PROJECT_ROOT / "data/output"
    assert helpers.to_absolute(tmp_path) == tmp_path


def test_extract_polygons_splits_nested_collections() -> None:
    """修復で GeometryCollection の中にマルチポリゴンが入っても、その面を失わない。"""
    # 蝶ネクタイの末尾に線のひげが付いた自己交差ポリゴン。修復すると
    # GeometryCollection(MultiPolygon, LineString) になる
    spiked_bowtie = shapely.Polygon([(0, 0), (10, 10), (10, 0), (0, 10), (0, 0), (-2, 0), (0, 0)])
    repaired = shapely.make_valid(spiked_bowtie)
    assert repaired.geom_type == "GeometryCollection"
    assert "MultiPolygon" in [part.geom_type for part in shapely.get_parts(repaired)]

    polygons = helpers.extract_polygons(np.array([spiked_bowtie], dtype=object))

    assert len(polygons) == 2
    assert set(shapely.get_type_id(polygons)) == {shapely.GeometryType.POLYGON}
    assert shapely.area(polygons).sum() == pytest.approx(50.0)


def test_summarize_feature_group_share_matches_hand_calculation() -> None:
    """建物の変数の寄与・順位と、全変数の合計に占める割合を求める。"""
    summary = helpers.summarize_feature_group_share(
        {"NDVI": 2.0, "BUILD_COV": 1.0, "BUILD_DEN": 1.0, "ELEV": 0.0}
    )

    assert summary["total"] == pytest.approx(4.0)
    assert summary["group_share"] == pytest.approx(0.5)
    assert summary["features"]["BUILD_COV"] == {"value": 1.0, "rank": 2, "share": 0.25}
    assert summary["features"]["BUILD_DEN"]["rank"] == 3


def test_summarize_feature_group_share_rejects_missing_group() -> None:
    """接頭辞に当たる変数が無いときはエラーにする。"""
    with pytest.raises(ValueError, match="BUILD_"):
        helpers.summarize_feature_group_share({"NDVI": 1.0})
