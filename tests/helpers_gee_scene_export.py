"""`gee_scene_export` と元のスクリプトのテストで共有する補助。"""

from __future__ import annotations

from src.common import gee_scene_export

NATIVE_TRANSFORM = [30.0, 0.0, 528885.0, 0.0, -30.0, 2373615.0]


NATIVE_GRID = gee_scene_export.NativeGrid(crs="EPSG:32648", transform=tuple(NATIVE_TRANSFORM))
