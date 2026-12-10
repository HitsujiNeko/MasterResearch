"""取得サマリーのJSON保存処理と来歴メタデータの生成。

複数のデータ取得スクリプトで重複していた、サマリー辞書を
日本語を含むUTF-8のJSONとして保存する処理を集約する。

あわせて、結果JSONへ付与する来歴メタデータ（どのコード・どの環境・どの入力から
生成されたか）を組み立てる関数を提供する。来歴は `provenance` キーとして
既存のサマリー辞書へ追加する想定で、既存キーのスキーマは変更しない。

途中結果を再利用してよいかの判定に使う、コードの内容ダイジェストの算出も扱う。
"""

from __future__ import annotations

import hashlib
import json
import logging
import platform
import subprocess
import sys
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

from src.common.config import PROJECT_ROOT
from src.common.paths import to_project_relative_string

logger = logging.getLogger(__name__)

# 来歴に版を記録する主要ライブラリ（importlib.metadata の配布パッケージ名）
DEFAULT_PROVENANCE_PACKAGES: tuple[str, ...] = (
    "numpy",
    "pandas",
    "scikit-learn",
    "shap",
    "geopandas",
    "rasterio",
    "shapely",
    "pyproj",
    "pyogrio",
)

# ハッシュ計算時の読み込み単位（大容量のGeoPackage・GeoTIFFでもメモリを圧迫しないため）
_HASH_CHUNK_SIZE = 1024 * 1024

# git コマンドの待ち時間の上限（秒）
_GIT_TIMEOUT_SEC = 10

# 未コミット変更の判定対象（コードのみ）。追跡中の結果JSONの更新や作業用の
# 未追跡ディレクトリでは dirty にしないため、ソースコードのディレクトリに限定する
_GIT_DIRTY_PATHSPEC = "src"

# 生成スクリプトに加えて、来歴にファイルハッシュを記録し陳腐化検出でも監視するコードのパス
# （分析スクリプトが共通して import する処理。canonical_grid は Spatial CV のブロック分割を
# 決め、評価指標に直接影響する）。リポジトリルート基準の `/` 区切りで書く
CODE_WATCH_PATHS: tuple[str, ...] = (
    "src/common",
    "src/analysis/urban_params/canonical_grid.py",
)


def save_summary(summary: dict[str, Any], summary_path: Path) -> None:
    """サマリー辞書をJSONファイルとして保存する。

    `NaN` / `Infinity` は JSON の標準（RFC 8259）に無く、他言語のパーサで読めない
    ことがある。統計値の計算が破綻したまま気づかず保存されるのを防ぐため、
    書き出し時に検出して例外にする。

    Args:
        summary: 保存内容。
        summary_path: 保存先パス。

    Raises:
        ValueError: `NaN` / `Infinity` が含まれる場合。
    """
    try:
        serialized = json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False)
    except ValueError as exc:
        raise ValueError(
            f"サマリーに NaN / Infinity が含まれるため保存できません（{summary_path.name}）。"
            "統計値の計算条件（要素数・定数系列・ゼロ除算）を確認してください。"
        ) from exc

    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(serialized, encoding="utf-8")


