#!/usr/bin/env bash
# VM 更新：解壓新包後在專案根目錄跑 bash update.sh
set -e
uv sync
sudo systemctl restart turmo-collector
sleep 2
systemctl is-active turmo-collector && echo "collector OK"
