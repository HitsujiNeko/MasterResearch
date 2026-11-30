"""src/common/staged_output.py のテスト。"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.common.staged_output import replace_file, staging_path


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("roads.gpkg", "roads.tmp.gpkg"),
        ("dem_metadata.json", "dem_metadata.tmp.json"),
        ("copernicus_glo30_hanoi_dem.tif", "copernicus_glo30_hanoi_dem.tmp.tif"),
    ],
)
def test_staging_path_keeps_directory_and_suffix(tmp_path: Path, name: str, expected: str) -> None:
    """一時ファイルは出力先と同じディレクトリに置き、拡張子を残す。"""
    output_path = tmp_path / "sub" / name

    assert staging_path(output_path) == tmp_path / "sub" / expected


def test_replace_file_swaps_content(tmp_path: Path) -> None:
    """置き換えると出力先が新しい中身になり、一時ファイルは無くなる。"""
    output_path = tmp_path / "output.json"
    output_path.write_text("old", encoding="utf-8")
    temp_path = staging_path(output_path)
    temp_path.write_text("new", encoding="utf-8")

    replace_file(temp_path, output_path)

    assert output_path.read_text(encoding="utf-8") == "new"
    assert not temp_path.exists()


def test_replace_file_creates_output_when_absent(tmp_path: Path) -> None:
    """出力先が無いときは、一時ファイルがそのまま出力先になる。"""
    output_path = tmp_path / "output.tif"
    temp_path = staging_path(output_path)
    temp_path.write_bytes(b"new")

    replace_file(temp_path, output_path)

    assert output_path.read_bytes() == b"new"
    assert not temp_path.exists()


def test_replace_file_wraps_failure_and_keeps_both_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """置き換えに失敗したら日本語の OSError に包み、既存の出力と一時ファイルを残す。

    Windows で出力先を QGIS などが開いたままだと起きる状況を模す。
    """
    output_path = tmp_path / "output.tif"
    output_path.write_bytes(b"old")
    temp_path = staging_path(output_path)
    temp_path.write_bytes(b"new")

    def failing_replace(self: Path, target: object) -> None:
        """他のプロセスがファイルを開いている状況を模す。"""
        raise PermissionError("使用中のファイルにアクセスできません")

    monkeypatch.setattr(Path, "replace", failing_replace)

    with pytest.raises(OSError, match="他のアプリケーションで開かれていないか") as error_info:
        replace_file(temp_path, output_path)

    assert isinstance(error_info.value.__cause__, PermissionError)
    assert str(temp_path) in str(error_info.value)
    assert output_path.read_bytes() == b"old"
    assert temp_path.read_bytes() == b"new"
