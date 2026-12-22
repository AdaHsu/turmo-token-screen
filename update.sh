#!/usr/bin/env bash
# 更新 collector（Linux）：解壓新包後在專案根目錄跑 bash update.sh
# 只管 collector：同步套件、重啟 systemd 服務、驗證活著。
# hooks 回報是另一件事，更新 report.py 請重跑 bash init.sh。
set -e
cd "$(dirname "$0")"
uv sync
sudo systemctl restart turmo-collector
sleep 2
systemctl is-active turmo-collector && echo "collector OK"
