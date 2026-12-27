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
              GET /state、POST /hook；PlanUsage 單帳號 API：
              GET /plan-usage/accounts（探索，只回 metadata）、
              GET /plan-usage/accounts/{id}（只回該帳號 5h/每週剩餘%）
        │  Cloudflare Tunnel + Access service token + relay token
顯示端（插螢幕的 PC，家裡或辦公室）
  client/     每 5 秒抓 JSON → 畫圖 → 送畫面到 USB 螢幕
              只存 tunnel/relay token，不存任何 AI 帳號憑證
```

螢幕本身是 USB serial 裝置（USB ID `1a86:5722`，Rev A 協定，115200，RGB565 分段送），插著不會自己亮，要 host PC 軟體一幀一幀送圖。

## 快速開始

套件一律用 [uv](https://docs.astral.sh/uv/) 管理。

兩件事分開，各有 Linux／Windows 版本：

| | Linux | Windows | 做什麼 |
|---|---|---|---|
| init | `bash init.sh` | `init.cmd` | hooks 回報初始化：註冊三家 hooks、複製 report.py 到 `~/.turmo/`、`.turmo-report.ini` 不存在時從範本建立。重複跑安全，report.py 更新也重跑它；會清掉舊版指向專案資料夾 `hooks/report.py` 的重覆 turmo 註冊，每個事件只留一支 `~/.turmo/report.py`，其他人的 hook 不動。最後會打招呼回報三家帳號並印出送達與否，送不到就檢查 ini 的 url/token |
| update | `bash update.sh` | `update.cmd` | collector 更新：解壓新包覆蓋後同步套件並重啟 collector（Windows 是同步後自己重開 `server.cmd`） |
| doctor | `bash doctor.sh` | `doctor.cmd` | 連線診斷（不改設定）：一步步檢查 ini 解析、TCP 連通（refused／timeout／DNS 分開講）、`GET /state`（401 token、403 Access、404 路徑）、三家 Hello 送達、PlanUsage 探索清單＋抽查第一個帳號的單帳號查詢（`doctor.cmd antigravity` 改抽查該家每個帳號，claude/codex 同理）（5h／weekly 分窗、stale 標示）、hooks 註冊數與 `~/.turmo/report.py` 複本版本；token 只顯示有沒有填 |
| migrate | `bash migrate.sh` | `migrate.cmd` | 設定檔遷移：用目前範本（含最新說明）重新生成 `~/.turmo-report.ini`，舊值搬過去（`[collector]` 改名 `[report]`、中文地點 host 搬到 place、範本沒有的舊項目保留在尾端），舊檔更名 `.bak-時間` 保存；`--check` 只預覽 |

收集端（VM，Linux）第一次：

```bash
uv sync
uv run python vm_check.py          # 驗證三家登入與狀態偵測形狀（輸出已脫敏）
bash collector/install-systemd.sh  # collector 裝成 systemd 服務
bash init.sh                       # 這台的 agent 也要被收集：裝 hooks 回報
```

之後填 `~/.turmo-report.ini` 三家 section 的 `account`（`host` 不用設，程式取主機名稱；VM 本機 url/token 留空）。collector 也可以跑在 Windows 上（`server.cmd`），前提是三家 agent 登入在那台，更新跑 `update.cmd`。

顯示端（插螢幕的 PC）：

```powershell
Copy-Item client\config.example.ini config.ini   # 填 url 與三個 token
uv run python client\client.py
```

或跑 `package.cmd` 用 uvx + PyInstaller 打成單檔 `dist\turmo-client.exe`（免裝 Python，exe 圖標用 `client\turmo-client.ico`），設定檔放 exe 旁邊（`turmo-client.ini` 或 `config.ini`）。

client 執行中，在它的 console 輸入 `snapshot` + Enter，就把目前這一幀存成正向 PNG（不用拍照，也不會拍歪）：預設存到啟動時的工作目錄，檔名 `turmo-snapshot-YYYYMMDD-HHMMSS.png`，console 會印出完整路徑；`snapshot <路徑>` 可指定檔案或目錄。存的是 client 剛畫好的正向圖（辦公室 480×320、生產線 320×480），不是旋轉後送 USB 螢幕的那版；連不上 collector 的錯誤畫面也能截。

跨主機回報（其他主機也有 agent 在跑）：中央 collector 不變，每台主機只裝 hooks 回報狀態，座位標籤帶 `@帳號 剩餘%`，同一家跨主機 session 坐同一排。跑 `init.cmd`（Windows）或 `bash init.sh`（Linux），它會建立 `~/.turmo-report.ini`（不存在時從範本 `hooks/.turmo-report.example.ini` 複製），再填 url/token/三家帳號（區網直連 VM 填內網 url + relay token，辦公室走 Tunnel 填 `/agents/hook` + Access service token）。額度由各主機 report.py 順便收集（被 hook 叫到且距上次逾 5 分鐘時，背景讀本機憑證打 usage 端點、只送分窗百分比與重置時間，token 不離開本機；憑證過期不自己刷新，等 agent 自己刷新；抓不到額度會把原因回報給 collector，帶在 `/state` 的 `quotas[].error`，不靜默變空）；其他主機沒有檔案掃描兜底，Codex hooks 要在該主機 `/hooks` 信任每一支 turmo hook（command 改過要重新信任；沒信任會靜默不跑，也不會留 hook log）。Codex 會註冊完整 12 個 lifecycle 事件（含 `SessionEnd`、`PermissionRequest`、`PreCompact`／`PostCompact`、`SubagentStart`／`SubagentStop`（`SubagentEnd` 視為同一結束事件）、`Interrupt`），Claude Code 也補上 `SessionEnd`、`PermissionRequest`、`PostToolUseFailure`、`PostCompact`；`SessionEnd` 會把該 session 從座位移除，`PermissionRequest`／`Interrupt` 顯示等你確認。Antigravity 只有 `PreToolUse`／`PostToolUse` 用 matcher 包 hooks，其他事件直接放 command 物件，init 會把舊版包錯的非工具事件遷移成正確格式；畫面狀態只看 `SessionStart`／`Stop` 與 `PreInvocation`／`PreToolUse`（分別顯示準備中／等你確認／工作中／工具標籤），`PostInvocation`／`PostToolUse` 不改狀態、只供 hook log 除錯，認不得的 Antigravity 工具顯示「使用工具中」；若 Antigravity 的 turmo hook 被設為 `enabled=false`，init 會印出提醒、不擅自改回啟用。想除錯某家 hook 到底收到什麼，可在 `.turmo-report.ini` 該家 section 加 `keep_hook_content = yes` 並用同 section 的 `hook_content_path` 指定存檔路徑（預設 `no`，舊 ini 沒寫也是關；路徑留空用 `~/.turmo/hook-logs/<claude_code|codex|antigravity>.jsonl`，相對路徑以家目錄為基準，可用 `~`／環境變數，填目錄會自動在裡面用 `<provider>.jsonl`）：原始內容只留在該主機指定檔案，不送 collector；每家滿 10 MiB 輪替保留一份舊檔，改回 `no` 只停止新增、不刪舊 log。重跑 init 時每家也會印出「hook 內容保留：開（路徑）/關」，開啟時還會當場檢查存檔路徑寫不寫得進去，寫不進去直接印原因。ini 格式寫錯（少 `=`、section 重複等）時 hook 只放行、不回報、不擋 agent（Antigravity fail-closed 也照樣放行），解析失敗原因在 init hello 印出，先修 ini 再重跑 init。

只想先看螢幕會不會亮（免收集端）：

```powershell
uv run python client\test_screen.py   # 自動找 1a86:5722 送一張測試版面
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

