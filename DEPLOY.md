# 架設到 demo.wke 的完整流程

目標：在任何地方用 `https://demo.wke.csie.ncnu.edu.tw/s113321017/` 使用 helmet 實驗平台。

## 0. 整體架構

```
使用者的瀏覽器（任何地方）
   │  https://demo.wke.csie.ncnu.edu.tw/s113321017/...
   ▼
IIS 反向代理（demo.wke，學校的伺服器，TA 管理）
   │  - 處理 HTTPS 和網域
   │  - 拿掉網址前綴 /s113321017，轉送到你的電腦
   │  - 不存檔、不運算
   ▼  http://<你的電腦 IP>:7777/...
你的電腦（helmet 伺服器，run.bat 啟動）
   ├─ Uvicorn + FastAPI    web/        後端 API（/api/...）
   ├─ 靜態網頁             webui/      畫面（HTML / CSS / JS）
   ├─ GPU                              跑偵測（一次一個實驗）
   ├─ PostgreSQL (port 5433)           實驗參數、結果、標註
   ├─ test_videos/                     影片
   └─ data/                            實驗輸出（截圖、片段、標註影片）、標定參考圖
```

重點：**所有資料和運算都在你的電腦上**，IIS 只負責轉送。你的電腦關機、run.bat 關掉，或 IP 改變，demo.wke 就會回 502。

---

## 1. 一次性準備：你的電腦

### 1-1. Python 環境

```powershell
conda activate helmet
pip install -r requirements.txt
```

PyTorch 要依 CUDA 版本另外安裝（見 requirements.txt 開頭的說明）。

### 1-2. PostgreSQL

helmet 用自己的資料庫伺服器（port **5433**，資料目錄 `C:\Users\acer\pgdata\helmet`），不跟 webui 專案的 5432 共用。run.bat 會自動啟動它，資料表在第一次啟動時自動建立。

### 1-3. 模型和影片

| 檔案 | 位置 |
|---|---|
| 安全帽模型 | `.env` 的 `HELMET_MODEL_PATH` |
| 車牌模型 | `.env` 的 `PLATE_MODEL_PATH` |
| 測試影片 | `test_videos/`（也可以之後從網頁上傳） |

---

## 2. 固定你電腦的 IP（最重要）

IIS 是照「你電腦的 IP」轉送的。電腦用 DHCP 自動拿 IP 的話，重開機、換網路、換 Wi-Fi 都可能拿到不同的 IP，demo.wke 就會變成 502。

### 2-1. 查目前的 IP

```powershell
ipconfig
```

找你**固定要用的那張網卡**（建議實驗室的**有線網路**，Wi-Fi 的 IP 變動比較頻繁），記下：

- IPv4 位址，例如 `10.x.x.x`
- 實體位址（MAC），用 `ipconfig /all` 查，例如 `AA-BB-CC-DD-EE-FF`

### 2-2. 請網管 / TA 固定 IP

兩種方式擇一：

- **DHCP 保留**：用網卡的 MAC 位址，讓 DHCP 每次都配同一個 IP。你這邊不用設定任何東西。
- **固定 IP**：由網管給你 IP、子網路遮罩、閘道、DNS，你在 Windows 的網卡設定裡手動填。

> 同時接 Wi-Fi 和有線時，要確認 TA 設定的是**哪一張網卡的 IP**。最簡單的做法是只接有線。

---

## 3. Windows 防火牆

IIS 要能連到你電腦的 port 7777。helmet 用的 Python 要允許連入：

```powershell
# 查詢（系統管理員 PowerShell）
Get-NetFirewallRule -Direction Inbound -Enabled True | Where-Object DisplayName -match python |
  ForEach-Object { ($_ | Get-NetFirewallApplicationFilter).Program }
```

清單裡要有 `D:\anaconda3\envs\helmet\python.exe`。沒有的話，第一次啟動 run.bat 時 Windows 會跳出「允許存取」視窗，按允許即可。也可以手動加：

```powershell
New-NetFirewallRule -DisplayName "helmet 7777" -Direction Inbound -Protocol TCP -LocalPort 7777 -Action Allow
```

---

## 4. 網站密碼

網站用**一組密碼**保護（`web/auth.py`）：打開網站時瀏覽器會跳出帳號密碼框，帳號隨便填，密碼填 `.env` 的 `APP_PASSWORD`。

- 瀏覽器輸入一次就會記住，**關掉瀏覽器才要重新輸入**（沒有登出按鈕）。
- 密碼跟著每個請求傳送，所以一定要經過 https。demo.wke 是 https，在你電腦上直接開 `http://127.0.0.1:7777` 只在本機內傳送，沒問題。
- 產生一組密碼：`python -c "import secrets; print(secrets.token_urlsafe(16))"`

---

## 5. `.env` 上線設定

專案根目錄的 `.env`（不會上傳到 GitHub）。和上線有關的部分：

