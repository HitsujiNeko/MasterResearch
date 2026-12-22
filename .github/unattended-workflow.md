# クラウド・無人実行の手引き

**最終更新**: 2026-12-22
**関連ファイル**: [task-workflow.md](./task-workflow.md), [parallel-workflow.md](./parallel-workflow.md), [scheduled-tasks.md](./scheduled-tasks.md), [CLAUDE.md](../CLAUDE.md), [setup.md 13章](../docs/setup.md#13-リモートセッションclaude-code-on-the-web)

## 目的

クラウドのセッション（Claude Code on the web や、チャットから起動したタスク）で作業するときと、ユーザーが不在で承認ゲートに答えられない期間に Claude が作業を進めるときの扱いを定める。[task-workflow.md](./task-workflow.md) の手順を前提とし、そのまま守れない手順と、その代わりの扱いだけを書く。

登録済みの定期実行（週次・月次のチェックとレポート）は対象外とする。定期実行もユーザー不在で動くが、書き込みの範囲（報告 Issue の起票・コメント等）は [scheduled-tasks.md](./scheduled-tasks.md) と各スキルで個別に決めてあり、そちらに従う。

---

## 1. クラウドのセッションでできないこと

2026-12 時点の実測に基づく。環境が変わったら本節を更新する。

| 項目 | 状況 | 代わりの扱い |
|---|---|---|
| 研究データ（`data/`） | Git 管理外のため存在しない | データを使う分析・図の生成・再現性チェックは手元 PC のセッションで行う |
| `gh` の GraphQL | 403 で拒否される（`gh issue *`・`gh pr create`／`view`・`gh project *`・`gh api graphql` が該当） | REST の `gh api`（例: `gh api repos/{owner}/{repo}/issues`、PR 作成は `gh api -X POST repos/{owner}/{repo}/pulls --input {JSON}`）を使う。Project（ボード）の読み書きは GraphQL のみのためできない。黙って飛ばさず、報告と PR 本文に「Project 未更新」と書く |
| pre-commit | 入っていない（`.git/hooks` に sample のみ） | コミット前に `ruff check`・`ruff format --check`・`npx --yes markdownlint-cli2@0.23.2 {変更した .md}` を手で実行する |
| 研究の依存 | SessionStart hook（`scripts/install_pkgs.sh`）が導入する | 導入に失敗した場合はテストを実行できない。実行できなかったことを報告と PR 本文に書く |
| QGIS MCP | 使えない | QGIS の操作が要る作業は手元 PC で行う |
| ブランチ名 | 起動元から `claude/…` の名前が指定されることがある | 命名規則（`{Issue番号}/{タスク要約英文}`）と違う名前になった場合は PR 本文の備考に書く |

---

## 2. 無人で任せてよい作業・任せない作業

| 任せてよい | 任せない（提案にとどめる） |
|---|---|
| 区分 S・D の変更（ハーネス・CI・運用文書・テストの追加など）で、ユーザーが依頼文または Issue で対象と止める地点を決めたもの | 区分 R の変更（分析コード・結果・手法の文書） |
| 調査・点検の結果を、下書き PR・報告としてまとめること | `thesis/` の原稿の執筆・書き換え |
| | 研究上の判断（手法・変数・解釈・結論の選択） |
| | `.claude/skills/` の変更の確定（[skill_operation_rules.md](../docs/02_methods/skill_operation_rules.md) の承認が要る。下書き PR として提示するところまでは可） |

---

## 3. 承認ゲートの代わり

- **ゲート①（計画承認・区分の確定）**: 不在の前に、ユーザーが依頼文または Issue のコメントで、対象・変更区分・止める地点（例: 下書き PR まで）を決めておく。決まっていない作業には着手しない
- **ゲート②（区分 R のコミット承認）**: 無人では区分 R に着手しないため、生じない
- **ゲート③（PR 承認）**: 下書き（draft）の PR を作り、ユーザーが戻ってから確認する。`/create-pr` のローカルレビューを実行できなかった場合は、PR 本文の「レビュー実施記録」に未実施と書く
- **判断が要る点**: 質問で止まらず、仮の選択を明記して進め、PR 本文の備考に「要判断」として書く。仮の選択では済まない点（研究上の判断など）は、その作業を止めて報告に回す
- **改善を複数出す場合**: 1 つの PR に 1 つの改善だけを入れ、ブランチを分けて `main` から作る。採否を PR ごとに選べるようにするため

---

## 4. 外部への書き込み

- 行ってよいのは、作業ブランチへの push と下書き PR の作成まで
- マージ・Issue の起票やコメント・Project の変更・CodeRabbit の起動（`@coderabbitai review` の投稿）は行わない
- リポジトリは公開されているため、PR 本文・コミットメッセージに個人的な事情や未公開の情報を書かない

---

## 5. 終わったときの報告

- 作った PR の一覧（番号・題名・重要度・採用しない場合の影響）
- task-workflow.md の手順のうち守れなかったものと、その理由
- 戻ったユーザーが決めること
