#!/usr/bin/env bash
set -euo pipefail

# Claude Code Stop hook:
# カレントディレクトリが Go プロジェクトで、.go / go.mod / go.sum に変更がある場合に
# go vet ./... と go test ./... を実行し、失敗時は exit 2 で修正を促す。

INPUT=""
if [ ! -t 0 ]; then
  INPUT="$(cat)"
fi

if [ -n "$INPUT" ] && command -v python3 >/dev/null 2>&1; then
  SHOULD_SKIP="$(printf '%s' "$INPUT" | python3 -c '
import json, sys
try:
    data = json.load(sys.stdin)
except Exception:
    print("false")
    sys.exit(0)
if data.get("stop_hook_active") is True:
    print("true")
    sys.exit(0)
msg = data.get("last_assistant_message") or ""
if "[NEED_USER_INPUT]" in msg:
    print("true")
    sys.exit(0)
print("false")
')"
  if [ "$SHOULD_SKIP" = "true" ]; then
    exit 0
  fi
fi

if [ ! -f "go.mod" ]; then
  exit 0
fi

CHANGED="$(git status --porcelain 2>/dev/null || true)"
if [ -z "$CHANGED" ]; then
  exit 0
fi

if ! printf '%s\n' "$CHANGED" | grep -qE '(\.go|go\.mod|go\.sum)$'; then
  exit 0
fi

FAILED=0

if ! output="$(go vet ./... 2>&1)"; then
  echo "Stop hook verification failed: go vet ./..." >&2
  echo "$output" | tail -n 60 >&2
  FAILED=1
fi

if ! output="$(go test ./... 2>&1)"; then
  echo "Stop hook verification failed: go test ./..." >&2
  echo "$output" | tail -n 60 >&2
  FAILED=1
fi

if [ "$FAILED" -ne 0 ]; then
  echo "Go プロジェクトの vet / test が通っていません。修正してから再完了してください。" >&2
  exit 2
fi

exit 0
