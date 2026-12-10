"""リトライ付きHTTP取得処理。

WFS等のリモートAPIやGEEのダウンロードURLから、一時的なエラー時にリトライしつつ
レスポンスを取得する処理を集約する。通信には標準ライブラリの urllib を使い、
再試行の方針とリダイレクト先の制限は本モジュールで実装する。

自前で実装する理由は CodingRule.md 10.1 の条件 2（定番の実装がない）である。
requests と `urllib3.util.Retry` の組み合わせは、次の振る舞いを持たない
（urllib3 2.6 時点）。

- HTTP 429 を、通常のエラーとは別の回数枠と待ち時間で再試行する
  （`Retry` の回数の総枠と待ち時間の係数は 1 つしかない）
- 通常のエラーは一定間隔で待つ（`Retry` は 1 回目を待たず、以降は指数的に延ばす）
- 本文の受信が途中で切れた場合も再試行する（requests では `Retry` が扱うのは
  応答ヘッダーの受信までである）
- 認証ヘッダーを送る先を https の許可ホストに限る（許可リストの機能がなく、
  確認する処理を自前で書くことになる）

再試行の処理を自前で持つ以上、通信だけを requests に置き換えてもコードは減らない。
さらに requests の既定の動作（`~/.netrc` による `Authorization` の上書き、別ホストへの
リダイレクトで `Authorization` を外す、圧縮の自動展開）を打ち消す設定が必要になり、
漏れがあると認証の通り方や取得するバイト列が変わる。

バイト列を返す `fetch_bytes_with_retry` が基本形で、`fetch_json_with_retry` は
その結果をJSONとして解釈する薄いラッパーである（リトライ方針を一箇所に保つため）。
"""

from __future__ import annotations

import http.client
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

logger = logging.getLogger(__name__)

# リトライしても解消しないHTTPステータス。認証・権限・不在は待っても直らないため、
# 待機を挟まず即座に投げ直す。とくに401はトークン失効で頻出し、リトライすると
# 原因の分かるメッセージが出るまで待たされる（既定では約30秒）。
PERMANENT_HTTP_STATUS_CODES = (400, 401, 403, 404, 405, 410)


class UnexpectedStatusError(RuntimeError):
    """`expected_status` と異なる HTTP ステータスが返ったことを表す例外。

    リトライ上限の超過などの他の `RuntimeError` と呼び出し元が区別できるよう、
    専用の型にしている（例: Range 取得で「サーバーが Range に対応していない」と
    原因を添えられるようにするため）。
    """


def is_allowed_https_url(url: str, allowed_hosts: frozenset[str]) -> bool:
    """URL が https で、かつ許可したホストを指すかを判定する。

    認証ヘッダーを付けて開く URL（初回 URL・リダイレクト先）の検証に使う。
    同一ホストでも http であればトークンが平文で流れるため、スキームも求める。

    Args:
        url: 判定する URL。
        allowed_hosts: 許可するホスト名の集合。

    Returns:
        スキームが https で、かつホストが `allowed_hosts` に含まれれば True。
    """
    parsed = urllib.parse.urlparse(url)
    return parsed.scheme == "https" and parsed.hostname in allowed_hosts


