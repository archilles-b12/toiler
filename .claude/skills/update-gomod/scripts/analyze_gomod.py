#!/usr/bin/env python3
"""go.mod 解析スクリプト。

対象 Go リポジトリの go.mod を解析し、以下の情報を JSON 形式で標準出力 (stdout) に出力する。
- 現在の Go バージョンとモジュールパス
- 直接依存 (direct require) の件数
- ローカルパス置換 (./libs/... 等) とバージョン固定 replace の一覧（行末コメント含む）
- 更新可能な直接依存モジュール一覧

※ 注意:
  - 呼び出し元が stdout の JSON をパースするため、進捗ログやエラーログはすべて標準エラー出力 (stderr) に出力する。
  - GOTOOLCHAIN=local を指定し、環境にインストール済みの Go バージョン基準で解析・更新可否を判定する。
"""

import argparse
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

# 標準出力 (JSON) を汚染しないよう、ログは必ず stderr に出力する
logging.basicConfig(
    level=logging.INFO,
    format="[%(levelname)s] %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger(__name__)


def run_cmd(cmd, cwd, env):
    """指定ディレクトリ・環境変数で外部コマンドを実行し、結果を返す。"""
    logger.debug("コマンド実行: %s (cwd=%s)", " ".join(cmd), cwd)
    return subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def parse_replace_comments(gomod_text):
    """go.mod のテキストから replace 行の末尾コメント (// ...) を抽出する。

    `go mod edit -json` の出力にはコメント情報が含まれないため、
    go.mod を直接パースして `(置換元パス, 置換元バージョン) -> コメント文字列` の辞書を作成する。
    """
    comments = {}
    in_replace = False

    for raw_line in gomod_text.splitlines():
        line = raw_line.strip()

        # `replace ( ... )` の複数行ブロックを追跡し、ブロック内の各行だけをパース対象にする
        if line.startswith("replace ("):
            in_replace = True
            continue
        if in_replace and line == ")":
            in_replace = False
            continue

        if not (in_replace or line.startswith("replace ")):
            continue

        body = line[len("replace "):].strip() if line.startswith("replace ") else line
        if body.startswith("//") or not body:
            continue

        # `//` が含まれていれば置換理由のコメントとして取り出し、無ければ空文字にする
        comment = ""
        if "//" in body:
            body_part, comment_part = body.split("//", 1)
            comment = comment_part.strip()
        else:
            body_part = body

        if "=>" not in body_part:
            continue

        # `old_path [old_version] => new_path [new_version]` の左辺を取り出す
        left = body_part.split("=>", 1)[0].strip().split()
        if not left:
            continue

        old_path = left[0]
        old_ver = left[1] if len(left) > 1 else ""
        comments[(old_path, old_ver)] = comment

    return comments


def parse_stream_json(stdout):
    """連続して出力される複数の JSON オブジェクト（JSON Lines / ストリーム形式）をパースする。

    `go list -m -u -json all` は配列ではなく、複数の JSON オブジェクトを
    空白区切りで連結して出力するため、JSONDecoder.raw_decode で1件ずつ読み込む。
    """
    decoder = json.JSONDecoder()
    idx = 0
    length = len(stdout)
    items = []

    while idx < length:
        while idx < length and stdout[idx].isspace():
            idx += 1
        if idx >= length:
            break
        obj, next_idx = decoder.raw_decode(stdout, idx)
        items.append(obj)
        idx = next_idx

    return items


def main():
    parser = argparse.ArgumentParser(description="Analyze go.mod for updates and replaces.")
    parser.add_argument("repo_dir", nargs="?", default=".", help="Target Go repository directory")
    args = parser.parse_args()

    repo = Path(args.repo_dir).resolve()
    gomod_path = repo / "go.mod"
    logger.info("go.mod の解析を開始します: %s", gomod_path)

    if not gomod_path.is_file():
        logger.error("go.mod が見つかりません: %s", gomod_path)
        print(json.dumps({"error": f"go.mod not found at {gomod_path}"}, ensure_ascii=False))
        sys.exit(1)

    # Go が勝手に新しいツールチェーンを自動ダウンロードしないようローカル固定にする
    env = os.environ.copy()
    env["GOTOOLCHAIN"] = "local"

    # 1. go.mod 生テキストから replace 行のコメント（固定理由）を抽出
    logger.info("go.mod から replace 行のコメントを抽出中...")
    gomod_text = gomod_path.read_text(encoding="utf-8")
    comments = parse_replace_comments(gomod_text)

    # 2. `go mod edit -json` で構造化された go.mod の内容を取得
    logger.info("`go mod edit -json` で go.mod の構造を取得中...")
    edit_res = run_cmd(["go", "mod", "edit", "-json"], cwd=str(repo), env=env)
    if edit_res.returncode != 0:
        logger.error("`go mod edit -json` が失敗しました: %s", edit_res.stderr.strip())
        print(json.dumps({"error": edit_res.stderr.strip()}, ensure_ascii=False))
        sys.exit(1)

    gomod_json = json.loads(edit_res.stdout)
    go_version = gomod_json.get("Go", "")
    module_path = (gomod_json.get("Module") or {}).get("Path", "")
    logger.info("対象モジュール: %s (Go バージョン: %s)", module_path, go_version)

    # 3. replace エントリを「ローカルパス置換」と「バージョン固定置換」に分類
    local_replaces = []
    versioned_replaces = []
    for rep in gomod_json.get("Replace") or []:
        old = rep.get("Old") or {}
        new = rep.get("New") or {}
        old_path = old.get("Path", "")
        old_ver = old.get("Version", "")
        new_path = new.get("Path", "")
        new_ver = new.get("Version", "")
        reason = comments.get((old_path, old_ver), "")
        entry = {
            "old_path": old_path,
            "old_version": old_ver,
            "new_path": new_path,
            "new_version": new_ver,
            "reason": reason,
        }
        # 置換先バージョンが空、または ./ ../ / で始まる場合はローカル開発用のパス置換なので保護対象にする
        if not new_ver or new_path.startswith("./") or new_path.startswith("../") or new_path.startswith("/"):
            local_replaces.append(entry)
        else:
            versioned_replaces.append(entry)

    logger.info(
        "replace 分類完了: ローカル置換=%d件, バージョン固定置換=%d件",
        len(local_replaces),
        len(versioned_replaces),
    )

    # 4. 直接依存 (// indirect が付いていない require) をカウント
    direct_requires = []
    for req in gomod_json.get("Require") or []:
        # 間接依存は直接の更新対象にしないため、直接依存のみを数える
        if not req.get("Indirect", False):
            direct_requires.append({"path": req.get("Path", ""), "version": req.get("Version", "")})
    logger.info("直接依存モジュール数: %d件", len(direct_requires))

    # 5. `go list -m -u -json all` で各モジュールの最新バージョン有無を調査
    logger.info("`go list -m -u -json all` で更新可能な依存モジュールを確認中...")
    list_res = run_cmd(["go", "list", "-m", "-u", "-json", "all"], cwd=str(repo), env=env)
    updatable_direct = []
    list_errors = []
    # 一部モジュールの取得に失敗しても他の解析結果は有効なことがあるため、終了せず警告だけ残して続行する
    if list_res.returncode != 0:
        err_msg = list_res.stderr.strip()
        logger.warning("`go list` 実行時に一部エラーが発生しました: %s", err_msg)
        list_errors.append(err_msg)

    if list_res.stdout.strip():
        for mod in parse_stream_json(list_res.stdout):
            # 自モジュール本体や間接依存は直接更新の対象外なので読み飛ばす
            if mod.get("Main") or mod.get("Indirect"):
                continue
            upd = mod.get("Update")
            # 新しいバージョンが公開されている（Update 情報がある）モジュールだけを候補に積む
            if upd:
                updatable_direct.append(
                    {
                        "path": mod.get("Path", ""),
                        "current": mod.get("Version", ""),
                        "update": upd.get("Version", ""),
                        "replaced": bool(mod.get("Replace")),
                    }
                )

    logger.info("解析完了: 更新可能な直接依存=%d件", len(updatable_direct))

    # 最終結果を JSON として stdout に出力
    result = {
        "repo_dir": str(repo),
        "module": module_path,
        "go_version": go_version,
        "direct_requires_count": len(direct_requires),
        "local_replaces": local_replaces,
        "versioned_replaces": versioned_replaces,
        "updatable_direct": updatable_direct,
        "list_errors": list_errors,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