```ini
# 伺服器: 0.0.0.0 = IIS 和其他電腦連得進來
HOST=0.0.0.0
PORT=7777

# 對外網址的路徑前綴 (IIS 轉過來時已經拿掉這段)
ROOT_PATH=/s113321017

# 網站密碼 (至少 12 字)
APP_PASSWORD=...
```

說明：

- `ROOT_PATH` 只影響**經過 IIS** 的連線（網址前綴）。在你電腦上直接開 `http://127.0.0.1:7777` 一樣能用，密碼相同。
- **改了 `.env` 一定要重開 run.bat**，設定只在啟動時讀一次。改密碼也一樣。
- 存檔要按 Ctrl+S。編輯器裡改了但沒存，伺服器讀到的還是舊設定。

---

## 6. 啟動

雙擊專案根目錄的 **`run.bat`**，它會：

1. 讀 `.env`
2. 啟動 helmet 的 PostgreSQL（已經在跑就跳過）
3. 用 helmet 環境的 Python 執行 `app.py`，也就是 Uvicorn 在 `0.0.0.0:7777` 啟動

看到這兩行就是啟動完成：

```
實驗平台已啟動: http://127.0.0.1:7777/
INFO:     Uvicorn running on http://0.0.0.0:7777 (Press CTRL+C to quit)
```

注意：

- **run.bat 視窗要一直開著**，關掉就停止服務。
- **同一時間只能開一個**。7777 已經被佔用（例如 webui 專案的 run.bat 也用 7777）時會啟動失敗。
- 不能加 `--reload` 或多個 workers。背景執行實驗的程式只能有一份，否則會同時搶 GPU。

### （選用）開機自動啟動

「工作排程器」→ 建立基本工作 → 觸發程序選「登入時」→ 動作選「啟動程式」→ 程式選 `C:\Users\acer\Desktop\helmet\run.bat`，「開始位置」填 `C:\Users\acer\Desktop\helmet`。

---

## 7. 請 TA 設定 IIS

IIS 那台是 TA 管理的，你只需要提供資訊。可以直接傳這段：

> 我的服務在 `<你的固定 IP>:7777`（HTTP），請幫我把 `https://demo.wke.csie.ncnu.edu.tw/s113321017/` 轉送過去，並拿掉 `/s113321017` 前綴。
> 程式本身產生的網址已經會帶 `/s113321017`，回應不需要再改寫。

如果 TA 需要參考，IIS 用 URL Rewrite + ARR 的規則大致是：

```xml
<rule name="s113321017" stopProcessing="true">
  <match url="^s113321017/(.*)" />
  <action type="Rewrite" url="http://<你的固定 IP>:7777/{R:1}" />
</rule>
```

`https://demo.wke.csie.ncnu.edu.tw/s113321017`（結尾沒有 `/`）會被轉到加上 `/` 的網址，目前 IIS 已經會這樣處理。

### 上傳大小限制

IIS 預設只接受約 **28.6 MB** 以內的請求。網頁上傳影片時會**自動切成每段 8 MB** 依序送出（`web/videos.py` 的 `/api/videos/upload`），所以多大的影片都能從 demo.wke 上傳，不用調 IIS 設定。上傳時頁面會顯示進度條，網路中斷時每段會自動重試 3 次。

在你電腦上直接開 `http://127.0.0.1:7777` 上傳不經過 IIS，沒有這個限制。

---

## 8. 驗收清單

依序確認，哪一步失敗就看第 11 節。

| # | 在哪裡 | 怎麼做 | 預期 |
|---|---|---|---|
| 1 | 你的電腦 | 開 `http://127.0.0.1:7777/` | 跳出帳號密碼框 |
| 2 | 你的電腦 | 帳號隨便填、密碼填 `APP_PASSWORD` | 進到建立實驗頁 |
| 3 | 同網路的另一台電腦 | 開 `http://<你的 IP>:7777/` | 跳出帳號密碼框（確認防火牆、IP 正確） |
| 4 | 任何地方 | 開 `https://demo.wke.csie.ncnu.edu.tw/s113321017` | 自動補上 `/`，跳出帳號密碼框 |
| 5 | 任何地方 | 輸入密碼 | 進到 `https://demo.wke.../s113321017/` |
| 6 | demo.wke | 「影片與真值」頁 | 影片預覽會動、可以拖拉進度條 |
| 7 | demo.wke | 建一個「只跑前幾秒 = 5」的小實驗 | 實驗紀錄頁看到進度，跑完能看截圖 |
| 8 | demo.wke | 實驗頁按「違規 CSV」 | 下載得到 CSV |
| 9 | 任何地方 | 密碼故意輸錯 | 一直跳出帳號密碼框，按取消顯示 `{"error": "請先輸入密碼"}` |

---

## 9. API 文件（Swagger）

