---
name: add-paper
description: "論文の構造化要約を文献データベースに登録する。論文PDFまたは書誌情報を受け取り、原典から要約を作成した上でS番号の自動採番→要約ファイル作成→papers_database.csv・papers_bibliography.csv（引用用書誌）追記→README更新→コミットまで一体実行する。「論文を追加」「文献を登録」などのリクエストで使用する。"
---

# 論文追加スキル

構造化要約を `docs/04_archive/` の文献データベース（3層構造）に登録する一連のファイル操作を定型化する。

## 実行手順

以下のチェックリストをコピーして進捗を追跡する:

```text
- [ ] Step 1: 入力の確認・要約の準備
- [ ] Step 1.5: 書誌照合（Crossref）
- [ ] Step 2: S番号の採番・要約ファイルの作成
- [ ] Step 3: papers_database.csv への追記
- [ ] Step 3.5: papers_bibliography.csv（引用用書誌）への追記
- [ ] Step 4: README・関連ドキュメントの更新
- [ ] Step 5: ファクトチェック・lint・コミット
```

### Step 1: 入力の確認・要約の準備

入力の形態に応じて分岐する。要約は必ず Claude Code が原典（PDF・書誌情報）から作成する。claude.ai 等で作成済みの下書きが渡された場合も、正規の要約としてそのまま採用せず、原典と突き合わせて作成し直す。

| 入力 | 対応 |
|---|---|
| 論文PDF | Read でPDFを読み、`docs/04_archive/templates/structured_summary_template.md` に沿って要約を自分で作成する |
| 書誌情報のみ（タイトル・著者・DOI等） | ユーザーに原典 PDF の提供を求める。入手できない場合は登録を保留する（下記） |
| 構造化要約の下書き（claude.ai 等で作成済み） | 下書きとして参考にしつつ、原典 PDF（あれば）と突き合わせて要約を作成し直す。PDF がない場合は書誌情報のみの対応に準じる |

必須項目（著者・年・タイトル）が欠けている場合は推測せず、ユーザーに確認する。

原典 PDF は引用用書誌（Step 3.5）の照合に必須である。PDF を入手できない場合は Step 2 以降に進まず登録を保留し、その旨をユーザーに報告する（文献 DB だけに行を足すと引用用書誌の行が欠け、論文のビルドとテスト（CI を含む）が失敗するため）。

### Step 1.5: 書誌照合（Crossref）

S番号・ファイル名を確定する**前**に、正式書誌を機械照合し転記誤りを防ぐ。

> **注**: 当初 DOI なし論文の検索には OpenAlex を想定していたが、2026-07-15 時点で OpenAlex API はクレジット制の課金体系に移行しており（`https://api.openalex.org/works` が 429 + 課金メッセージを返す）、無認証・無料での利用を前提にできない。そのため Crossref の書誌検索（`query.bibliographic=`、認証不要）に一本化する。将来 OpenAlex が無料枠を再提供した場合はフォールバック先として追加を検討する。

共通: Crossref への `curl` 呼び出しは失敗判定・タイムアウト・リトライ・User-Agent（`mailto`付き）を必ず指定する。

```sh
curl -sS -f --connect-timeout 5 --max-time 20 --retry 3 --retry-delay 1 \
  -H 'User-Agent: add-paper/1.0 (mailto:担当者のメールアドレス)' \
  "https://api.crossref.org/works/{正規化後DOI}"

curl -sS -f --connect-timeout 5 --max-time 20 --retry 3 --retry-delay 1 \
  -H 'User-Agent: add-paper/1.0 (mailto:担当者のメールアドレス)' \
  --get 'https://api.crossref.org/works' \
  --data-urlencode "query.bibliographic={タイトル}" \
  --data 'rows=3'
```

比較ルール（照合時は必ずこの基準に従う）:

