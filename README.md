# TURMO 三家 Agent 狀態螢幕

Claude Code / Codex / Antigravity 三家 agent 正在做什麼——工作、等你確認、sub agent、額度——顯示在一顆 TURMO/Turing 3.5" USB 螢幕（320×480）上，瞄一眼就懂。螢幕不綁任何機器：插哪台 PC 就在哪台顯示，可以帶去辦公室。

![辦公室模式](docs/office-mode.png)

## 這顆螢幕是什麼

TURMO 是 Turing Smart Screen 這一系的 3.5" USB 小螢幕（320×480 IPS，USB-C 一條線供電加傳資料），原廠把它當 PC 健康監控賣：配原廠 USB Monitor 軟體顯示 CPU／GPU 溫度與使用率、RAM、硬碟、網路速度，很多人塞進透明機殼裡當裝飾兼監控。

重點是它**不是真正的螢幕**：對電腦來說它是一個 USB 序列裝置（USB ID `1a86:5722`），沒有 HDMI、不用顯示卡輸出，要有軟體主動把畫面一幀一幀送過去才有東西顯示。**只插著不亮是正常的**，不是壞掉。這個專案做的就是把原廠軟體換成自己的 client，送的畫面從 PC 溫度變成三家 agent 的辦公室。

硬體版本要注意：本專案用的是 Rev A 協定（115200 serial、RGB565 分段送圖）。市面上有較新的 V1.1 硬體，協定不同、還沒支援——跑 `client/test_screen.py` 亮不亮就是最快的版本確認。

兩種顯示模式，設定檔 `[display] mode` 切換：

- **辦公室**（橫式 480×320，上圖）：一個大辦公室 5×3，三家各一排，每排 4 張統一大小的座位 + 第 5 格該家自己的「+x 後面忙碌」（第 5 人起計數）。多個 session 和 sub agent 一人一張座位、標籤兩行顯示各自在做什麼與「@帳號 剩餘%」——使用額度留在工程師標示上，以帳號分、不以地點分（沒填帳號才退回位置代號），上方圖例只標三家名字；每排第一格是主工程師（照原主管狀態規則），第一個 session 閒置逾 10 分鐘就移出、第二個升主工程師，一定有一個主工程師。全員白襯衫紅領帶，頭色用 Okabe-Ito 色盲友善色盤分家（Claude 橘、Codex 天藍、Antigravity 黃）。等待顯示「等你!」；閒置未滿 5 分鐘待命中（人在桌前），滿 5 分鐘抽一個固定標籤：翹班中／上廁所／請假了／發呆中／買咖啡（發呆人在桌前，其餘離席）。等你的人瞪著你看，閒置的人閉目養神（- -）；等你滿 10 分鐘就在座位上睡著了（U U，人還在、不是空位），之後定格到被派工為止，working 不逾期。桌子顏色配合各家頭色，空桌也看得出是誰翹班。Ctrl+C 送最後一幀：全員下班了。
- **生產線**（直式 320×480）：每家一條產線，機器 + 輸送帶、狀態燈、sub agent 小工站、額度當燃料、交付包裹。

<img src="docs/production-mode.png" width="320" alt="生產線模式">

設計思路、資料來源與已知限制見 [DESIGN.md](DESIGN.md)。

## 架構

```
收集端（agent 登入的常開機器，家裡 VM 或 Windows PC）
  collector/  FastAPI：額度（快取 5 分鐘）+ 狀態（hooks 事件優先，檔案掃描兜底）
              GET /state、POST /hook
        │  Cloudflare Tunnel + Access service token + relay token
顯示端（插螢幕的 PC，家裡或辦公室）
  client/     每 5 秒抓 JSON → 畫圖 → 送畫面到 USB 螢幕
              只存 tunnel/relay token，不存任何 AI 帳號憑證
```

螢幕本身是 USB serial 裝置（USB ID `1a86:5722`，Rev A 協定，115200，RGB565 分段送），插著不會自己亮，要 host PC 軟體一幀一幀送圖。

## 快速開始

