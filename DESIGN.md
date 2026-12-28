# 設計思路

## 問題

同時用 Claude Code、Codex、Antigravity 三家 agent 時，狀態散在各個視窗：
誰在工作、誰在等我確認、誰派了 sub agent、額度剩多少，要逐一切換才知道。
目標：一顆放在桌邊的小螢幕，瞄一眼就懂。

## 硬體現實

TURMO/Turing 3.5" USB 螢幕（320×480）不是真螢幕，是 USB serial 裝置
（USB ID 1a86:5722）：插著不會亮，host PC 的軟體要一幀一幀送 RGB565 圖過去
（115200 serial，Rev A 協定）。它沒有網路、沒有運算，綁的是「插著的那台 PC」，
不是任何 agent 或 VM。所以架構必然是：

- **收集端**在 agent 登入的那台常開機器（家裡 PVE VM，或 Windows PC）
- **顯示端**是插螢幕的 PC 上的薄 client，可以帶去辦公室

## 架構

```
VM（常開，已登入三家 agent）
  collector/  FastAPI：額度（快取 5 分鐘）+ 狀態（即時）→ GET /state；
              PlanUsage → GET /plan-usage/accounts[/{id}]（單帳號）
  hooks       三家 agent 事件 → POST /hook（即時狀態，檔案掃描兜底）
        │  Cloudflare Tunnel + Access service token + relay token
隨身 client（家裡 PC / 辦公室 PC）
  client/     每 5 秒抓 JSON → 畫圖 → 送畫面到 USB 螢幕
              只存 tunnel/relay token，不存任何 AI 帳號憑證
```

安全分層：Tunnel 是傳輸，Access service token 是身分門（policy 必須
Service Auth，不是 Allow），relay token 是 collector 自己的第二道驗證。
辦公室 PC 被攻破也拿不到 AI 憑證。內網可直連 `http://<vm>:8765/state`，
外部走 `https://<host>/agents`（路徑前綴讓同一 hostname 掛多個服務，
cloudflared 不改寫路徑，所以 collector 同時認 /state、/agents、/agents/state）。

注意：Cloudflare 會擋 Python urllib 預設 User-Agent（403），client 要帶自己的 UA。

## 資料來源

額度（訂閱制沒有官方 API，都是本機登入狀態的延伸）：

| 家 | 來源 | 備註 |
|---|---|---|
| Antigravity | `agy usage --json`（官方 CLI） | 兩組額度池（Gemini、Claude/GPT），各 5h/每週 |
| Claude Code | `api.anthropic.com/api/oauth/usage`（未公開） | 只讀 VM 上既有 OAuth 登入，不寫憑證 |
| Codex | `chatgpt.com/backend-api/wham/usage`（未公開） | 視窗以長度判斷，不認位置 |

狀態（兩層，hooks 優先）：

1. **hooks 事件**：三家都有 lifecycle hooks（Claude Code 註冊
   SessionStart/End、UserPromptSubmit、工具前後與失敗、
   PermissionRequest、Notification、SubagentStart/Stop（SubagentEnd 視為同一結束事件）、
   Pre/PostCompact、Stop；Codex 註冊完整 12 個 lifecycle 事件，
   含 SessionEnd、PermissionRequest、Pre/PostCompact、
   SubagentStart/Stop（SubagentEnd 同義）、Interrupt；Antigravity 官方六個事件、
   無通知事件）。SessionEnd 會把該 session 從座位移除，
   PermissionRequest／Interrupt 顯示等你確認。`init.sh` 把共用 `hooks/report.py`
   合併進三家設定，事件 POST 到 collector，只送事件類型與工具名，
   不送 prompt 內容。各家可在 `.turmo-report.ini` 自己的 section
   設 `keep_hook_content = yes/no`（預設 no）與
   `hook_content_path` 存檔路徑（留空用
   `~/.turmo/hook-logs/<provider>.jsonl`；相對路徑以家目錄為基準，
   可用 `~`／環境變數，填目錄自動用 `<provider>.jsonl`）：yes 時
   把該家 hook 收到的原始內容留在該主機指定檔案供除錯，
   不送 collector；每家滿 10 MiB 輪替保留一份舊檔，
   關閉只停止新增、不刪舊 log；init hello 會當場檢查開啟者的
   存檔路徑寫不寫得進去。ini 解析失敗（少 `=`、section 重複等）
   時 hook 只放行、不回報，原因由 init hello 印出。init 會把三家
   舊版指向專案資料夾 `hooks/report.py` 的 turmo 註冊遷移／去重，
   每個事件只留一支 `~/.turmo/report.py`，保留其他人的 hook；
   Antigravity 只有工具事件用 matcher 包 hooks，SessionStart／
   PreInvocation／PostInvocation／Stop 直接放 command 物件。
   畫面狀態只看開始事件：SessionStart=準備中、PreInvocation=
   工作中、PreToolUse 依 toolCall.name 翻成工具標籤（認不得的
   Antigravity 工具=使用工具中）、Stop=等你確認；Post* 不改
   狀態也不刷新計時，只供 hook log 除錯（PostCompact 例外，
   壓縮完回到工作中）。
   Codex hook 未在 `/hooks` 信任（或 command 改過未重新信任）時
   靜默不跑，檔案掃描兜底仍可能顯示狀態，但不會留下 hook log。
   回傳格式各家不同：
   Antigravity PreToolUse 是 fail-closed 必須印 `{"decision":"allow"}`，
   Claude Code/Codex 印 `{}`（Claude 的 decision 只接受 approve|block）；
   hook 本體出任何錯都照樣印放行，不擋 agent。