- 発表年は `issued`（`published-print`/`published-online`のうち早い方をCrossrefが解決した値）を基準にし、Step間・論文間で基準を統一する
- タイトル・掲載誌・巻号は空白・大文字小文字を正規化してから比較する
- 著者は `author[].given` / `author[].family` を正規化して比較する。筆頭著者姓の自動採用はしない
- 対応表には項目名にCrossrefフィールド名（`issued`・`container-title`等）を併記する

1. **DOI がある場合**:
   - DOI を正規化する: 前後の空白・引用符・末尾句読点を除去し、`doi:`・`http(s)://doi.org/`・`http(s)://dx.doi.org/` の各プレフィックスを除去してから小文字化する。正規化後は `10.<prefix>/<suffix>` 形式であることを確認する。元の入力値は監査用に変更せず保持する
   - 上記 `curl` で `works/{正規化後DOI}` の生 JSON を取得する（WebFetch は要約を経由し数値・巻号等の転記精度が落ちるため使用しない）
   - 取得したタイトル・著者・発表年（`issued`）・掲載誌・巻号と、入力（要約・PDF転記値）を比較ルールに従って照合する
   - 差分があれば対応表（項目｜入力値｜Crossref取得値）で提示し、どちらを採用するかユーザーに確認する
   - ベトナム人著者名等、Crossref の given/family 分割が姓の判定と一致しない場合があるため、ファイル名用の筆頭著者姓は機械的に採用せずユーザーに確認する
2. **DOI がない場合**:
   - 上記 `curl` で `works?query.bibliographic={タイトル}&rows=3` を検索し、DOI の特定を試みる
   - 上位候補が複数返るため自動採用しない。候補（タイトル・著者・年・DOI）を比較ルールに従って提示し、ユーザーが同一論文と確認したうえで DOI を採用する
   - 見つからない、またはユーザーが同一論文と確認できない場合は従来どおり「未確認」と明記する（小規模会議録等は Crossref 未収載のことが多い）
3. **API が失敗した場合・DOI が未登録の場合**: 照合をスキップし、失敗種別（`DOI未登録` / `HTTP {ステータスコード}` / `タイムアウト` / `JSON不正` 等）と再試行可否を記録する（登録フロー自体は止めない）。DOI は原典 PDF に記載の値を正規化して採用し、要約ファイル・`papers_database.csv`・`papers_bibliography.csv` に同じ値を書く（引用用書誌の照合元は `PDF`）
4. 照合結果（実施日・一致/不一致/候補採用/スキップの別。スキップ時は失敗種別を含む）は Step 2 で要約ファイル末尾に記録する

### Step 2: S番号の採番・要約ファイルの作成

1. `docs/04_archive/02_structured_summaries/` の既存ファイル名（`S{番号}_{著者}_{年}.md`）から最大番号を**数値として**取得し（文字列の並びでは S9 が S18 より後になるため）、次の番号を採番する
2. `S{番号}_{筆頭著者姓}_{出版年}.md` として要約ファイルを作成する（例: `S9_Zhang_2023.md`）
   - 著者姓は英字表記・特殊文字は除去（例: Onačillová → Onacillova）
3. テンプレートのセクション構成をすべて含める。空欄になるセクションは削除せず「該当なし」「未確認」と記載する
4. 末尾の作成日・最終更新は当日の日付とする
5. Step 1.5 で採用が確定した正規化済み DOI を要約ファイルの「DOI/URL」欄に転記する（未確認の場合は「未確認」のまま）
6. Step 1.5 の照合結果を末尾に1行で記録する（例: `書誌照合: Crossref 2026-07-15 一致` / `書誌照合: Crossref 2026-07-15 候補採用` / `書誌照合: スキップ（DOI未登録）`）。CSV への列追加は行わない

### Step 3: papers_database.csv への追記

`docs/04_archive/01_metadata/papers_database.csv` の末尾に1行追加する。

