"""コンソール（標準出力・標準エラー）の文字コードを整える共通処理。

Windows では標準出力・標準エラーの既定の文字コードが cp932 になり、日本語や
cp932 に無い文字（「·」など）を出力すると文字化けや UnicodeEncodeError が起きる。
CLI のエントリポイント（``main()``）の先頭で ``force_utf8_output()`` を呼び、
UTF-8 に切り替える。import しただけでは何も変更しない。
"""

from __future__ import annotations

import sys


def force_utf8_output() -> None:
    """標準出力・標準エラーを UTF-8 に切り替える（Windows の cp932 文字化け対策）。

    ``reconfigure`` を持たないストリーム（``io.StringIO`` など）や、切り替えられない
    状態のストリームは、例外を出さずにそのままにする。
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            # 切り替えられないストリームは、そのまま使う
            pass