套件一律用 [uv](https://docs.astral.sh/uv/) 管理。四支工具各做一件事，Linux／Windows 都有：

| | Linux | Windows | 做什麼 |
|---|---|---|---|
| init | `bash init.sh` | `init.cmd` | 註冊三家 hooks 回報、複製 report.py 到 `~/.turmo/`、建立 `.turmo-report.ini`（不存在時）。重複跑安全，更新 report.py 也重跑它 |
| update | `bash update.sh` | `update.cmd` | 更新 collector：同步套件並重啟 |
| doctor | `bash doctor.sh` | `doctor.cmd` | 連線診斷，不改設定：ini、TCP、HTTP、三家 Hello、hooks 是否真的跑得起來 |
| migrate | `bash migrate.sh` | `migrate.cmd` | 設定檔遷移到新範本，舊值搬過去、舊檔更名保存；`--check` 只預覽 |

收集端（agent 登入的常開機器，VM 或 Windows PC）第一次：

```bash
uv sync
# 1) 產生 relay token（client 與其他主機連 collector 時驗證用），只存檔案、不印出來
uv run python collector/gen_token.py > ~/.turmo-token
chmod 600 ~/.turmo-token
# 2) collector 裝成 systemd 服務（開機自啟；token 自動寫進 ~/.turmo-collector.env）
bash collector/install-systemd.sh
# 3) 這台的 agent 也要被收集：裝 hooks 回報
bash init.sh
```

init 後把 `~/.turmo-report.ini` 的 `[report] place` 填這台的地點（例如 `VM`），畫面第二行才會顯示 `@VM 82%`；帳號與 plan 自動從登入資料拿，不用填。Windows 當收集端則把 token 存成 `%USERPROFILE%\.turmo-token`，跑 `server.cmd`（前台執行）與 `init.cmd`。

顯示端（插螢幕的 PC）：

```powershell
Copy-Item client\config.example.ini config.ini   # 填 url 與 token
uv run python client\client.py
```

或跑 `package.cmd` 打成單檔 `dist\turmo-client.exe`，設定檔放 exe 旁邊。client 執行中輸入 `snapshot` + Enter 可把目前畫面存成正向 PNG。

其他主機也有 agent 在跑時，每台跑一次 init 就好：它只裝 hooks 回報狀態與額度到中央 collector，同一家跨主機 session 坐同一排。Codex 的 hooks 要在該主機 `/hooks` 裡信任才會跑。細節見 [DESIGN.md](DESIGN.md)。

只想先看螢幕會不會亮（免收集端）：

```powershell
uv run python client\test_screen.py   # 自動找螢幕送一張測試版面
uv run python client\demo.py          # 生產線假資料示範，真送畫面
```

## 設定

三個設定檔，各管一端：

| 設定檔 | 路徑 | 誰讀 | 內容 | 何時改 |
|---|---|---|---|---|
| `.turmo-collector.env` | VM 家目錄 `~/.turmo-collector.env` | collector（systemd `EnvironmentFile`） | 一行 `RELAY_TOKEN=...`，驗證連進來的人 | 不用手改，`install-systemd.sh` 從 `~/.turmo-token` 自動寫；換 token 時才動 |
| `.turmo-report.ini` | 每台有 agent 的主機家目錄 `~/.turmo-report.ini`（Windows `%USERPROFILE%\.turmo-report.ini`） | 該主機的 `report.py`（hooks 回報端） | `[report]` url／token（VM 本機留空走本機）、`[claude]`／`[codex]`／`[antigravity]` 各自的 `account`、`keep_hook_content = yes/no`（是否在本機留下該家 hook 原始內容，預設 no）與 `hook_content_path`（該家存檔路徑，留空用預設）；`host` 留空取主機名稱 | 新增主機、換帳號時；範本 `hooks/.turmo-report.example.ini` |
| `config.ini`（或 `turmo-client.ini`） | 插螢幕的 PC，exe／程式旁邊 | 螢幕 client | `[vm]` collector url＋Access／relay token、`[display]` 模式／三排順序／方向 | 換連線方式或顯示偏好時；範本 `client/config.example.ini` |


`config.ini`（不要進版控）範本見 `client/config.example.ini`：

- `[vm]`：`url`（外部走 Tunnel `https://<your-tunnel-host>/agents`，內網直連 `http://<vm-ip>:8765/state`）、Cloudflare Access service token 的 id/secret、relay token（收集端 `uv run python collector/gen_token.py` 產生）。
- `[display]`：`mode = office|production`、`main`／`sub1`／`sub2` 指定三排順序、`orientation = normal|flipped`（畫面正的／倒的，依電源線方向選）。

設定檔搜尋順序：作業目錄 → 程式檔所在目錄 → `client/`；檔名先找跟執行檔同名的 ini，再找 `config.ini`。啟動時會印出實際讀到的設定檔與連線目標。外部連線驗證在 PC 跑 `.\client\test_tunnel.ps1`（直接讀 config.ini，不用手貼 token）。

## 安全模型

- 辦公室 PC 只存 tunnel/relay token，拿不到任何 AI 帳號憑證；AI 登入只留在收集端。
- 三層驗證：Tunnel 是傳輸，Access service token 是身分門（policy 必須是 Service Auth，不是 Allow），relay token 是 collector 自己的第二道驗證。
- hooks 只送事件類型與工具名，不送 prompt 內容。各家 `keep_hook_content = yes` 時，hook 收到的原始內容只寫該家 `hook_content_path` 指定的本機檔案、不送 collector；內容可能含 prompt、工具輸入/輸出，只在除錯時開，預設關。
- 額度來自各家未公開端點（Antigravity 用官方 `agy usage --json`），只讀收集端既有登入、輪詢 ≥5 分鐘；端點可能隨版本失效，單家失敗只灰掉那一區（collector 在 systemd 下 PATH 不含 `~/.local/bin`，程式會自己去那裡找 `agy`；抓不到的原因會帶在 `/state` 的 `quotas[].error`，不再靜默變空）。

## 狀態

2026-12-20 已在實機跑通：辦公室模式經 https（Tunnel + Access）在家與辦公室 PC 都能顯示，hooks 即時狀態已接上三家。跨家交付偵測已做：hook 看 Bash 指令呼叫哪家（只送對象名），顯示「交付給 X／等 X 回覆」。

## 顯示電源

client console 輸入 `off` 手動關閉顯示、`on` 開啟（手動關後舊工作不喚醒、有新工作進來會自動亮）。全員閒置或睡著滿 `[display] auto_off_minutes`（預設 10 分鐘，0=停用）自動關閉；等你的人先等滿 10 分鐘睡著，之後再計這 10 分鐘。有人開始工作或變成等你時自動亮回來，額度與時鐘變化不喚醒。

## PlanUsage

collector 收集的各帳號額度也可以成為 [PlanUsage](https://github.com/AdaHsu/PlanUsage)（ESP32 額度顯示裝置）的 provider，讓它不用在裝置上存各家憑證。詳參 PlanUsage repo。
