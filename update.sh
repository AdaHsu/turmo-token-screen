#!/usr/bin/env bash
# VM 更新：解壓新包後在專案根目錄跑 bash update.sh
# hooks 設定不用重跑：init.sh 註冊的是專案裡的 hooks/report.py，
# 解壓覆蓋就更新了；若 hooks 註冊的是 ~/.turmo/report.py 那份複本，
# 這裡順手一起更新，兩種註冊方式都不用重跑 init。
set -e
cd "$(dirname "$0")"
if [ -f "$HOME/.turmo/report.py" ]; then
  cp hooks/report.py "$HOME/.turmo/report.py"
  echo "hooks report.py 已更新（~/.turmo/report.py）"
fi
if [ ! -f "$HOME/.turmo-report.ini" ]; then
  cp hooks/.turmo-report.example.ini "$HOME/.turmo-report.ini"
  chmod 600 "$HOME/.turmo-report.ini"
  echo "已建立 ~/.turmo-report.ini（範本複製），記得填三家 account"
fi
if ! grep -qsE '^[[:space:]]*account(_[a-z_]+)?[[:space:]]*=[[:space:]]*[^[:space:]]' \
     "$HOME/.turmo-report.ini"; then
  echo "提醒：~/.turmo-report.ini 還沒填 account，VM 工程師標示會顯示位置代號而不是 @帳號"
  echo "  VM 本機格式：[claude] [codex] [antigravity] 三個 section 各填 account，host 不用設（範例 hooks/.turmo-report.example.ini）"
fi
uv sync
sudo systemctl restart turmo-collector
sleep 2
systemctl is-active turmo-collector && echo "collector OK"