- 列構成はヘッダー行に従う（ID, 著者, 年, タイトル, 掲載誌, 主目的, データ種別, 主要手法, 対象地域, DOI_URL, PDF有無, 重要度, RQ1関連, RQ2関連, RQ3関連, キーワード, メモ）
- `DOI_URL` には Step 1.5 で採用が確定した正規化済み DOI（要約ファイルと同じ値）を記載する。未確認の場合は「記載なし」等と明記する
- カンマを含むフィールドは二重引用符で囲む。キーワードはセミコロン区切り
- RQ関連度は既存行の表記（◎○△＋短い補足）に合わせる
- 重要度（A/B/C）は要約内容から提案し、ユーザーに確認する
- エンコーディングはUTF-8を維持する（Editツールで追記すれば維持される）

### Step 3.5: papers_bibliography.csv（引用用書誌）への追記

`docs/04_archive/01_metadata/papers_bibliography.csv` の末尾に、Step 3 と同じ S 番号で1行追加する。修士論文の参考文献（`scripts/make_thesis_bib.py` が生成する .bib）の生成元であり、論文で引用するかどうかにかかわらず、文献 DB に登録した全論文に行が必要になる（行が無い・ずれていると論文のビルドとテスト（CI を含む）が失敗する）。

値は Step 1.5 で取得した Crossref の生 JSON と原典 PDF の**両方**で照合して書く（DOI が無い・Crossref から取得できなかった場合は PDF のみ）。構造化要約（Step 2 で作成したものを含む）は書誌の根拠にしない。

| 列 | 書き方 | Crossref の対応フィールド |
|---|---|---|
| ID | Step 2 で採番した S 番号 | — |
| 文献種別 | 雑誌論文は `article`、会議録は `inproceedings`（生成スクリプトはこの2つのみ受け付ける）。書籍の章・プレプリント・報告書等それ以外の種別は文献 DB に登録せず保留し、論文で引用する場合は `thesis/references/extra.bib` に手書きするか（執筆規約 8.3）をユーザーに確認する | `type`（`journal-article` / `proceedings-article`） |
| 著者 | 全著者を原典の順に `姓, 名 and 姓, 名` 形式で並べる（`et al.` で省略しない）。名はミドルネーム・頭文字を含めて PDF の表記どおりに書き、発音区別符号（č・ö 等）を残す。姓だけの著者は1語のまま書く。姓・名の区別は PDF で判断し、Crossref の分割と異なる場合（ベトナム人著者名等）は判断した案を示してユーザーに確認する。複数語の団体名・和文（漢字）の著者は、生成スクリプトが CSV の値を波括弧で保護できず正しく出力できないため、登録を保留してユーザーに報告する | `author[].family` / `author[].given` |
| 題名 | 原典 PDF の表記（大文字小文字・記号を含む）のまま。副題も含める。Crossref の値に含まれる HTML タグ（`<i>` 等）は除き、エンティティ（`&amp;` 等）は元の文字（`&`）に戻す | `title` / `subtitle` |
| 誌名 | 正式名称（略称にしない）。Step 3 の `掲載誌` と同じ名称にする。HTML エンティティは題名と同様に元の文字に戻す | `container-title` |
| 年 | 4桁。Step 1.5 と同じ `issued` 基準 | `issued` |
| 巻・号 | 無ければ空欄。合併号は `3-4` | `volume` / `issue` |
| ページ | 範囲は `80-90`（半角ハイフン）、論文番号の雑誌（MDPI 等）は論文番号（`1471`）。無ければ空欄 | `page` / `article-number` |
| DOI | Step 1.5 で採用した DOI（`papers_database.csv` の `DOI_URL` と同じ DOI）を `10.xxxx/...` の形で書く（`https://doi.org/` は付けない）。無ければ空欄 | `DOI` |
| 照合元 | Crossref と PDF の両方で照合したら `Crossref; PDF`、PDF のみで照合したら `PDF` | — |
| 照合日 | 照合した日（YYYY-MM-DD） | — |

