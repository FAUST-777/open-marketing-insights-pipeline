# Meta 洞察 CSV → Google Sheet 流水線

## 1. 安裝（建議用虛擬環境，避免 macOS PEP 668 限制）

```bash
cd ~/MS_New_BA
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\\Scripts\\activate
pip install -r requirements_meta_pipeline.txt
python -m playwright install chromium
```

> **若出現 `Executable doesn't exist` / `chrome-mac-arm64`：** 代表瀏覽器尚未下載，或曾用「系統別的 Python」執行過 `playwright install`。請**務必在啟用 `.venv` 後**執行上一行的 `python -m playwright install chromium`（用 `python -m` 才能對應到目前 venv 裡的 Playwright 版本）。

若仍有問題，可改裝全部瀏覽器：

```bash
python -m playwright install
```

## 2. Google 服務帳戶

1. [Google Cloud Console](https://console.cloud.google.com/) 建立專案 → 啟用 **Google Sheets API**。
2. 建立**服務帳戶**，新增 JSON 金鑰，存成專案目錄下的 **`service_account_key.json`**。
3. 開啟試算表 → **共用** → 貼上服務帳戶的 email（格式如 `xxx@專案.iam.gserviceaccount.com`）→ 權限 **編輯者**。

目標試算表（**正式表**）：`YOUR_GOOGLE_ID`，預設 gid **`190178246`**。  
**預設行為**：新資料**接續在現有資料下方**（不重複寫入表頭）。若要**整表覆寫**：`META_SHEET_APPEND=0`。  
試算表 ID／gid 可分别以 `META_SPREADSHEET_ID`、`META_SHEET_GID` 覆寫。

上傳前會將 Meta CSV **重整為 17 欄**（影片素材編號、粉絲專頁名稱、標題…等），並在終端機列出**缺欄警告**。若不要重整：`--no-transform-columns`。

## 3. 執行

### 完整流程（預設：**全自動**）

1. 開瀏覽器 → 你**僅需登入**（必要時 2FA）  
2. 腳本會：**第一次「匯出資料」**開啟「匯出衡量指標資料」彈窗 → 選粉絲專頁（op_shop 等）、勾選衡量指標「成效」「觀眾」、內容層級「影片」→ **「產生」** → 回到內容頁後 **再按「匯出資料」** → 小視窗／下載  
3. 若有 `service_account_key.json`，再**自動寫入** Google Sheet  

```bash
python meta_insights_pipeline.py
# Meta 與內建 Chromium 不相容時：
python meta_insights_pipeline.py --use-chrome
```

**全自動失敗時**（介面改版等）：預設程式會**結束**。除錯可加上 `--manual-fallback` 改為「先全自動，失敗再等手動匯出」。  
若完全不要全自動：`--no-auto-export`。

### Meta 按「產生」後卻沒有任何下載？

常見原因是 **Playwright 內建 Chromium** 與 Meta 不相容（下載不觸發）。請改用 **本機 Google Chrome**（須已安裝 Chrome）：

```bash
python -m playwright install chrome
python meta_insights_pipeline.py --use-chrome
```

或使用環境變數：`META_USE_CHROME=1 python meta_insights_pipeline.py`

成功下載後：**主檔在 `~/Downloads`（Finder「下載項目」）**，並**自動複製一份**到專案 **`meta_downloads/`**（與主檔同檔名），後續寫入 Google Sheet 會用專案內路徑。可用 **`META_NO_PROJECT_MIRROR=1`** 關閉複製。若 Meta 只給 **`.xlsx`**，請改匯出 CSV 或手動另存後用 `--upload-only`。

若 Chrome 下載成**無副檔名、僅 UUID 檔名**（如 `<id>`），腳本會依**檔案內容**自動加上 `.csv` 或 `.xlsx` 並重新命名。

### 只上傳已有 CSV

```bash
python meta_insights_pipeline.py --upload-only --csv ~/Downloads/你的檔案.csv
```

### 只下載、不上傳

```bash
python meta_insights_pipeline.py --download-only
```

### 嘗試自動點「匯出／產生」（介面改版可能失效）

```bash
python meta_insights_pipeline.py --try-auto-click
```

## 4. 注意

- 腳本會開啟的是 **Playwright 內建的 Chromium**（標題可能顯示 Chrome for Testing），**不是**你平常桌面上的 Chrome。請**一定要在這個視窗裡**登入與按「匯出資料」，終端機才會偵測到下載。
- 登入後若停在動態牆／首頁，腳本會嘗試自動再開「洞察→內容」；若沒有，請在**同一個視窗**的網址列手動貼上洞察頁網址。
- 登入後 Meta 常會在 **新分頁** 開啟「洞察」；舊分頁可能仍停在登入畫面。腳本會 **掃描所有分頁** 找 `insights/content`，並切到正確分頁；請勿隨手關掉「已開啟洞察」的那個分頁。
- 第一次若未登入 Meta，請在開啟的瀏覽器內登入；之後同一 profile（`.meta-playwright-profile`）會保留 Cookie。
- 匯出前建議 **Cmd+Shift+R** 強制重新整理，避免快取舊資料。
- 等候 CSV 時，終端機約每 30 秒會印一行 **`[步驟 4/5 · 等候 CSV]`**，代表程式仍在跑、**不是**當機。
- **如何看懂目前在哪一步**：請看終端機是否出現 **`[步驟 N/5]`**  
  - **1/5**：已開 Playwright 瀏覽器  
  - **2/5**：開啟／登入後進入「洞察→內容」  
  - **3/5**：請你在瀏覽器內操作匯出  
  - **4/5**：正在監聽「下載」資料夾（或已取得 CSV）  
  - **5/5**：寫入 Google 試算表  
  若長時間停在 **2/5**（一直出現登入提示），代表還卡在登入／驗證；停在 **4/5** 且一直有 heartbeat，代表在等你**用 Playwright 視窗**完成匯出並下載 CSV。
- **請勿**將 `service_account_key.json` 上傳至公開儲存庫。
