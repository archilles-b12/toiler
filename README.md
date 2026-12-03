# toiler

Go プロジェクトの `go.mod` 依存更新・`replace` メンテナンス・管理簿同期用 JSON (`replace-sync.json`) 生成を行う **Claude Code 向けエージェント構成およびスキル群** です。

---

## 動作環境（前提条件）

このエージェントおよびスキルを動作させるには、以下の環境・ツールが必要です。

### 1. エージェント実行基盤
- **Claude Code**（`.claude/settings.json` / `.claude/agents/` / `.claude/hooks/` / `.claude/skills/` 構成に対応）
  - デフォルトモデル: `sonnet`（[`.claude/settings.json`](.claude/settings.json)）
  - サブエージェント構成（[`CLAUDE.md`](CLAUDE.md) / `.claude/agents/`）:
    - `search` / `grep` / `docs` (`haiku`): 読み取り・探索・仕様調査
    - `developer` (`sonnet`): `go.mod` / ソース編集・ビルド・テスト検証
    - `advisor` (`opus`): 破壊的変更の対応方針・エラー原因分析

### 2. ランタイム・CLI ツール
| ツール | 用途 | 備考 |
| :--- | :--- | :--- |
| **Bash** (`/usr/bin/env bash`) | Stop フックの実行 | [`.claude/hooks/verify-go.sh`](.claude/hooks/verify-go.sh) で使用（POSIX 互換環境: macOS / Linux 等） |
| **Python 3** (`python3`) | 解析・探索・JSON 生成スクリプト、Stop フックの入力判定 | **標準ライブラリのみ使用**（`pip` による追加パッケージ不要） |
| **Go** (`go`) | `go mod edit` / `go list` / `go mod download` / `go get` / `go mod tidy` / `go vet` / `go test` | スクリプト内では **`GOTOOLCHAIN=local`** を指定し、ローカルにインストールされた Go バージョン基準で動作 |
| **Git** (`git`) | 変更ファイルの検知・差分確認 | Stop フック内で `git status --porcelain` を使用 |

### 3. ネットワーク・Go 環境設定
- `go list -m -u -json all` や `go mod download` を実行するため、Go モジュールプロキシ（`GOPROXY`）等へのネットワークアクセスが必要です。
- 社内・プライベートモジュールを参照する場合は、実行環境の `GOPRIVATE` や認証設定（`.netrc` / SSH 等）が事前に構成されている必要があります。

---

## 確認済み環境

本リポジトリのスクリプトおよび設定を確認した環境情報は以下の通りです。

- **OS**: macOS 26.6.2 (Build `25G83`, `darwin/arm64`)
- **Go**: `go1.25.4 darwin/arm64`
- **Python**: `Python 3.9.6`

---

## ディレクトリ構成

```text
.
├── CLAUDE.md                                  # 指揮官 (toiler) のオーケストレーションルール
├── README.md                                  # 本ドキュメント
└── .claude/
    ├── settings.json                          # モデル・権限（allow/deny）・Stop フック設定
    ├── agents/                                # 役割別サブエージェント定義
    │   ├── advisor.md
    │   ├── developer.md
    │   ├── docs.md
    │   ├── grep.md
    │   └── search.md
    ├── hooks/
    │   └── verify-go.sh                       # .go / go.mod / go.sum 変更時に go vet / go test を強制する Stop フック
    └── skills/
        └── update-gomod/
            ├── SKILL.md                       # update-gomod スキル手順書
            └── scripts/                       # 決定論的補助スクリプト（JSON を stdout、ログを stderr に出力）
                ├── analyze_gomod.py           # go.mod の現状一括解析
                ├── find_compatible_version.py # 二分探索による最新互換バージョンの特定
                └── generate_replace_json.py   # replace-sync.json の生成
```

---

## 権限・安全ガード（`.claude/settings.json`）

- **許可コマンド**: `go list/get/mod/build/vet/test`、`gofmt`、`python3`、`make`、`git status/diff/log/show` など
- **禁止コマンド**: `git commit`、`git push`、`git checkout`、`git switch`、`git reset --hard`、`gh pr`、`rm -rf`
- **Stop フック**: 対象ディレクトリに `go.mod` があり、`.go` / `go.mod` / `go.sum` に未コミットの変更がある状態で完了しようとすると、`.claude/hooks/verify-go.sh` が `go vet ./...` と `go test ./...` を自動実行します（失敗時は終了コード `2` で修正を促します）。

---

## スクリプトの実行例（単体利用時）

各スクリプトは **結果 JSON を標準出力 (`stdout`)** に、**日本語の進捗・エラーログを標準エラー出力 (`stderr`)** に出力します。

```bash
# 1. go.mod の現状を解析
python3 .claude/skills/update-gomod/scripts/analyze_gomod.py <REPO_DIR>

# 2. 特定モジュールの最新互換バージョンを二分探索で特定
python3 .claude/skills/update-gomod/scripts/find_compatible_version.py <MODULE_PATH> --repo-dir <REPO_DIR>

# 3. replace-sync.json を生成
python3 .claude/skills/update-gomod/scripts/generate_replace_json.py <REPO_DIR> --service <SERVICE_NAME>
```