- 年・題名・誌名・DOI は Step 3 で追記した `papers_database.csv` の行と一致させる（生成スクリプトは、年を完全一致、題名・誌名を大文字小文字・記号・空白の差を除いて、DOI を大文字小文字を除いて照合する）
- Crossref と PDF で値が異なる場合（題名の大文字小文字・著者名の綴り・ページ等）は、対応表（列｜Crossref｜PDF）で提示し、採用する値をユーザーに確認する
- DOI があるのに Step 1.5 で Crossref から取得できなかった場合は、PDF のみで書いて照合元を `PDF` とし、Crossref 未照合であることを完了報告に明記する
- カンマを含む値（著者は常に含む）は二重引用符で囲む。値に `"` を含む場合は `""` と重ねる
- エンコーディングはUTF-8（BOMなし）を維持する

### Step 4: README・関連ドキュメントの更新

以下の記載箇所をすべて更新する（更新漏れがドキュメント整合性チェックで検出される）:

1. `docs/README.md`
   - 「先行研究一覧（S1-S{現在の最大番号}）」の一覧に追加（見出しの範囲表記も S1-S{新番号} に更新）
   - 「構造化要約（現存ファイル）」のリンクリストに追加
2. `docs/04_archive/README.md`
   - ディレクトリ構造図の `02_structured_summaries/` の記載を更新
3. `docs/04_archive/previous_studies_report.md`
   - 「1. 先行研究一覧」の表に1行追加
   - 本文の詳細セクション（S{番号}章）の追加は任意。ユーザーに「詳細セクションも作成するか」を確認し、承認された場合のみ要約から生成する

### Step 5: ファクトチェック・lint・コミット

[../shared/finalize-steps.md](../shared/finalize-steps.md) の共通終端手順（ファクトチェック→lint→承認・コミット→push条件）に従う。本スキル固有の差分:

- ファクトチェック対象: 要約中の数値（R²、RMSE、寄与率等）・著者名・年・DOI
- 照合済み書誌の一致を確認する（ファイル名 `S{番号}_{筆頭著者姓}_{出版年}.md` には掲載誌が含まれないため、対象範囲は層ごとに異なる）:
  - 著者・年: papers_database.csv・要約ファイル・ファイル名の3層で一致
  - 掲載誌: papers_database.csv・要約ファイルの2層で一致
  - DOI: papers_database.csv の `DOI_URL`・要約ファイルの `DOI/URL` 欄・papers_bibliography.csv の `DOI` が、Step 1.5 で採用した値と一致
  - 年・題名・誌名: papers_database.csv と papers_bibliography.csv で一致（下記のテストで機械的に確認する）
- 引用用書誌のうちテストで検査されない列（全著者・題名の表記・文献種別・巻・号・ページ）は、記載値と Crossref・PDF の値を並べた表で提示し、一致を確認する
- 引用用書誌の確認: `PYTHONPATH="$PWD" python -m pytest tests/scripts/test_make_thesis_bib.py` を実行し（`python` は conda 環境 masterresearch のもの）、全件通ることを確認する。失敗した場合は出力された ID・列を `papers_bibliography.csv`（または `papers_database.csv`）で直してから再実行する
- コミットメッセージ: `docs: 先行研究S{番号}（{著者} {年}）を追加 (#{Issue番号})`

## 注意事項

- 論文内容の解釈（RQ関連度・重要度・本研究への示唆）は提案にとどめ、最終判断はユーザーに委ねる
- 同一論文の重複登録を防ぐため、Step 2 の前に papers_database.csv でタイトル・DOIの重複を確認する
- claude.ai（Claude Projects）側での要約生成手順（下書きの作成。正規の要約は Step 1 のとおり原典から作り直す）は `docs/04_archive/claude_project_instructions.md` を参照
