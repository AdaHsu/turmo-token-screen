# TURMO 三家 Agent 狀態螢幕

Claude Code / Codex / Antigravity 三家 agent 正在做什麼（含 sub agent、等待確認、額度），顯示在 TURMO/Turing 3.5" USB 螢幕（320×480）。螢幕不綁 VM：插哪台 PC 就在哪台顯示，可帶去辦公室。

設計思路見 [DESIGN.md](DESIGN.md)。

## 快速開始

VM（agent 登入處）：解壓後 `bash collector/install-systemd.sh` 裝 collector，`bash init.sh` 接三家 hooks，之後更新跑 `bash update.sh`。

PC（插螢幕處）：複製 `client/config.example.ini` 成 `config.ini` 填 token，`uv run python client/live.py`；或跑 `package.cmd` 打成 `dist\turmo-client.exe`。

---

# TURMO 三家 Agent 生產線顯示（骨架）

Claude Code / Codex / Antigravity 三家 agent 的運轉狀態（生產線形式，含 sub agent 工站與交付）與訂閱額度，顯示在 TURMO/Turing 3.5" USB 螢幕（320×480）。
螢幕不綁 VM：插哪台 PC 就在哪台顯示，可帶去辦公室。

## 架構

```
VM（常開，已登入三家 agent）
  collector/  每 5 分鐘收集三家額度 → 正規化 JSON → 存歷史
  server      經 Cloudflare Tunnel + Access service token 提供 JSON
        │  HTTPS（service token 驗證）
隨身 client（家裡 PC / 辦公室 PC，免安裝、不存憑證）
  client/     拿 JSON → 畫 320×480 圖 → 送畫面到 USB 螢幕
```

## 資料來源

| 家 | 來源 | 備註 |
|---|---|---|
| Antigravity | `agy usage --json`（官方 CLI 1.5.22+） | 兩組額度池（Gemini、Claude/GPT），各 5h/每週 |
| Claude Code | `api.anthropic.com/api/oauth/usage`（未公開） | 只讀 VM 上既有 OAuth 登入，不寫憑證；輪詢 ≥5 分鐘 |
| Codex | `chatgpt.com/backend-api/wham/usage`（未公開） | 視窗以長度判斷（18000s/604800s），不認位置 |
| 三家本地檔案 | session log 解析（第二階段） | 已消耗 token 明細，訂閱額度只有百分比 |

單家抓取失敗只灰掉那一區，其他照常；右上角顯示資料新鮮度。

## 開工前驗證（在 VM 上跑一支就好）

```
uv sync
uv run python vm_check.py
```

一次輸出三家版本、`agy usage --json` 欄位形狀、Claude/Codex 登入方式
（訂閱或 API key），以及生產線狀態偵測需要的形狀：最新主 session 的
事件類型與 tool 名、subagent 檔案數量與新鮮度、Antigravity 本地狀態
落點。輸出已脫敏：不含 token/key/email 的值，也不印 prompt、回覆、
檔案路徑或專案名，可直接整段貼回聊天室。
螢幕 USB ID（已知型號 1a86:5722）要在插著螢幕的那台 PC 上看，同一支
腳本在那台跑也會印 USB ID 列表。

## 狀態

骨架階段：收集器三家 parser、JSON schema、server、client 畫圖已就位，
欄位對應需依 VM 上實際輸出微調（見 collector/parsers.py 的 TODO）。
送畫面（client/screen.py）已依 Rev A 系協定（1a86:5722、115200、RGB565）
實作，2026-12-20 已在 Hsu 的 PC（COM6、序號 USB35INCHIPSV2）實機
驗證可運作，生產線示範 client/demo.py 假資料循環播放正常。
套件一律用 uv 管理（uv sync / uv run），不用 pip。

## 螢幕點亮測試（免 VM）

螢幕插電不亮是正常的，沒有開機畫面，要軟體送圖。在插著螢幕的 PC：

```
uv sync
uv run python client/test_screen.py
```

自動找 1a86:5722 送一張三家測試版面。沒亮/花屏/找不到埠，
把輸出整段貼回聊天室判讀（線、協定版本、或硬體 revision）。

## Tunnel token 設定

1. Cloudflare Zero Trust → Access → Service Auth：建一組 service token，
   Access policy 只允許該 token 存取中繼網址。
2. VM 上跑 `uv run python collector/gen_token.py` 產生中繼 token，
   設為 server 環境變數 `RELAY_TOKEN`。
3. PC client：複製 `client/config.example.ini` 成 `config.ini`，
   填 Tunnel 網址、CF service token ID/secret、中繼 token。
   `config.ini` 不要進版控；辦公室 PC 只存這三個 token，不存 AI 憑證。
4. 驗證：`uv run python client/client.py --preview --once` 存 preview.png 看版面。

## VM collector 交給 systemd（2026-12-20）

外部入口 `https://state.adahsu.net/agents`（Tunnel 路徑前綴，之後同 hostname
可掛其他服務）；collector 三條路由 `/state`（內網）、`/agents`、`/agents/state`
回同一份資料。VM 上裝成服務：

```
bash collector/install-systemd.sh
```

腳本會：從 `~/.turmo-token` 寫 `~/.turmo-collector.env`（不用手貼 token、
找不到就停下不新產生，免得跟 PC config.ini 對不上）、`uv sync` 後以
`uv run --no-sync` 啟動、停掉手動跑的舊 uvicorn（占著 8765 會讓 systemd 版
bind 失敗重啟迴圈、舊版還繼續回 404）、依實際使用者/路徑產生 unit、
enable + restart，最後本機驗 `/health`、`/state`、`/agents`、`/agents/state`
都回 200。外部驗證在 PC 跑 `.\client\test_tunnel.ps1`（讀 config.ini）。
