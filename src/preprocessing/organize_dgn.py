"""
DGNファイルを種類別ディレクトリへ振り分ける前処理スクリプト。

ソースディレクトリ配下の領域フォルダから、ファイル名末尾のサフィックス
（CS/DC/DH/GT/RG/TH/TV）に応じてDGNファイルを抽出し、ターゲットディレクトリ
配下の `Vector_<サフィックス>` フォルダへコピーする。

本スクリプトの出力（`Vector_*` ディレクトリ）は、merge_vector_fixed.py の
入力として使用する。
"""

import argparse
import logging
import shutil
from collections.abc import Iterator
from pathlib import Path

from src.common.log_setup import configure_logging

logger = logging.getLogger(__name__)

SUFFIXES = ["CS", "DC", "DH", "GT", "RG", "TH", "TV"]


def find_dgn_files(source_root: Path) -> Iterator[tuple[str, Path]]:
    """領域フォルダの直下から、サフィックスごとに DGN ファイルを列挙する。

    Args:
        source_root: 領域フォルダが並ぶソースのルート。

    Yields:
        サフィックス（CS 等）と DGN ファイルのパスの組。
    """
    for region_dir in sorted(source_root.glob("*/")):
        if not region_dir.is_dir():
            continue
        for suffix in SUFFIXES:
            pattern = f"*_{suffix}.dgn"
            for f in region_dir.glob(pattern):
                yield suffix, f


def ensure_targets(target_root: Path) -> dict[str, Path]:
    """サフィックスごとのコピー先フォルダ（``Vector_<サフィックス>``）を作成する。

    Args:
        target_root: ``Vector_*`` を作成するターゲットのルート。

    Returns:
        サフィックスからコピー先フォルダへの対応。
    """
    targets = {}
    for suffix in SUFFIXES:
        t = target_root / f"Vector_{suffix}"
        t.mkdir(parents=True, exist_ok=True)
        targets[suffix] = t
    return targets


def copy_files(
    source_root: Path, target_root: Path, dry_run: bool, overwrite: bool, only_suffix: str | None
) -> None:
    """DGN ファイルをサフィックスごとのフォルダへコピーし、件数を表示する。

    Args:
        source_root: 領域フォルダが並ぶソースのルート。
        target_root: ``Vector_*`` を作成するターゲットのルート。
        dry_run: True ならコピーせず予定のみ表示する。
        overwrite: True なら同名ファイルを上書きする。
        only_suffix: 指定したサフィックスのみ処理する（None ならすべて）。
    """
    targets = ensure_targets(target_root)
    total = 0
    copied = 0
    skipped = 0

    for suffix, src in find_dgn_files(source_root):
        if only_suffix and suffix != only_suffix:
            continue
        total += 1
        dst_dir = targets[suffix]
        dst = dst_dir / src.name

        if dst.exists() and not overwrite:
            skipped += 1
            logger.info("コピー先があるためスキップ: %s", dst)
            continue

        if dry_run:
            copied += 1
            action = "コピー予定（上書き）" if dst.exists() else "コピー予定"
            print(f"{action}: {src} -> {dst}")
        else:
            shutil.copy2(src, dst)
            copied += 1
            logger.info("コピーしました: %s -> %s", src, dst)

    print(f"\n集計: 検出={total}, コピー={copied}, スキップ={skipped}")


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    """コマンドライン引数を解釈する。

    Args:
        argv: 引数のリスト。None のときはコマンドラインの引数を使う。
    Returns:
        解析済み引数。
    """
    parser = argparse.ArgumentParser(description="DGNファイルを種類別にディレクトリへコピー")
    parser.add_argument(
        "--source",
        type=Path,
        required=True,
        help="領域フォルダが並ぶソースのルート",
    )
    parser.add_argument(
        "--target",
        type=Path,
        required=True,
        help="Vector_* を作成するターゲットのルート",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="コピーせずに予定のみ表示",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="同名ファイルがある場合に上書き",
    )
    parser.add_argument(
        "--suffix",
        choices=SUFFIXES,
        help="特定種類のみ処理 (例: CS)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    """コマンドライン引数を読み取り、DGN ファイルを種類別にコピーする。

    Args:
        argv: コマンドライン引数のリスト。None のときはコマンドラインの引数を使う。
    """
    configure_logging()
    args = parse_arguments(argv)

    if not args.source.exists():
        raise SystemExit(f"ソースが存在しません: {args.source}")

    copy_files(args.source, args.target, args.dry_run, args.overwrite, args.suffix)


if __name__ == "__main__":
    main()