def compute_file_sha256(path: Path) -> str:
    """ファイルのSHA-256ハッシュ（16進文字列）を計算する。

    大容量ファイルでもメモリを圧迫しないよう、一定サイズずつ読み込んで計算する。

    Args:
        path: 対象ファイルのパス。

    Returns:
        SHA-256ハッシュの16進文字列。

    Raises:
        FileNotFoundError: ファイルが存在しない場合。
    """
    if not path.is_file():
        raise FileNotFoundError(f"ハッシュ計算対象のファイルが見つかりません: {path}")

    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(_HASH_CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def compute_code_sha256(content: bytes) -> str:
    """コードの内容のSHA-256ハッシュを、改行を LF にそろえてから計算する。

    `core.autocrlf=true` の Windows では作業ツリーが CRLF、git に保存される内容と
    他の環境の clone は LF になる。生のバイトのままではマシン間でハッシュが一致しないため、
    CRLF を LF に置き換えてから計算する（git が取り込み時に行う変換と同じ向き）。

    Args:
        content: ファイルの内容（バイト列）。

    Returns:
        SHA-256ハッシュの16進文字列。
    """
    return hashlib.sha256(content.replace(b"\r\n", b"\n")).hexdigest()


def script_module_to_path(module_name: str) -> str:
    """生成スクリプトのモジュール名をリポジトリ相対のファイルパスに変換する。

    Args:
        module_name: `provenance.script` の値（例: `src.analysis.analysis_rq3_limited`）。

    Returns:
        ファイルパス（例: `src/analysis/analysis_rq3_limited.py`）。
    """
    return module_name.replace(".", "/") + ".py"


def _run_git(args: list[str], repo_root: Path) -> str | None:
    """git コマンドを実行して標準出力を返す。失敗時は `None` を返す。

    Args:
        args: `git` に続く引数。
        repo_root: コマンドを実行するディレクトリ。

    Returns:
        前後の空白を除いた標準出力。git が無い・リポジトリ外などで失敗した場合は `None`。
    """
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=repo_root,
            capture_output=True,
            text=True,
            # git はパスを UTF-8 で出力するため、実行環境の既定の文字コードに依存させない
            encoding="utf-8",
            timeout=_GIT_TIMEOUT_SEC,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return completed.stdout.strip()


def get_git_state(repo_root: Path = PROJECT_ROOT) -> dict[str, Any]:
    """現在のgitコミットハッシュとコードの未コミット変更の有無を取得する。

    `dirty` が真の場合、記録したコミットだけでは生成時のコードを復元できない。
    判定対象は `src/` 配下（未追跡ファイルを含む）に限り、結果ファイル等の
    コード以外の変更では真にしない。未追跡ファイルの表示は実行者の git 設定
    （`status.showUntrackedFiles`）に左右されないよう明示的に指定する。
    git を利用できない環境では例外にせず、値を `None` として記録する
    （来歴の取得失敗で分析結果の保存が止まるのを避けるため）。

    Args:
        repo_root: gitリポジトリのルート。

    Returns:
        `commit`（コミットハッシュ）と `dirty`（未コミット変更の有無）を持つ辞書。
    """
    commit = _run_git(["rev-parse", "HEAD"], repo_root)
    status = _run_git(
        ["status", "--porcelain", "--untracked-files=normal", "--", _GIT_DIRTY_PATHSPEC],
        repo_root,
    )
    if commit is None or status is None:
        logger.warning("git の状態を取得できなかったため、来歴のコミット情報を空にします。")
        return {"commit": None, "dirty": None}
    return {"commit": commit, "dirty": status != ""}


def describe_code_files(
    watch_paths: Iterable[str], repo_root: Path = PROJECT_ROOT
) -> dict[str, Any] | None:
    """監視するコードのパス配下にある git 追跡ファイルのハッシュの一覧を作る。

    記録したコミットがローカルから消えても生成時のコードと比べられるよう、ファイルごとの
    ハッシュを来歴に残す。陳腐化検出は `HEAD` の木と比べるため、列挙の範囲を git の追跡
    ファイルにそろえる（`src/` 配下に未追跡のコードがある状態は `git.dirty` が真になり、
    別途検出される）。
    作業ツリーから削除された追跡ファイルは、生成に使われていないため一覧に含めない。
    git を利用できない環境では例外にせず `None` を返す（`get_git_state` と同じ理由）。

    Args:
        watch_paths: 監視するパス（リポジトリルート基準の `/` 区切り）。
        repo_root: gitリポジトリのルート。

    Returns:
        `watch_paths`（ハッシュを取った範囲）と `files`（`path`・`sha256` を持つ辞書の
        パス順のリスト）を持つ辞書。git の実行に失敗した場合は `None`。
    """
    paths = list(watch_paths)
    listed = _run_git(["ls-files", "-z", "--", *paths], repo_root)
    if listed is None:
        logger.warning("git の追跡ファイルを取得できなかったため、来歴のコード情報を空にします。")
        return None
    files = []
    for relative_path in sorted(item for item in listed.split("\0") if item):
        file_path = repo_root / relative_path
        if not file_path.is_file():
            continue
        files.append({"path": relative_path, "sha256": compute_code_sha256(file_path.read_bytes())})
    return {"watch_paths": paths, "files": files}


def compute_code_digest(script: str, extra_watch_paths: Iterable[str] = ()) -> str | None:
    """途中結果の再利用判定に使う、来歴と同じ範囲のコードの内容ダイジェストを求める。

    来歴と同じ範囲（生成スクリプト・`CODE_WATCH_PATHS`（`src/common/` 全体を含む）・
    `extra_watch_paths`）の git 追跡ファイルのハッシュ一覧（`describe_code_files`。改行は
    LF にそろえる）から求める。範囲には結果に効かないコードも含むため、それらを変えた
    場合も途中結果は計算し直しになる。コードが変わった後に、変わる前の途中結果を使い
    回さないためである。

    Args:
        script: 実行スクリプトのモジュール名（`build_provenance` の `script` と同じ形）。
        extra_watch_paths: 追加で対象にするコードのパス（リポジトリルート基準の `/` 区切り）。

    Returns:
        SHA-256 の16進文字列。git を利用できない場合は `None`。
    """
    code = describe_code_files(
        [script_module_to_path(script), *CODE_WATCH_PATHS, *extra_watch_paths]
    )
    if code is None:
        return None
    files = json.dumps(code["files"], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(files.encode("utf-8")).hexdigest()


def find_watch_paths_without_files(
    watch_paths: Iterable[str], files: Iterable[dict[str, str]]
) -> list[str]:
    """監視するパスのうち、ハッシュの一覧に該当するファイルが1件も無いものを求める。

    パスはファイルそのもの、またはディレクトリ（配下のファイルが該当）として照合する。

    Args:
        watch_paths: 監視するパス（リポジトリルート基準の `/` 区切り）。
        files: `describe_code_files` の戻り値の `files`。
    Returns:
        該当するファイルが無いパスのリスト（入力順を保持する）。
    """
    tracked = [entry["path"] for entry in files]
    missing = []
    for watch_path in watch_paths:
        prefix = watch_path.rstrip("/") + "/"
        if not any(path == watch_path or path.startswith(prefix) for path in tracked):
            missing.append(watch_path)
    return missing


def get_python_version() -> str:
    """実行中の Python のバージョンを、来歴に記録する表記で返す。

    Returns:
        バージョン文字列（例: `3.11.9`）。
    """
    return sys.version.split()[0]


def get_package_versions(packages: Iterable[str] = DEFAULT_PROVENANCE_PACKAGES) -> dict[str, Any]:
    """指定したライブラリのインストール済みバージョンを取得する。

    Args:
        packages: 配布パッケージ名の並び（例: `scikit-learn`）。

    Returns:
        パッケージ名をキー、バージョン文字列を値とする辞書。
        未インストールのパッケージは `None` とする。
    """
    versions: dict[str, Any] = {}
    for package in packages:
        try:
            versions[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            versions[package] = None
    return versions


def describe_input_files(
    input_paths: Iterable[Path],
    project_root: Path = PROJECT_ROOT,
    known_sha256: Mapping[Path, str] | None = None,
) -> list[dict[str, str]]:
    """入力ファイルのパスとSHA-256ハッシュの一覧を作る。

    パスは結果JSONへ絶対パスを残さないよう、可能ならプロジェクト相対で記録する。

    Args:
        input_paths: 入力ファイルのパスの並び。
        project_root: 相対化の基準ディレクトリ。
        known_sha256: 計算済みのハッシュ（パス → SHA-256）。キーと同じ `Path` の入力は
            計算し直さずにこの値を使う（大容量の入力を読み込んだ時点で求めたハッシュを
            記録し、二重に計算しないため）。キーに無い入力は従来どおり計算する。

    Returns:
        `path` と `sha256` を持つ辞書のリスト（入力順を保持する）。

    Raises:
        FileNotFoundError: 入力ファイルが存在しない場合（計算済みのハッシュがある場合も含む）。
    """
    known = known_sha256 or {}
    records = []
    for path in input_paths:
        if path in known:
            if not path.is_file():
                raise FileNotFoundError(f"ハッシュを記録する入力ファイルが見つかりません: {path}")
            sha256 = known[path]
        else:
            sha256 = compute_file_sha256(path)
        records.append({"path": to_project_relative_string(path, project_root), "sha256": sha256})
    return records


def build_provenance(
    script: str,
    input_paths: Iterable[Path] = (),
    packages: Iterable[str] = DEFAULT_PROVENANCE_PACKAGES,
    repo_root: Path = PROJECT_ROOT,
    executed_at: datetime | None = None,
    extra_watch_paths: Iterable[str] = (),
    known_sha256: Mapping[Path, str] | None = None,
) -> dict[str, Any]:
    """結果JSONへ付与する来歴メタデータを組み立てる。

    記録するのはコード・環境・入力の来歴のみとし、分析の実行パラメータ
    （乱数シード・木の本数など）は各スクリプトのサマリー側で記録する。

    Args:
        script: 実行スクリプトの識別名（例: `src.analysis.diagnose_nodata_dropout`）。
        input_paths: ハッシュを記録する入力ファイルのパス。
        packages: バージョンを記録するライブラリの配布パッケージ名。
        repo_root: gitリポジトリのルート（入力パスの相対化の基準も兼ねる）。
        executed_at: 実行日時（タイムゾーン付き）。`None` の場合は来歴を生成した
            現在時刻（UTC）を使う。
        extra_watch_paths: 生成スクリプトと `CODE_WATCH_PATHS` に加えて監視するコードの
            パス（リポジトリルート基準の `/` 区切り）。結果が `src/common/` の外にある
            別のスクリプトの定義に依存する場合に渡す。陳腐化チェックは記録された
            `code.watch_paths` をすべて監視するため、ここに渡したパスの変更も検出される。
            git の追跡ファイルが1件も無いパス（打ち間違い等）は、変更を検出できないため
            警告する（来歴の取得で結果の保存を止めないよう、例外にはしない）。
        known_sha256: 入力ファイルの計算済みのハッシュ（`describe_input_files` に渡す）。

    Returns:
        `script`・`executed_at`・`python_version`・`platform`・`git`・`code`・`packages`・
        `inputs` を持つ辞書。`code` は生成スクリプト・`CODE_WATCH_PATHS`・
        `extra_watch_paths` 配下の追跡ファイルのハッシュ（`describe_code_files` の戻り値）。

    Raises:
        ValueError: `executed_at` がタイムゾーンを持たない場合。
    """
    if executed_at is None:
        timestamp = datetime.now(UTC)
    elif executed_at.tzinfo is None:
        # タイムゾーン無しの日時はUTCか現地時刻か判別できないため受け付けない
        raise ValueError("executed_at にはタイムゾーン付きの日時を指定してください。")
    else:
        timestamp = executed_at.astimezone(UTC)
    extra_paths = list(extra_watch_paths)
    # 重複は除く（記録する `code.watch_paths` を読みやすく保つため）
    watch_paths = list(
        dict.fromkeys([script_module_to_path(script), *CODE_WATCH_PATHS, *extra_paths])
    )
    code = describe_code_files(watch_paths, repo_root)
    if code is not None:
        missing = find_watch_paths_without_files(extra_paths, code["files"])
        if missing:
            logger.warning(
                "追加の監視パスに git の追跡ファイルが無いため、変更を検出できません: %s",
                ", ".join(missing),
            )
    return {
        "script": script,
        "executed_at": timestamp.isoformat(),
        "python_version": get_python_version(),
        "platform": platform.platform(),
        "git": get_git_state(repo_root),
        "code": code,
        "packages": get_package_versions(packages),
        "inputs": describe_input_files(input_paths, repo_root, known_sha256),
    }