FastAPI 會依程式自動產生 API 文件，用 Swagger UI 顯示，不用另外寫。

| 連法 | 網址 |
|---|---|
| demo.wke | `https://demo.wke.csie.ncnu.edu.tw/s113321017/api/docs` |
| 你的電腦 | `http://127.0.0.1:7777/api/docs` |
| 原始的 OpenAPI 規格（JSON） | 把上面的 `/api/docs` 換成 `/api/openapi.json` |

### 前綴怎麼處理

`.env` 設了 `ROOT_PATH=/s113321017`，所以 Swagger 會：

- 從 `/s113321017/api/openapi.json` 讀 API 規格
- 規格裡的伺服器位址是 `/s113321017`，按「Try it out」時請求送到 `/s113321017/api/...`

經過 IIS 時前綴會被拿掉，在你電腦上直接開時程式也接受帶前綴的路徑，所以兩種連法的 Swagger 都能用。

### 在 Swagger 上測試 API

`/api/docs` 一樣要先輸入網站密碼。同一個瀏覽器輸入過密碼後，在 Swagger 上按「Try it out」→「Execute」會自動帶上密碼。

可以先試這個只讀資料的 API：

| API | 回傳 |
|---|---|
| `GET /api/meta` | 違規類型、參數說明等共用常數 |

注意：Swagger 上的 `POST`、`DELETE` 會**真的改資料**（例如建立實驗會開始用 GPU 跑、刪除實驗會刪檔案），測試時要小心。

### 誰看得到

整個網站（網頁、API、`/api/docs`）都要先輸入密碼，知道密碼的人才看得到。

### API 分組

| 分組（tag） | 程式 | 內容 |
|---|---|---|
| settings | `web/settings.py` | 共用常數、模型路徑設定 |
| experiments | `web/experiments.py` | 建立、列出、檢視、停止、重跑、刪除實驗，違規標註，實驗輸出檔案 |
| compare | `web/compare.py` | 比較實驗、CSV 匯出 |
| videos | `web/videos.py` | 影片列表、上傳、真值、標註畫面 |
| calibration | `web/calibration.py` | 相機標定 |

---

## 10. 日常維運

| 情況 | 要做的事 |
|---|---|
| 讓別人使用 | 把密碼告訴對方 |
| 取消別人的權限 | 改 `.env` 的 `APP_PASSWORD` → 重開 run.bat。所有人（包括你）都要重新輸入新密碼 |
| 改了 `.env` | 重開 run.bat |
| 電腦 IP 變了 | 新 IP 告訴 TA，請他改 IIS 的轉送目標（最好一開始就照第 2 節固定 IP） |
| 備份資料庫 | `C:\Users\acer\code\PostgreSQL\18\bin\pg_dump.exe -p 5433 -U postgres -F c -f helmet_lab.backup helmet_lab` |
| 備份檔案 | 複製 `data/`（實驗輸出、標定參考圖）和 `test_videos/` |
| 硬碟空間 | 別人上傳的影片和實驗輸出都存在你電腦，定期刪除不需要的實驗（實驗紀錄頁勾選 → 刪除） |
| API 文件 | 見第 9 節 |

---

## 11. 疑難排解

| 症狀 | 原因 | 處理 |
|---|---|---|
| demo.wke 回 **502**，大約等 20 秒才出現 | IIS 連不到你的電腦：run.bat 沒開、電腦 IP 變了、防火牆擋住 | ① run.bat 有沒有開 ② 第 8 節第 1、3 步 ③ `ipconfig` 看 IP 有沒有變 → 告訴 TA |
| 有些頁面看起來正常、有些 502 | 看到的是瀏覽器快取的舊頁面，其實全部都連不到 | Ctrl+Shift+R 強制重新整理，再照上一列處理 |
| 一直跳出帳號密碼框 | 密碼打錯，或 `.env` 改了密碼但沒重開 run.bat | 確認 `APP_PASSWORD` → 重開 run.bat；瀏覽器記住舊密碼的話，關掉瀏覽器再開 |
| 上傳影片失敗、顯示「分段順序不對」 | 上傳到一半網路斷太久，或同時開兩個分頁上傳同一支 | 重新上傳一次；中途放棄的暫存檔 (`test_videos/.*.part`) 放超過一天會自動刪掉 |
| run.bat 一啟動就關掉或報錯 | 7777 被佔用（例如 webui 也在跑）、`.env` 少設定 | 看錯誤訊息；關掉其他用 7777 的程式 |
| run.bat 視窗出現 `WinError 10054` | 瀏覽器中途切斷連線（看影片預覽時常見），沒有影響 | 目前版本已改用 Selector 事件迴圈，不會再出現。如果還有，代表跑的是舊版程式，重開 run.bat |
| 實驗一直「排隊中」 | 前面有實驗在跑（GPU 一次一個） | 等前面跑完，或在實驗紀錄頁停止不需要的實驗 |
