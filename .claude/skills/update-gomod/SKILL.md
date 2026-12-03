---
name: update-gomod
description: Go プロジェクトの go.mod 直接依存と replace 項目を効率的に更新・検証し、管理簿スプレッドシート取り込み用 JSON（replace-sync.json）を生成する。
context: fork
---

# go.mod アップデーター（新仕様・役割分担版）

旧仕様（`SKILL_old.md`）の `awk` + `xargs` 逐次実行ではなく、**決定論的スクリプト + 役割別モデル（Haiku / Sonnet / Opus）** によって高速・確実に `go.mod` の更新と `replace-sync.json` 出力を行います。

※ スクリプトパスは `toiler` リポジトリの `.claude/skills/update-gomod/scripts/` を基準とします。

---

## 役割分担

- **現状把握・スクリプト解析**: 決定論的スクリプト（`analyze_gomod.py` / `find_compatible_version.py`）＋ 必要に応じ `grep`/`docs`（Haiku）
- **更新・編集・検証**: `developer`（Sonnet）
- **破壊的変更や依存競合の判断**: 発生時のみ `advisor`（Opus）

---

## ワークフロー

### ステップ 1: 現状の一括解析（`GOTOOLCHAIN=local`）

対象リポジトリ（`<REPO_DIR>`）に対して `analyze_gomod.py` を実行し、現在の Go バージョン・ローカル `replace`・バージョン固定 `replace`・更新可能な直接依存を一度に取得します。

```bash
python3 /Users/yositaka-koizumi/archilles-b12/toiler/.claude/skills/update-gomod/scripts/analyze_gomod.py <REPO_DIR>
```

* **ローカル `replace`（`./libs/...` 等）は原則変更しない**で保護する。
* `updatable_direct` に挙がったモジュールと既存の `versioned_replaces` を更新対象とする。

### ステップ 2: 互換バージョンの高速特定（二分探索）

更新対象および既存の `versioned_replaces` について、必要に応じて `find_compatible_version.py` を実行し、現在の Go バージョンで動作する**最新互換バージョン**と**非互換境界バージョン**を特定します。

```bash
python3 /Users/yositaka-koizumi/archilles-b12/toiler/.claude/skills/update-gomod/scripts/find_compatible_version.py <module> --repo-dir <REPO_DIR>
```

* `replace_needed: false` であれば `replace` 不要（既存の `replace` があれば削除候補）。
* `replace_needed: true` であれば `latest_compatible` と `suggested_comment`（例: `v0.36.0以上はgo1.26以上が必要`）を採用する。
* **関連モジュール群**（`k8s.io/api` / `k8s.io/apimachinery` / `k8s.io/client-go` 等）は同一バージョン系列に揃える。

### ステップ 3: `developer`（Sonnet）による `go.mod` 更新とビルド・テスト

以降、対象ディレクトリ `<REPO_DIR>` 内で **`GOTOOLCHAIN=local`** を維持したまま `developer` が更新を実施します。

1. `replace` 不要になった更新対象は `GOTOOLCHAIN=local go get <module>@<version>` で更新する（不要になった古い `replace` 行は削除する）。
2. Go バージョン制約等で固定が必要なモジュールは、`go.mod` の `replace` ブロックを最新互換バージョン・理由コメント付きで更新する。
   * **左辺バージョン指定**（例: `replace github.com/spf13/pflag v1.0.6 => github.com/spf13/pflag v1.0.5`）がある場合は、`require` 側の更新に合わせて左辺・右辺の整合性を保つ（あるいは通常 `replace` に整理できるか確認する）。
3. `go.mod` の `go` ディレクティブが引き上げられていないことを確認しつつ、`go mod tidy -compat=<GO_VERSION>` を実行する。
4. `go vet ./...` および `go test ./...`（`go build ./...` を含む）を実行する。
   * **コンパイルエラーやテスト失敗が出た場合**: `grep`（Haiku）で利用箇所を特定し修正する。**同一エラーが2回連続した場合や破壊的変更の設計判断が必要な場合は `advisor`（Opus）へ相談する**。

### ステップ 4: `replace-sync.json` の決定論的生成

更新と検証が完了したら、`generate_replace_json.py` で管理簿スプレッドシート取り込み用 JSON を生成します。

```bash
python3 /Users/yositaka-koizumi/archilles-b12/toiler/.claude/skills/update-gomod/scripts/generate_replace_json.py <REPO_DIR> --service <SERVICE_NAME>
```

* `<SERVICE_NAME>`（例: `parservice` / `pardummy` / `paroptools` 等）が不明な場合はユーザーへ確認する（コマンド実行前に `[NEED_USER_INPUT]` で質問するか、デフォルト/指定に従う）。
* ローカルパス置換（`./...`）は自動的に除外され、外部モジュールの `replace` 全件が出力される。
* 生成された `replace-sync.json` は一時ファイルのため、誤って Git にコミットしないよう案内する。

### ステップ 5: サマリー報告

以下を報告して完了します（GAS の実行はユーザー手動作業）：
- 更新した直接依存モジュール一覧
- 追加・更新・削除した `replace` 項目とその理由（ローカル `replace` が保持されていること）
- `go mod tidy -compat` / `go vet ./...` / `go test ./...` の結果
- 生成した `replace-sync.json` のパスと、スプレッドシート「取り込み用」シート `B4` セルへの貼り付け・手動同期案内
