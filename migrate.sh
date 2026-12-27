#!/usr/bin/env bash
# 設定檔遷移（Linux）：用目前範本重新生成 ~/.turmo-report.ini，
# 舊值搬過去、舊檔更名備份。--check 只預覽不動檔案。
# 用法：bash migrate.sh [--check]
set -e
cd "$(dirname "$0")"
python3 migrate.py "$@"
