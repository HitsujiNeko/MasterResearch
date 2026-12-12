"""引用スノーボーリングによる文献候補探索スクリプト。

`papers_database.csv` の登録済み文献（起点）の DOI/タイトルを OpenAlex で解決し、
前方引用（cited_by）・後方引用（references）をたどって、RQ1-3 キーワードで
スコアリングした未登録の文献候補を提示する。

探索と提示までを担い、候補の採否判断・精読・登録（/add-paper）は研究者が行う。

OpenAlex アクセス・スコアリング・突合・出力整形の共有処理は
[openalex](openalex.py) から再利用する（キーワード語彙 ``KEYWORD_WEIGHTS`` も同モジュールが正本）。

主な出力:
1. 標準出力: 上位候補のテーブル（スコア降順）
2. ``--output`` 指定時: 全候補の CSV
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from src.common.console import force_utf8_output
from src.common.paths import prepare_output_path, resolve_existing_path
from src.literature import openalex
from src.literature.scout_search import (
    format_table,
    scout,
)

logger = logging.getLogger(__name__)


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    """コマンドライン引数を解釈する。

    Args:
        argv: 引数のリスト。None のときはコマンドラインの引数を使う。
    """
    parser = argparse.ArgumentParser(description="OpenAlex 引用スノーボーリングによる文献候補探索")
    parser.add_argument(
        "--csv",
        default="docs/04_archive/01_metadata/papers_database.csv",
        help="papers_database.csv の相対/絶対パス",
    )
    parser.add_argument(
        "--s",
        default=None,
        help="起点 S 番号のカンマ区切り（例: S1,S5）。省略時は全件",
    )
    parser.add_argument("--top", type=int, default=20, help="標準出力に表示する件数")
    parser.add_argument(
        "--min-score",
        type=float,
        default=0.0,
        help="このスコア未満の候補を除外する（既定 0.0＝除外なし）",
    )
    parser.add_argument(
        "--max-forward",
        type=int,
        default=400,
        help="1起点あたりの前方引用取得上限（被引用数の多い順。OpenAlex の制約で最大 10,000）",
    )
    parser.add_argument("--timeout", type=int, default=20, help="タイムアウト秒数")
    parser.add_argument(
        "--mailto",
        default=None,
        help="polite pool 用メールアドレス（API キー未設定時のみ使用）",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="候補 CSV の出力先（--min-score 適用後の候補・省略時は標準出力のみ）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI エントリポイント。"""
    force_utf8_output()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    args = parse_arguments(argv)
    csv_path = resolve_existing_path(Path(args.csv))
    s_numbers = args.s.split(",") if args.s else None

    candidates, skipped = scout(
        csv_path=csv_path,
        s_numbers=s_numbers,
        mailto=args.mailto,
        timeout=args.timeout,
        max_forward=args.max_forward,
    )

    if skipped:
        logger.warning("【解決できなかった起点】")
        for line in skipped:
            logger.warning("  - %s", line)

    total = len(candidates)
    filtered = openalex.filter_by_min_score(candidates, args.min_score)
    if args.min_score > 0.0:
        print(
            f"未登録の候補: {len(filtered)} 件"
            f"（スコア {args.min_score:g} 以上・全 {total} 件中／上位 {args.top} 件表示）\n"
        )
    else:
        print(f"未登録の候補: {total} 件（スコア降順・上位 {args.top} 件）\n")
    print(format_table(filtered, args.top))

    if args.output:
        output_path = prepare_output_path(Path(args.output))
        openalex.write_candidates_csv(filtered, output_path)
        print(f"\n候補を書き出しました: {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