## PlanUsage collector API

PlanUsage 一鍵換一個帳號、只有畫面上的帳號才抓，所以 collector 不一次回全部帳號使用率：`GET /plan-usage/accounts` 只回帳號 metadata 供探索勾選，`GET /plan-usage/accounts/{id}` 只回該帳號。兩支都驗 `X-Relay-Token`，經 Tunnel 時路徑加 `/agents` 前綴。剩餘百分比依 5 小時／每週分窗，Antigravity 每個 model pool 再以 `group` 區分；缺窗回 `remaining_pct: null`，不合併成單一百分比。帳號 ID 與標籤等 metadata 持久化在 collector 的 `~/.turmo/planusage-accounts.json`，collector 重啟後探索清單直接還原，不必等各主機重新回報，已勾選的列不會變 404；本機沒登入又還不知道身分的 provider 不會在探索清單冒空白列。身分與標籤都自動從各家登入資料拿（ini 的 `label`/`account` 留空即可，手填只是覆蓋；舊 `account`/`account_id` 寫法仍可讀），同帳號跨主機自動收斂成一列。Claude Credits 餘額尚未收集，探索清單目前只出現 usage 列。

顯示電源：client console 輸入 `off` 手動關閉顯示、`on` 開啟（手動關不自動亮）。全員閒置或睡著滿 `[display] auto_off_minutes`（預設 10 分鐘，0=停用）自動關閉；等你的人先等滿 10 分鐘睡著，之後再計這 10 分鐘。有人開始工作或變成等你時自動亮回來，額度與時鐘變化不喚醒。
