#!/usr/bin/env python3
"""replace-sync.json 生成スクリプト。

go.mod の replace 設定と行末コメント（固定理由）を読み取り、
管理簿スプレッドシートへの取り込み用 JSON ファイル（デフォルト: replace-sync.json）を生成する。

※ 注意:
  - ローカルパス置換（./libs/... 等）は管理簿のバージョン固定対象外のため自動的に除外する。
  - 出力先パスと件数を標準出力 (stdout) に JSON で出力するため、
    進捗ログやエラーログはすべて標準エラー出力 (stderr) に出力する。
"""

import argparse
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

from analyze_gomod import parse_replace_comments

# 標準出力 (JSON) を汚染しないよう、ログは必ず stderr に出力する
logging.basicConfig(
    level=logging.INFO,
    format="[%(levelname)s] %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger(__name__)


def main():
    parser = argparse.ArgumentParser(description="Generate replace-sync.json from go.mod.")
    parser.add_argument("repo_dir", nargs="?", default=".", help="Target Go repository directory")
    parser.add_argument("--service", required=True, help="Service name (e.g. parservice, pardummy, paroptools)")
    parser.add_argument("--output", default="", help="Output JSON file path (default: <repo_dir>/replace-sync.json)")
    args = parser.parse_args()

    repo = Path(args.repo_dir).resolve()
    gomod_path = repo / "go.mod"
    logger.info("replace-sync.json の生成を開始します (service=%s, go.mod=%s)", args.service, gomod_path)

    if not gomod_path.is_file():
        logger.error("go.mod が見つかりません: %s", gomod_path)
        print(json.dumps({"error": f"go.mod not found at {gomod_path}"}, ensure_ascii=False))
        sys.exit(1)

    # ローカルの Go バージョンで `go mod edit -json` を実行する
    env = os.environ.copy()
    env["GOTOOLCHAIN"] = "local"

    logger.info("`go mod edit -json` で replace エントリを取得中...")
    res = subprocess.run(
        ["go", "mod", "edit", "-json"],
        cwd=str(repo),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if res.returncode != 0:
        err_msg = res.stderr.strip()
        logger.error("`go mod edit -json` が失敗しました: %s", err_msg)
        print(json.dumps({"error": err_msg}, ensure_ascii=False))
        sys.exit(1)

    gomod_json = json.loads(res.stdout)
    # `go mod edit -json` には行末コメントが含まれないため、生テキストから別途抽出する
    comments = parse_replace_comments(gomod_path.read_text(encoding="utf-8"))

    data = []
    skipped_local = 0
    for rep in gomod_json.get("Replace") or []:
        old = rep.get("Old") or {}
        new = rep.get("New") or {}
        old_path = old.get("Path", "")
        old_ver = old.get("Version", "")
        new_path = new.get("Path", "")
        new_ver = new.get("Version", "")

        # ローカルパス置換（./libs/... 等）は開発環境固有の設定であり、管理簿のバージョン固定対象外のため除外する
        if not new_ver or new_path.startswith("./") or new_path.startswith("../") or new_path.startswith("/"):
            skipped_local += 1
            logger.debug("ローカル置換をスキップ: %s => %s", old_path, new_path)
            continue

        reason = comments.get((old_path, old_ver), "")
        data.append(
            {
                "module": old_path,
                "version": new_ver,
                "reason": reason,
            }
        )

    payload = {
        "service": args.service,
        "data": data,
    }

    out_path = Path(args.output).resolve() if args.output else (repo / "replace-sync.json")
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    logger.info(
        "生成完了: %s (出力件数=%d件, ローカル置換除外=%d件)",
        out_path,
        len(data),
        skipped_local,
    )

    # 実行結果サマリーを JSON として stdout に出力
    print(json.dumps({"output": str(out_path), "count": len(data)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
