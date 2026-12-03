#!/usr/bin/env python3
"""互換バージョン特定スクリプト（二分探索）。

指定された Go モジュールについて、現在のローカル Go バージョン（GOTOOLCHAIN=local）で
利用可能な「最新の互換バージョン」と「最初に非互換となる境界バージョン」を二分探索で特定する。

※ 注意:
  - 全バージョンを先頭から順番に試すと時間がかかるため、まず最新版を試し、
    非互換だった場合のみ二分探索で境界を絞り込む。
  - 最終結果は JSON 形式で標準出力 (stdout) に出力するため、
    進捗・探索ログはすべて標準エラー出力 (stderr) に出力する。
"""

import argparse
import json
import logging
import os
import re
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

# Go のエラーメッセージから要求 Go バージョン (例: "requires go >= 1.24.0") を抜き出す正規表現
REQ_GO_RE = re.compile(r"requires\s+go\s*>=\s*([0-9]+\.[0-9]+(?:\.[0-9]+)?)")


def check_version(module, version, cwd, env):
    """指定モジュール@バージョンが現在の Go でダウンロード（解決）可能かを検証する。

    戻り値: (成功したか: bool, 失敗時の要求 Go バージョンまたはエラー文字列: str)
    """
    res = subprocess.run(
        ["go", "mod", "download", "-json", f"{module}@{version}"],
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    err_text = res.stderr.strip()

    # `go mod download -json` は終了コードだけでなく JSON 内の Error フィールドにも失敗理由が入ることがあるため両方確認する
    if res.stdout.strip():
        try:
            data = json.loads(res.stdout)
            if data.get("Error"):
                err_text = data["Error"]
            elif res.returncode == 0:
                return True, ""
        except Exception:
            if res.returncode == 0:
                return True, ""
    elif res.returncode == 0:
        return True, ""

    # 失敗理由から "requires go >= X.Y" を抽出できればそのバージョン番号を返す
    err = err_text or res.stdout.strip()
    m = REQ_GO_RE.search(err)
    req_go = m.group(1) if m else ""
    return False, req_go or err


def main():
    parser = argparse.ArgumentParser(description="Find latest compatible version via binary search.")
    parser.add_argument("module", help="Module path (e.g. golang.org/x/sync)")
    parser.add_argument("--repo-dir", default=".", help="Target Go repository directory")
    args = parser.parse_args()

    repo = str(Path(args.repo_dir).resolve())
    # Go ツールチェーンの自動アップグレードを防ぎ、ローカル環境基準で互換性を判定する
    env = os.environ.copy()
    env["GOTOOLCHAIN"] = "local"

    # 1. 利用可能な全バージョン一覧を昇順で取得する
    #    出力形式は `<module> v0.1.0 v0.2.0 ...` となるため、先頭のモジュール名を除いたものをリストにする
    logger.info("モジュール %s のバージョン一覧を取得中...", args.module)
    ver_res = subprocess.run(
        ["go", "list", "-m", "-versions", args.module],
        cwd=repo,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if ver_res.returncode != 0:
        err_msg = ver_res.stderr.strip()
        logger.error("バージョン一覧の取得に失敗しました: %s", err_msg)
        print(json.dumps({"error": err_msg}, ensure_ascii=False))
        sys.exit(1)

    tokens = ver_res.stdout.strip().split()
    versions = tokens[1:] if len(tokens) > 1 else []
    if not versions:
        logger.error("モジュール %s のバージョンが見つかりませんでした", args.module)
        print(json.dumps({"module": args.module, "error": "no versions found"}, ensure_ascii=False))
        sys.exit(1)

    logger.info("取得バージョン数: %d件 (%s 〜 %s)", len(versions), versions[0], versions[-1])

    # 2. まず最新バージョン (末尾) で互換性を確認する
    logger.info("最新バージョン %s の互換性を確認中...", versions[-1])
    ok_latest, err_latest = check_version(args.module, versions[-1], repo, env)
    # 最新版がそのまま使えるなら replace による固定は不要なので、二分探索をスキップして終了する
    if ok_latest:
        logger.info("最新バージョン %s は互換性あり (replace 不要)", versions[-1])
        print(
            json.dumps(
                {
                    "module": args.module,
                    "latest_compatible": versions[-1],
                    "first_incompatible": None,
                    "required_go": None,
                    "replace_needed": False,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return

    logger.info("最新バージョン %s は非互換 (%s)。二分探索で互換境界を特定します...", versions[-1], err_latest)

    # 3. 二分探索で「互換性のある最大インデックス」と「非互換になる最小インデックス」を求める
    low, high = 0, len(versions) - 1
    best_idx = -1
    first_bad_idx = len(versions) - 1
    first_bad_req = err_latest

    while low <= high:
        mid = (low + high) // 2
        candidate = versions[mid]
        ok, req_info = check_version(args.module, candidate, repo, env)
        # 互換性があればさらに新しい側を、非互換ならより古い側に境界があるはずなので探索範囲を狭める
        if ok:
            logger.info("  [OK] %s は互換性あり", candidate)
            best_idx = mid
            low = mid + 1
        else:
            logger.info("  [NG] %s は非互換 (%s)", candidate, req_info)
            first_bad_idx = mid
            first_bad_req = req_info
            high = mid - 1

    latest_compat = versions[best_idx] if best_idx >= 0 else None
    first_incompat = versions[first_bad_idx]

    # 非互換理由が Go バージョン番号として抽出できた場合のみ、go.mod 用の定型コメント案を作る
    suggested_comment = ""
    if re.match(r"^[0-9]+\.[0-9]+", first_bad_req):
        suggested_comment = f"{first_incompat}以上はgo{first_bad_req}以上が必要"

    logger.info(
        "探索完了: 最新互換=%s, 最初の非互換=%s (理由: %s)",
        latest_compat,
        first_incompat,
        first_bad_req,
    )

    # 最終結果を JSON として stdout に出力
    print(
        json.dumps(
            {
                "module": args.module,
                "latest_compatible": latest_compat,
                "first_incompatible": first_incompat,
                "required_go": first_bad_req,
                "replace_needed": True,
                "suggested_comment": suggested_comment,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