2. **檔案掃描兜底**：Claude/Codex 的 session JSONL 尾端事件類型 + 工具名
   （不讀內容；sub 標籤讀 Task 描述截斷）；Antigravity 本地幾乎無狀態檔，
   只能看程序在不在。hook 有事件就以 hook 為準；waiting 滿 10 分鐘沒回應轉 sleeping（在座位上睡著 U U，不是空位；
  舊 collector 只說 idle 時 client 自己記誰在等你來認），working 不逾期（長任務正常）。檔案掃描兜底同一套規則
  （v0.5.8 前兜底是 30 分鐘一律 idle，長任務會被誤判閒置）。

## 顯示設計

兩種模式，config `[display] mode` 切換：

- **生產線**（直式 320×480）：每家一條產線，機器 + 輸送帶、狀態燈、
  任務箱、額度當燃料、sub agent 是產線下的小工站。
- **辦公室**（橫式 480×320）：一個大辦公室 5×3 共 15 格，三家各一排
  （順序由設定 `main`／`sub1`／`sub2` 指定），每排前 4 格是統一大小的
  座位、第 5 格是該家自己的 +x（第 5 人起計數，寫「+x 後面忙碌」），
  不跨排溢出。session 視同 subagent：一人一張座位，標籤兩行：第一行
  各自在做什麼，第二行「@帳號 剩餘%」——使用額度留在工程師標示上，
  以帳號分、不以地點分，沒填帳號才退回位置代號；同帳號多個工程師
  重複顯示同一份額度，sub 不標額度。上方圖例只標三家名字。
  辦公桌一直都在：座位沒人、離席或 +x 格，桌子都不縮短、不淡化，
  跟有人時同一張桌子；桌子顏色配合各家頭色，空桌也看得出是誰翹班。
  每排第一格是主工程師，照原主管角色安排狀態。一定有一個主工程師：
  多 session 時第一個 session 閒置逾 10 分鐘就移出，第二個升主工程師；
  只剩一個人時閒置再久也留著。極簡圓頭 + 桌線人物，全員白襯衫紅領帶
  （領帶必須看得見，工程師也要打扮）。頭的顏色分家，用 Okabe-Ito
  色盲友善色盤（Claude 橘、Codex 天藍、Antigravity 黃，不靠紅綠分辨），
  右上角是更新時間。等待顯示「等你!」。眼睛分狀態：工作中睜眼、
  等你瞪人、閒置 - - 閉目養神、等滿 10 分鐘 U U 睡著了（人留座位上，
  非主工程師也一樣；多 session 第一個睡太久照舊移出、第二個升主工程師）。
  大包（main provider）的主工程師永遠在場，閒置只抽發呆中／放空中／
  摸魚中／想事情，不請假翹班。人在不在桌前看標籤：工作中／等你!／
  待命中／發呆中／睡著了人在桌前；翹班中／上廁所／請假了／買咖啡／下班了離席。
  逾 10 分鐘後不管跑掉還是留著都定格，除非被派工。
  交付不用飛的包裹，人坐在座位上就是交付；把工作交給別家審查時顯示
  「等對方回覆」，不是等你。

