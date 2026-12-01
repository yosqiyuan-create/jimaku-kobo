#!/bin/bash
# ダブルクリックで字幕工房をセットアップします（Mac）
cd "$(dirname "$0")" || exit 1
PY=""
for c in python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)'; then PY="$c"; break; fi
done
if [ -z "$PY" ]; then
  echo "Python 3.10 以上が見つかりません。https://www.python.org/downloads/ から入れてください。"
  read -r -p "Enter で閉じます"; exit 1
fi
"$PY" install.py "$@"
read -r -p "Enter で閉じます"
