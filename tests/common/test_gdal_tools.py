"""gdal_tools.py（QGIS/OSGeo4W同梱GDALツール探索）のテスト。"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any

import pytest

from src.common import gdal_tools
from src.common.gdal_tools import (
    find_gdal_toolset,
    find_qgis_roots,
    get_ogr2ogr_path,
    get_ogrinfo_path,
    has_dgnv8_support,
    parse_qgis_version,
)


def _create_qgis_install(root: Path, folder_name: str, *, with_gdal_data: bool = True) -> Path:
    """テスト用にQGISスタンドアロンインストールのディレクトリ構造を作成する。"""
    install_dir = root / folder_name
    (install_dir / "bin").mkdir(parents=True)
    (install_dir / "bin" / "ogr2ogr.exe").write_text("dummy", encoding="utf-8")
    (install_dir / "bin" / "ogrinfo.exe").write_text("dummy", encoding="utf-8")
    if with_gdal_data:
        (install_dir / "apps" / "gdal" / "share" / "gdal").mkdir(parents=True)
    return install_dir


def _create_osgeo4w_install(root: Path, *, gdal_data: str = "apps/gdal/share/gdal") -> Path:
    """テスト用にOSGeo4Wインストールのディレクトリ構造を作成する。"""
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "ogr2ogr.exe").write_text("dummy", encoding="utf-8")
    (root / "bin" / "ogrinfo.exe").write_text("dummy", encoding="utf-8")
    (root / gdal_data).mkdir(parents=True)
    return root


@pytest.mark.parametrize(
    ("folder_name", "expected"),
    [
        ("QGIS 3.40.11", (3, 40, 11)),
        ("QGIS 3.40", (3, 40)),
        ("QGIS 3.9.2", (3, 9, 2)),
        ("QGIS 3.10.0", (3, 10, 0)),
        ("OSGeo4W", None),
        ("QGIS", None),
    ],
)
def test_parse_qgis_version(folder_name: str, expected: tuple[int, ...] | None) -> None:
    """QGISフォルダ名からバージョン番号を数値タプルとして抽出する。"""
    assert parse_qgis_version(folder_name) == expected


def test_parse_qgis_version_compares_numerically_not_lexically() -> None:
    """ "3.9" と "3.10" を文字列比較ではなく数値比較で正しく判定する。"""
    version_3_9 = parse_qgis_version("QGIS 3.9.0")
    version_3_10 = parse_qgis_version("QGIS 3.10.0")

    assert version_3_9 is not None
    assert version_3_10 is not None
    assert version_3_9 < version_3_10


def test_find_qgis_roots_selects_versions_at_or_above_minimum(tmp_path: Path) -> None:
    """min_version以上のQGISインストールのみをバージョン降順で返す。"""
    _create_qgis_install(tmp_path, "QGIS 3.34.11")
    newer = _create_qgis_install(tmp_path, "QGIS 3.42.0")
    older_match = _create_qgis_install(tmp_path, "QGIS 3.40.11")

    roots = find_qgis_roots(min_version=(3, 40), program_files_dir=tmp_path)

    assert roots == [newer, older_match]


def test_find_qgis_roots_returns_empty_list_when_no_version_matches(tmp_path: Path) -> None:
    """条件を満たすQGISインストールがない場合は空リストを返す。"""
    _create_qgis_install(tmp_path, "QGIS 3.34.11")

    roots = find_qgis_roots(min_version=(3, 40), program_files_dir=tmp_path)

    assert roots == []


def test_find_qgis_roots_returns_empty_list_when_program_files_dir_missing(
    tmp_path: Path,
) -> None:
    """探索基点のディレクトリが存在しない場合は空リストを返す。"""
    missing_dir = tmp_path / "does_not_exist"

    roots = find_qgis_roots(program_files_dir=missing_dir)

    assert roots == []


def test_find_gdal_toolset_prefers_newest_qgis_when_multiple_versions_exist(
    tmp_path: Path,
) -> None:
    """複数のQGIS 3.40以上が共存する場合、最新バージョンの3点セットを採用する。"""
    _create_qgis_install(tmp_path, "QGIS 3.40.11")
    newest = _create_qgis_install(tmp_path, "QGIS 3.42.0")

    ogr2ogr_path, ogrinfo_path, gdal_data_path = find_gdal_toolset(
        program_files_dir=tmp_path, osgeo4w_roots=()
    )

    assert ogr2ogr_path == newest / "bin" / "ogr2ogr.exe"
    assert ogrinfo_path == newest / "bin" / "ogrinfo.exe"
    assert gdal_data_path == newest / "apps" / "gdal" / "share" / "gdal"


def test_find_gdal_toolset_falls_back_to_osgeo4w_when_qgis_version_too_old(
    tmp_path: Path,
) -> None:
    """QGISが3.40未満のみの場合はOSGeo4Wにフォールバックする。"""
    _create_qgis_install(tmp_path, "QGIS 3.34.11")
    osgeo4w_root = _create_osgeo4w_install(tmp_path / "OSGeo4W")

    ogr2ogr_path, ogrinfo_path, gdal_data_path = find_gdal_toolset(
        program_files_dir=tmp_path, osgeo4w_roots=(osgeo4w_root,)
    )

    assert ogr2ogr_path == osgeo4w_root / "bin" / "ogr2ogr.exe"
    assert ogrinfo_path == osgeo4w_root / "bin" / "ogrinfo.exe"
    assert gdal_data_path == osgeo4w_root / "apps" / "gdal" / "share" / "gdal"


def test_find_gdal_toolset_accepts_osgeo4w_legacy_gdal_data_layout(tmp_path: Path) -> None:
    """GDAL_DATAが "share/gdal" にある旧構成のOSGeo4Wも採用する。"""
    osgeo4w_root = _create_osgeo4w_install(tmp_path / "OSGeo4W", gdal_data="share/gdal")

    _, _, gdal_data_path = find_gdal_toolset(
        program_files_dir=tmp_path, osgeo4w_roots=(osgeo4w_root,)
    )

    assert gdal_data_path == osgeo4w_root / "share" / "gdal"


def test_find_gdal_toolset_prefers_current_osgeo4w_gdal_data_layout(tmp_path: Path) -> None:
    """GDAL_DATAの候補が両方ある場合は、現行構成の "apps/gdal/share/gdal" を採用する。"""
    osgeo4w_root = _create_osgeo4w_install(tmp_path / "OSGeo4W")
    (osgeo4w_root / "share" / "gdal").mkdir(parents=True)

    _, _, gdal_data_path = find_gdal_toolset(
        program_files_dir=tmp_path, osgeo4w_roots=(osgeo4w_root,)
    )

    assert gdal_data_path == osgeo4w_root / "apps" / "gdal" / "share" / "gdal"


def test_find_gdal_toolset_skips_qgis_install_missing_gdal_data(tmp_path: Path) -> None:
    """3点セットが揃わないQGISインストールは候補から除外し、次点に進む。"""
    _create_qgis_install(tmp_path, "QGIS 3.42.0", with_gdal_data=False)
    osgeo4w_root = _create_osgeo4w_install(tmp_path / "OSGeo4W")

    ogr2ogr_path, _, _ = find_gdal_toolset(
        program_files_dir=tmp_path, osgeo4w_roots=(osgeo4w_root,)
    )

    assert ogr2ogr_path == osgeo4w_root / "bin" / "ogr2ogr.exe"


def test_find_gdal_toolset_raises_clear_error_when_nothing_matches(tmp_path: Path) -> None:
    """該当バージョンのQGISもOSGeo4Wも見つからない場合、分かりやすいエラーを送出する。"""
    _create_qgis_install(tmp_path, "QGIS 3.34.11")

    with pytest.raises(FileNotFoundError, match="ogr2ogr/ogrinfo/GDAL_DATA"):
        find_gdal_toolset(program_files_dir=tmp_path, osgeo4w_roots=())


def _completed(stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess:
    """成功した `subprocess.run` の戻り値を作る。"""
    return subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr=stderr)


class TestGetOgrinfoPath:
    """get_ogrinfo_path のテスト。"""

    def test_uses_sibling_ogrinfo_exe_when_present(self, tmp_path: Path) -> None:
        """ogr2ogr.exe と同じ場所に ogrinfo.exe があれば、それを使う。"""
        (tmp_path / "ogrinfo.exe").write_bytes(b"")

        result = get_ogrinfo_path(str(tmp_path / "ogr2ogr.exe"))

        assert result == str(tmp_path / "ogrinfo.exe")

    def test_falls_back_to_name_replacement_without_sibling(self, tmp_path: Path) -> None:
        """同じ場所に ogrinfo.exe が無ければ、パスの ogr2ogr を ogrinfo に置き換える。"""
        result = get_ogrinfo_path(str(tmp_path / "ogr2ogr.exe"))

        assert result == str(tmp_path / "ogrinfo.exe")

    def test_bare_command_name_maps_to_ogrinfo(self) -> None:
        """パスの無いコマンド名 ogr2ogr には ogrinfo を対応させる。"""
        assert get_ogrinfo_path("ogr2ogr") == "ogrinfo"


class TestHasDgnv8Support:
    """has_dgnv8_support のテスト。"""

    def test_true_when_formats_list_dgnv8(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """ogrinfo --formats の出力に DGNv8 があれば True を返す。"""
        monkeypatch.setattr(
            gdal_tools.subprocess, "run", lambda *args, **kwargs: _completed("  DGNV8 -vector-")
        )

        assert has_dgnv8_support("ogrinfo") is True

    def test_false_when_formats_lack_dgnv8(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """出力に DGNv8 が無ければ False を返す。"""
        monkeypatch.setattr(
            gdal_tools.subprocess, "run", lambda *args, **kwargs: _completed("  DGN -vector-")
        )

        assert has_dgnv8_support("ogrinfo") is False

    def test_false_when_ogrinfo_fails(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """ogrinfo を実行できなければ、理由を警告して False を返す。"""

        def failing(*args: Any, **kwargs: Any) -> None:
            """実行ファイルが無いときの例外を送出する。"""
            raise FileNotFoundError("ogrinfo")

        monkeypatch.setattr(gdal_tools.subprocess, "run", failing)

        with caplog.at_level(logging.WARNING, logger=gdal_tools.__name__):
            assert has_dgnv8_support("ogrinfo") is False

        assert "DGNv8 非対応とみなします（ogrinfo）" in caplog.text

    def test_reads_output_without_decode_failure(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """変換できない文字は置き換えて読む（出力が None にならないようにする）。"""
        seen: list[str | None] = []

        def recording(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess:
            """errors の指定を記録して、空の出力を返す。"""
            seen.append(kwargs.get("errors"))
            return _completed("", "")

        monkeypatch.setattr(gdal_tools.subprocess, "run", recording)
        has_dgnv8_support("ogrinfo")

        assert seen == ["replace"]

    def test_unexpected_error_is_not_swallowed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """コマンドの実行以外の例外は、握りつぶさずに送出する。"""

        def failing(*args: Any, **kwargs: Any) -> None:
            """想定していない例外を送出する。"""
            raise RuntimeError("想定外")

        monkeypatch.setattr(gdal_tools.subprocess, "run", failing)

        with pytest.raises(RuntimeError, match="想定外"):
            has_dgnv8_support("ogrinfo")


class TestGetOgr2ogrPath:
    """get_ogr2ogr_path のテスト。"""

    # 共通探索で見つかったことにする ogr2ogr のパス
    COMMON = str(Path("qgis") / "ogr2ogr.exe")

    @staticmethod
    def _patch_tools(
        monkeypatch: pytest.MonkeyPatch,
        common_path: str | None,
        runnable: set[str],
        dgnv8_capable: set[str],
    ) -> None:
        """ツールの探索・実行・DGNv8 判定を差し替える。

        Args:
            monkeypatch: 差し替え用のフィクスチャ。
            common_path: 共通探索で見つかる ogr2ogr のパス。None なら見つからない。
            runnable: `--version` が成功する ogr2ogr のパス。
            dgnv8_capable: DGNv8 に対応する ogrinfo のパス。
        """

        def fake_find() -> tuple[Path, Path, Path]:
            """共通探索の結果を返す。"""
            if common_path is None:
                raise FileNotFoundError("QGIS が見つかりません")
            return Path(common_path), Path("ogrinfo.exe"), Path("gdal_data")

        def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
            """登録した実行ファイルだけ成功させる。"""
            if command[0] not in runnable:
                raise FileNotFoundError(command[0])
            return _completed("GDAL 3.10.0")

        monkeypatch.setattr(gdal_tools, "find_gdal_toolset", fake_find)
        monkeypatch.setattr(gdal_tools.subprocess, "run", fake_run)
        monkeypatch.setattr(gdal_tools, "get_ogrinfo_path", lambda path: f"{path}:ogrinfo")
        monkeypatch.setattr(gdal_tools, "has_dgnv8_support", lambda path: path in dgnv8_capable)

    def test_prefers_common_toolset_with_dgnv8(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """共通探索で見つかった ogr2ogr が DGNv8 に対応していれば、それを使う。"""
        self._patch_tools(
            monkeypatch, self.COMMON, {self.COMMON, "ogr2ogr"}, {f"{self.COMMON}:ogrinfo"}
        )

        assert get_ogr2ogr_path(require_dgnv8=True) == self.COMMON

    def test_falls_back_to_path_when_common_lacks_dgnv8(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """共通探索の ogr2ogr が DGNv8 非対応なら、パス上の ogr2ogr を使う。"""
        self._patch_tools(monkeypatch, self.COMMON, {self.COMMON, "ogr2ogr"}, {"ogr2ogr:ogrinfo"})

        assert get_ogr2ogr_path(require_dgnv8=True) == "ogr2ogr"

    def test_accepts_tool_without_dgnv8_when_not_required(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """DGNv8 を必須としなければ、非対応の共通版でも使う。"""
        self._patch_tools(monkeypatch, self.COMMON, {self.COMMON, "ogr2ogr"}, set())

        assert get_ogr2ogr_path(require_dgnv8=False) == self.COMMON

    def test_falls_back_to_path_when_common_is_missing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """共通探索で見つからなければ、パス上の ogr2ogr を使う。"""
        self._patch_tools(monkeypatch, None, {"ogr2ogr"}, set())

        assert get_ogr2ogr_path(require_dgnv8=False) == "ogr2ogr"

    def test_exits_when_no_dgnv8_tool(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """DGNv8 対応の ogr2ogr が無ければ、その旨を示して終了する。"""
        self._patch_tools(monkeypatch, None, {"ogr2ogr"}, set())

        with pytest.raises(SystemExit, match="DGNv8"):
            get_ogr2ogr_path(require_dgnv8=True)

    def test_reads_candidate_output_without_decode_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """候補の確認では、どの呼び出しも変換できない文字を置き換えて読む。"""
        self._patch_tools(monkeypatch, self.COMMON, {"ogr2ogr"}, set())
        fake_run = gdal_tools.subprocess.run
        seen: list[str | None] = []

        def recording(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess:
            """errors の指定を記録して、元の偽の実行へ渡す。"""
            seen.append(kwargs.get("errors"))
            return fake_run(*args, **kwargs)

        monkeypatch.setattr(gdal_tools.subprocess, "run", recording)
        get_ogr2ogr_path(require_dgnv8=False)

        assert seen and set(seen) == {"replace"}

    @pytest.mark.parametrize(("common_path", "candidate_count"), [(None, 1), (COMMON, 2)])
    def test_exits_when_no_tool_runs(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        common_path: str | None,
        candidate_count: int,
    ) -> None:
        """どの ogr2ogr も動かなければ、候補ごとの理由を警告して終了する。"""
        self._patch_tools(monkeypatch, common_path, set(), set())

        with (
            caplog.at_level(logging.WARNING, logger=gdal_tools.__name__),
            pytest.raises(SystemExit, match="GDALのインストール確認"),
        ):
            get_ogr2ogr_path(require_dgnv8=False)

        assert "候補を実行できないため使いません（ogr2ogr）" in caplog.text
        assert caplog.text.count("候補を実行できないため使いません") == candidate_count
