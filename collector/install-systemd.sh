#!/usr/bin/env bash
# 在 VM 上把 collector 裝成 systemd 服務（開機自啟、失敗自動重啟）。
# 用法（VM 專案根目錄）：bash collector/install-systemd.sh
# token 直接讀 ~/.turmo-token 寫進環境檔，不用手貼、也不會印出來。
set -euo pipefail

COLLECTOR_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$COLLECTOR_DIR")"
ENV_FILE="$HOME/.turmo-collector.env"
TOKEN_FILE="$HOME/.turmo-token"
UNIT_NAME="turmo-collector"

UV="$(command -v uv || true)"
if [ -z "$UV" ] && [ -x "$HOME/.local/bin/uv" ]; then
  UV="$HOME/.local/bin/uv"
fi
if [ -z "$UV" ]; then
  echo "找不到 uv，先確認 uv 裝在哪（which uv）再重跑。" >&2
  exit 1
fi

# 1) 環境檔：token 沿用既有的 ~/.turmo-token，跟 PC config.ini 那串一致。
#    找不到就停下來，不要自己新產生，否則 PC 那邊會對不上變 401。
if [ -s "$TOKEN_FILE" ]; then
  TOKEN="$(tr -d '[:space:]' < "$TOKEN_FILE")"
  printf 'RELAY_TOKEN=%s\n' "$TOKEN" > "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  echo "環境檔已寫好：$ENV_FILE（token 取自 $TOKEN_FILE，未顯示）"
elif [ -s "$ENV_FILE" ]; then
  TOKEN="$(sed -n 's/^RELAY_TOKEN=//p' "$ENV_FILE" | tr -d '[:space:]')"
  echo "沿用既有環境檔：$ENV_FILE"
else
  echo "找不到 $TOKEN_FILE，也沒有 $ENV_FILE。" >&2
  echo "先確認早上啟動 collector 用的 token 存在哪，存成 $TOKEN_FILE 再重跑；" >&2
  echo "不要新產生一串，PC config.ini 裡那串會對不上。" >&2
  exit 1
fi

# 2) 先把相依套件同步好，服務啟動時用 --no-sync，不在開機時連網解析。
(cd "$PROJECT_DIR" && "$UV" sync)

# 3) 依實際使用者/路徑/uv 位置產生 unit，不用手改範本。
UNIT_TMP="$(mktemp)"
trap 'rm -f "$UNIT_TMP"' EXIT
cat > "$UNIT_TMP" <<EOF
[Unit]
Description=TURMO agent status collector (FastAPI)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$USER
WorkingDirectory=$COLLECTOR_DIR
EnvironmentFile=$ENV_FILE
Environment=PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin
ExecStart=$UV run --no-sync uvicorn app:app --host 0.0.0.0 --port 8765
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

# 4) 手動跑的那支舊 uvicorn 還占著 8765 的話先停掉，
#    不然 systemd 版會 bind 失敗一直重啟，舊版還繼續回 404 很難查。
#    只停 cmdline 明確是 uvicorn app:app 的程序，其他占埠的就報錯停下。
if systemctl is-active --quiet "$UNIT_NAME" 2>/dev/null; then
  echo "$UNIT_NAME 已在跑，稍後直接 restart 換新版。"
else
  OLD_PIDS="$(pgrep -f 'uvicorn app:app' || true)"
  if [ -n "$OLD_PIDS" ]; then
    echo "停掉手動啟動的舊 uvicorn（PID: $OLD_PIDS）"
    # shellcheck disable=SC2086
    kill $OLD_PIDS
    for _ in 1 2 3 4 5; do
      pgrep -f 'uvicorn app:app' >/dev/null || break
      sleep 1
    done
  fi
  if ss -ltn 2>/dev/null | grep -q ':8765 '; then
    echo "8765 還被其他程序占著，先看是誰：ss -ltnp | grep 8765" >&2
    exit 1
  fi
fi

# 5) 安裝並啟動。
sudo cp "$UNIT_TMP" "/etc/systemd/system/$UNIT_NAME.service"
sudo systemctl daemon-reload
sudo systemctl enable "$UNIT_NAME" >/dev/null
sudo systemctl restart "$UNIT_NAME"

# 6) 本機驗證三條路由都通（只印 HTTP 狀態，不印 token 和內容）。
for path in /health /state /agents /agents/state; do
  code="000"
  for _ in 1 2 3 4 5; do
    code="$(curl -s -o /dev/null -w '%{http_code}' \
      -H "X-Relay-Token: $TOKEN" "http://127.0.0.1:8765$path" || echo 000)"
    [ "$code" = "200" ] && break
    sleep 1
  done
  echo "GET $path -> $code"
  if [ "$code" != "200" ]; then
    echo "沒通，看 log：journalctl -u $UNIT_NAME -n 30 --no-pager" >&2
    exit 1
  fi
done

echo "完成：$UNIT_NAME 已啟用（開機自啟）。外部再跑 PC 的 test_tunnel.ps1 驗 Tunnel 那段。"
