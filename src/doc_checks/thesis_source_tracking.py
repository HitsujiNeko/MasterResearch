"""論文の節が依拠する正本の更新を検出する（論文の追従チェック）。

`thesis/chapters/` の各ファイル冒頭のメタ情報欄（HTML コメント）にある
「依拠する正本:」の各行 `- {パス} @ {ハッシュ}` を読み、記録されたハッシュと
正本の現在の内容のハッシュ（HEAD 時点の git の blob ハッシュ。ディレクトリを
正本とした場合は tree ハッシュ）を比較する。
一致しない節を「要見直し」として列挙する。

ハッシュにコミットハッシュではなく blob ハッシュを使うのは、squash merge により
執筆ブランチ上のコミットハッシュがマージ後の履歴から消えるためである
（blob ハッシュはファイルの内容だけで決まり、どのブランチで記録しても比較できる）。

論文の追従待ちは違反ではなく注意情報のため、CI を fail させない
（呼び出し側はこの結果を終了コードに反映しない運用とする）。

コマンドラインからの使い方:
    python -m src.doc_checks.thesis_source_tracking
        検出結果を表示する
    python -m src.doc_checks.thesis_source_tracking --stamp {節ファイル...}
        指定した節の正本のハッシュを現在の値に書き換える（執筆時・見直し後の記録）
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

from src.common.config import PROJECT_ROOT
from src.doc_checks.thesis_source_rules import (
    _COMMENT_END,
    SHORT_HASH_LENGTH,
    TrackingFinding,
    check_thesis_source_tracking,
    format_finding,
    parse_section_sources,
    resolve_object_hashes,
)


@dataclass(frozen=True)
class StampResult:
    """`--stamp` で1つの節ファイルを処理した結果。"""

    stamped: int
    not_found: list[str]
    malformed: list[TrackingFinding]

    @property
    def is_ok(self) -> bool:
        """1件以上を記録でき、記録できなかった行が無いかを返す。"""
        return self.stamped > 0 and not self.not_found and not self.malformed


def stamp_section_sources(
    section_file: Path,
    project_root: Path = PROJECT_ROOT,
    revision: str = "HEAD",
) -> StampResult:
    """節ファイルの「依拠する正本」のハッシュを現在の値に書き換える。

    改行コードを含め、該当行以外の内容は変更しない。内容が変わらない場合は書き込まない。
    リビジョンに存在しない正本の行と書式に合わない行は書き換えず、結果として返す。

    Args:
        section_file: 書き換える節ファイル（絶対パス、または project_root からの相対パス）。
        project_root: プロジェクトのルートディレクトリ（git リポジトリ）。
        revision: 記録するハッシュの基準とするリビジョン。
    Returns:
        記録した件数、見つからなかった正本のパス、書式不正の行。
    Raises:
        FileNotFoundError: 節ファイルが存在しない場合。
    """
    target = section_file if section_file.is_absolute() else project_root / section_file
    if not target.is_file():
        raise FileNotFoundError(f"節ファイルが見つかりません: {target}")
    raw_text = target.read_bytes().decode("utf-8")
    parsed = parse_section_sources(raw_text, section_file.as_posix())
    current_hashes = resolve_object_hashes(
        project_root, (ref.path for ref in parsed.references), revision
    )

    # 改行コードを保持するため、行末の改行を残したまま行単位で置き換える
    lines = raw_text.splitlines(keepends=True)
    not_found: list[str] = []
    stamped = 0
    for ref in parsed.references:
        current_hash = current_hashes.get(ref.path)
        if current_hash is None:
            not_found.append(ref.path)
            continue
        lines[ref.line - 1] = _stamp_line(lines[ref.line - 1], ref.path, current_hash)
        stamped += 1
    new_text = "".join(lines)
    if new_text != raw_text:
        target.write_bytes(new_text.encode("utf-8"))
    return StampResult(stamped=stamped, not_found=not_found, malformed=parsed.malformed)


def _stamp_line(original: str, path: str, current_hash: str) -> str:
    """正本の1行を `- {パス} @ {ハッシュ}` に書き換える。

    字下げ・行末の改行・行末で閉じるコメント（`-->` 以降）はそのまま残す。

    Args:
        original: 改行を含む元の行。
        path: 記録された正本のパス（書かれていたとおりに残す）。
        current_hash: 正本の現在の完全なハッシュ。
    Returns:
        書き換えた行（改行を含む）。
    """
    # 改行の判定は splitlines と揃える（行番号の数え方を解析側と一致させるため）
    split_lines = original.splitlines()
    content = split_lines[0] if split_lines else ""
    newline = original[len(content) :]
    entry, comment_end, rest = content.partition(_COMMENT_END)
    indent = entry[: len(entry) - len(entry.lstrip())]
    stamped = f"{indent}- {path} @ {current_hash[:SHORT_HASH_LENGTH]}"
    if comment_end:
        stamped += f" {comment_end}{rest}"
    return stamped + newline


def _stamp_and_report(section_file: Path, project_root: Path) -> bool:
    """1つの節ファイルに `--stamp` を実行し、結果を表示する。

    Args:
        section_file: 書き換える節ファイル。
        project_root: プロジェクトのルートディレクトリ。
    Returns:
        記録が成功した（1件以上記録し、記録できなかった行が無い）場合は True。
    """
    label = section_file.as_posix()
    try:
        result = stamp_section_sources(section_file, project_root)
    except (FileNotFoundError, RuntimeError) as error:
        print(f"[NG] {error}")
        return False
    for path in result.not_found:
        print(f"[NG] {label}: 正本が HEAD に見つからない: {path}")
    for finding in result.malformed:
        print(f"[NG] {label}:{finding.line}: 書式不正のため記録しなかった: {finding.source_path}")
    if result.stamped == 0 and not result.not_found and not result.malformed:
        print(f"[NG] {label}: 記録する正本がありません（「依拠する正本」にパスを書いてください）")
    if result.stamped > 0 and not result.is_ok:
        print(f"  （{label}: 上記以外の {result.stamped} 件はハッシュを記録しました）")
    if result.is_ok:
        print(f"[OK] {label}: 正本のハッシュを記録しました（{result.stamped} 件）")
    return result.is_ok


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    """コマンドライン引数を解釈する。

    Args:
        argv: 引数のリスト。None のときはコマンドラインの引数を使う。
    Returns:
        解析済み引数。
    """
    parser = argparse.ArgumentParser(description="論文の節が依拠する正本の更新を検出する")
    parser.add_argument(
        "--stamp",
        nargs="+",
        type=Path,
        metavar="SECTION_FILE",
        help="指定した節ファイル（リポジトリルートからの相対パス）の正本のハッシュを"
        " HEAD 時点の値に書き換える",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, project_root: Path = PROJECT_ROOT) -> int:
    """検出結果を表示する。`--stamp` 指定時は節ファイルのハッシュを書き換える。

    Args:
        argv: コマンドライン引数（None の場合は sys.argv を使う）。
        project_root: プロジェクトのルートディレクトリ。
    Returns:
        終了コード。検出のみの場合は0（git の実行に失敗した場合は1）。
        `--stamp` では、記録できなかった行がある・記録する正本が1件も無い・
        節ファイルが無い場合に1。
    """
    args = parse_arguments(argv)

    if args.stamp:
        results = [_stamp_and_report(section_file, project_root) for section_file in args.stamp]
        return 0 if all(results) else 1

    try:
        findings = check_thesis_source_tracking(project_root)
    except RuntimeError as error:
        print(f"[NG] {error}")
        return 1
    if not findings:
        print("[OK] 論文の各節が依拠する正本に更新はありません。")
    for finding in findings:
        print(f"  - {format_finding(finding)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