閒置狀態有戲但不亂跳：工作 → 等待/待命 → 閒置滿 5 分鐘才進入
翹班中/上廁所/請假了/發呆中/買咖啡，滿 5 分鐘抽一個後固定，
下一輪工作/等待後才重抽（client 端記住，不用時間輪替、不用 hash）。
Ctrl+C 送最後一幀：全員下班了，人都不在座位。client 執行中在
console 輸入 `snapshot`（可加路徑）把目前這一幀存成正向 PNG，
不用拍照；存的是旋轉送螢幕前的正向圖，錯誤畫面也能截。

設定用使用者的心智模型，不用實作值：`orientation = normal|flipped`
（畫面正的/倒的），不是 rotate 角度；程式自己換算，兩種模式共用。

## 設定與打包慣例

- client 設定檔搜尋：作業目錄 → 程式檔所在目錄 → client/；
  檔名先找跟執行檔同名的 ini（turmo-client.exe → turmo-client.ini），
  再找 config.ini。啟動印出實際讀到的設定檔與連線目標。
- exe：`package.cmd` 用 uvx + PyInstaller 打單檔（.cmd 純 ASCII + CRLF，
  中文註解會被 cmd 編碼搞成亂碼指令），`--icon client\turmo-client.ico`
  套用三位工程師圖標（PNG 原圖 `client/turmo-client.png`）。
- collector：VM 上 systemd（`install-systemd.sh` 先 `uv sync`，
  unit 用 `uv run --no-sync`，開機不連網解析依賴）；Windows 上 `server.cmd`。
  更新流程：解壓覆蓋（不蓋 config）→ VM 跑 `bash update.sh`。
- 發行包 zip 檔名帶版號，內層目錄不帶版號，解壓直接覆蓋。

## 已知限制 / 未定

- 跨家交付偵測（A 派工作給 B）靠 hook 看 Bash 指令裡呼叫哪家
  （只送對象名、不送指令內容）：顯示「交付給 X」，A 的一輪結束時
  X 還在工作就顯示「等 X 回覆」而不是等你；X 結束（Stop／
  SessionEnd）且沒有其他 session 在工作時，A 回到「等你確認」，
  睡著計時從 X 結束起算——不能只清交付標記，working 永不逾期，
  會永遠卡在等回覆。非 Bash 途徑的交付看不到。
- Antigravity 狀態粗糙：無通知事件、本地無狀態檔，hooks 之前只有程序判斷。
- 額度端點未公開，可能隨版本失效；單家失敗只灰掉那區。
- compact 進行中只有 hooks 的 PreCompact 抓得到，檔案掃描只看得到完成後。

## PlanUsage API

對接對象：[PlanUsage](https://github.com/AdaHsu/PlanUsage)。

PlanUsage 本質是一鍵換一個帳號顯示使用率，只有畫面上的帳號才抓資料，因此 collector API 分探索與單帳號查詢：探索只回 metadata，查詢只回被問的帳號。剩餘百分比依 5 小時／每週分窗，Antigravity 以 group 區分 model pool；不得合併成單一百分比。帳號公開 ID 由 collector 持久化 registry 產生，不由 label/host 衍生；三個軸分開：帳號（誰登入）、plan/訂閱（帳號底下哪一份額度，PlanUsage 一列是帳號＋訂閱，plan 名稱只是屬性）、主機/地點（session 在哪台，只影響座位與資料來源，不進額度身分）。report ini 的 account（舊名 account_id）是帳號＋訂閱的跨主機穩定身分鍵，留空自動衍生；label（舊名 account）是顯示標籤，留空自動取 org 名/plan/帳號名。留下來要手填的，都是該訂閱沒有機器可讀資訊的補洞。

## 顯示電源

手動 `off`/`on` 與自動關閉並存：手動關後舊工作不喚醒、有新工作進來會自動亮。自動關看整個辦公室安靜多久——有人工作或剛等你（10 分鐘內瞪人）不關；全員閒置/睡著持續滿 auto_off_minutes（預設 10）才關，等你的人因此是睡著後再 10 分鐘關燈。有人工作或新等你立刻亮回來。