class RestrictedRedirectHandler(urllib.request.HTTPRedirectHandler):
    """リダイレクト先を https の許可ホストだけに限るハンドラ。

    `urllib` の既定の `HTTPRedirectHandler` は、リダイレクト時に
    `Content-Length` と `Content-Type` しか落とさない。**`Authorization` は
    リダイレクト先へそのまま引き継がれる**ため、取得元が任意のホストへ 302 を
    返せば、初回 URL をいくら検証していてもトークンが第三者へ渡る。

    認証ヘッダーを付けて取得する場合に、この制限を挟んで送信先を閉じる。
    ホストに加えて **https であること**も求める。同一ホストでも http へ降格
    されれば、トークンが平文で流れるため。
    """

    def __init__(self, allowed_hosts: frozenset[str]) -> None:
        """許可ホストを保持する。

        Args:
            allowed_hosts: リダイレクトを許可するホスト名の集合。
        """
        super().__init__()
        self.allowed_hosts = allowed_hosts

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        """リダイレクト先が許可ホストの場合だけ、既定の処理へ委ねる。

        Args:
            req: 元のリクエスト。
            fp: レスポンスのファイルオブジェクト。
            code: HTTP ステータスコード。
            msg: ステータスメッセージ。
            headers: レスポンスヘッダー。
            newurl: リダイレクト先 URL。

        Returns:
            リダイレクト用のリクエスト。追跡しない場合は None。

        Raises:
            ValueError: リダイレクト先が https でない、または許可していない
                ホストの場合。
        """
        if not is_allowed_https_url(newurl, self.allowed_hosts):
            parsed = urllib.parse.urlparse(newurl)
            raise ValueError(
                "許可していないホストへのリダイレクトを検出しました: "
                f"{parsed.scheme}://{parsed.hostname}。"
                "認証ヘッダーが第三者へ渡る・平文で流れるのを避けるため中断します"
                f"（許可ホスト: {sorted(self.allowed_hosts)}、スキームは https のみ）。"
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_bytes_with_retry(
    url: str,
    timeout: int,
    max_retry_count: int = 3,
    retry_wait_seconds: int = 10,
    rate_limit_max_retry_count: int = 6,
    rate_limit_base_wait_seconds: int = 60,
    headers: dict[str, str] | None = None,
    allowed_redirect_hosts: frozenset[str] | None = None,
    expected_status: int | None = None,
) -> bytes:
    """リトライ付きでURLからレスポンス本文をバイト列として取得する。

    通常のエラー（接続エラー・一時的なHTTPエラー）は max_retry_count 回まで
    retry_wait_seconds 秒間隔でリトライする。
    HTTP 429（レート制限）はRetry-Afterを返さないサーバーを想定し、
    rate_limit_base_wait_seconds 秒を起点とした指数バックオフで
    rate_limit_max_retry_count 回までリトライする（通常リトライとは別枠でカウントする）。
    **認証・権限・不在（`PERMANENT_HTTP_STATUS_CODES`）はリトライしない**。待っても
    解消せず、原因の分かるメッセージが出るまで無駄に待たせるだけのため。

    `headers` は Bearer トークン等の認証ヘッダーを要求するAPI（NASA LAADS DAAC 等）の
    ために用意している。User-Agent・Range など認証以外のヘッダーにも使える。
    **ヘッダーの内容はログに出力しない**（認証情報の漏洩を避けるため）。
    ヘッダーを付ける場合は、種類を問わず URL に https を求める。

    `expected_status` は、Range リクエストの部分応答（206）のように特定のステータスで
    なければ意味のない取得のために用意している。違うステータスが返った場合は
    **本文を読まずに**失敗させ、リトライもしない（同じ要求には同じ応答が返るため。
    Range を無視したサーバーが返す全体の本文を読み込まないためでもある）。

    認証ヘッダーを付ける場合は `allowed_redirect_hosts` も渡すこと。`urllib` は
    リダイレクト時に `Authorization` を引き継ぐため、**初回 URL を検証するだけでは
    リダイレクト先への流出を防げない**（`RestrictedRedirectHandler` 参照）。

    Args:
        url: リクエストURL。
        timeout: タイムアウト秒数。
        max_retry_count: 通常エラー時の最大リトライ回数。
        retry_wait_seconds: 通常エラー時のリトライ待機秒数。
        rate_limit_max_retry_count: HTTP 429時の最大リトライ回数。
        rate_limit_base_wait_seconds: HTTP 429時の指数バックオフ起点秒数。
        headers: リクエストに付与するHTTPヘッダー。未指定時は付与しない。
        allowed_redirect_hosts: リダイレクトを許可するホスト名の集合。未指定時は
            urllib の既定どおり、リダイレクト先を制限しない。
        expected_status: 成功とみなす HTTP ステータス。未指定時はステータスを確かめない
            （urllib がエラーとして送出しない 2xx をすべて成功とみなす）。

    Returns:
        レスポンス本文のバイト列。

    Raises:
        ValueError: url が http/https 以外のスキームの場合、保護つきの取得
            （`headers` または `allowed_redirect_hosts` を指定）で url が
            https でない場合、または `allowed_redirect_hosts` の外へ
            リダイレクトされた場合。
        RuntimeError: リトライ上限を超えてもエラーが解消しない場合、
            またはリトライしても解消しないHTTPステータスが返った場合。
        UnexpectedStatusError: `expected_status` と異なるステータスが返った場合
            （`RuntimeError` の派生）。
    """
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"許可されていないURLスキームです: {url}")
    # リダイレクト先に https を求める以上、初回 URL にも同じ基準を課す。入口が
    # http のままだと、リダイレクトを経ずに 1 回目でトークンが平文で流れる。
    if (headers or allowed_redirect_hosts is not None) and not url.startswith("https://"):
        raise ValueError(
            "ヘッダー（認証・User-Agent・Range 等）またはリダイレクト制限を伴う取得では、"
            f"URL は https のみ許可します: {url}"
        )

    # 制限を課すときだけ専用の opener を使う（既存の呼び出しの挙動を変えないため）
    opener = (
        None
        if allowed_redirect_hosts is None
        else urllib.request.build_opener(RestrictedRedirectHandler(allowed_redirect_hosts))
    )

    last_error: Exception | None = None
    generic_attempt = 0
    rate_limit_attempt = 0

    while True:
        # Request は試行ごとに作り直す。urllib はリダイレクトのループ検出状態
        # （`redirect_dict`）を Request オブジェクトへ書き込むため、使い回すと
        # 訪問済み URL が試行をまたいで累積し、リダイレクトを伴う URL では
        # 数回目のリトライが偽の「infinite loop」エラーで失敗する。
        # ヘッダーはリダイレクト時に urllib 側が引き継ぐため、作り直しても失われない。
        request = urllib.request.Request(url, headers=headers or {})
        try:
            open_request = urllib.request.urlopen if opener is None else opener.open
            with open_request(request, timeout=timeout) as response:
                # UnexpectedStatusError（RuntimeError の派生）は下の except のどれにも
                # 当たらないため、リトライされずに呼び出し元へ届く
                if expected_status is not None and response.status != expected_status:
                    raise UnexpectedStatusError(
                        f"期待したHTTPステータス（{expected_status}）ではありません"
                        f"（status={response.status}）: {url[:120]}"
                    )
                return response.read()
        except urllib.error.HTTPError as exc:
            last_error = exc

            if exc.code == 429:
                rate_limit_attempt += 1
                if rate_limit_attempt > rate_limit_max_retry_count:
                    raise RuntimeError(
                        f"レート制限（429）が{rate_limit_max_retry_count}回"
                        f"解消しませんでした: {exc}"
                    ) from exc
                wait_seconds = rate_limit_base_wait_seconds * (2 ** (rate_limit_attempt - 1))
                logger.warning(
                    "レート制限429（リトライ %d/%d）。%d秒待機します…",
                    rate_limit_attempt,
                    rate_limit_max_retry_count,
                    wait_seconds,
                )
                time.sleep(wait_seconds)
                continue

            if exc.code in PERMANENT_HTTP_STATUS_CODES:
                # 待っても解消しない。トークン失効（401）等の原因を即座に伝える
                raise RuntimeError(
                    f"リトライしても解消しないHTTPエラーです（{exc.code}）。"
                    "認証情報・権限・URLを確認してください。"
                    f"詳細: {exc}"
                ) from exc

            generic_attempt += 1
            logger.warning(
                "HTTPエラー %d（試行 %d/%d）: %s",
                exc.code,
                generic_attempt,
                max_retry_count,
                url[:120],
            )
        # http.client.HTTPException は OSError 系ではないため個別に挙げる。
        # 大容量ダウンロードが途中で切れる IncompleteRead がこれに当たり、
        # 捕捉しないとリトライされないまま呼び出し元へ素通りする。
        except (
            urllib.error.URLError,
            TimeoutError,
            OSError,
            http.client.HTTPException,
        ) as exc:
            last_error = exc
            generic_attempt += 1
            logger.warning(
                "接続エラー（試行 %d/%d）: %s",
                generic_attempt,
                max_retry_count,
                exc,
            )

        if generic_attempt > max_retry_count:
            raise RuntimeError(
                f"リクエストが{max_retry_count}回失敗しました: {last_error}"
            ) from last_error

        logger.info("%d秒後にリトライします…", retry_wait_seconds)
        time.sleep(retry_wait_seconds)


def fetch_json_with_retry(
    url: str,
    timeout: int,
    max_retry_count: int = 3,
    retry_wait_seconds: int = 10,
    rate_limit_max_retry_count: int = 6,
    rate_limit_base_wait_seconds: int = 60,
    headers: dict[str, str] | None = None,
    allowed_redirect_hosts: frozenset[str] | None = None,
) -> dict[str, Any]:
    """リトライ付きでURLからJSONレスポンスを取得する。

    リトライ方針は `fetch_bytes_with_retry` に委ね、本関数はその結果を
    JSONとして解釈するだけにする。

    Args:
        url: リクエストURL。
        timeout: タイムアウト秒数。
        max_retry_count: 通常エラー時の最大リトライ回数。
        retry_wait_seconds: 通常エラー時のリトライ待機秒数。
        rate_limit_max_retry_count: HTTP 429時の最大リトライ回数。
        rate_limit_base_wait_seconds: HTTP 429時の指数バックオフ起点秒数。
        headers: リクエストに付与するHTTPヘッダー。未指定時は付与しない。
        allowed_redirect_hosts: リダイレクトを許可するホスト名の集合。未指定時は
            リダイレクト先を制限しない。

    Returns:
        JSONレスポンスをパースした辞書。

    Raises:
        ValueError: url が http/https 以外のスキームの場合、または
            `allowed_redirect_hosts` の外へリダイレクトされた場合。
        RuntimeError: リトライ上限を超えてもエラーが解消しない場合。
    """
    response_body = fetch_bytes_with_retry(
        url=url,
        timeout=timeout,
        max_retry_count=max_retry_count,
        retry_wait_seconds=retry_wait_seconds,
        rate_limit_max_retry_count=rate_limit_max_retry_count,
        rate_limit_base_wait_seconds=rate_limit_base_wait_seconds,
        headers=headers,
        allowed_redirect_hosts=allowed_redirect_hosts,
    )
    return json.loads(response_body.decode("utf-8"))
