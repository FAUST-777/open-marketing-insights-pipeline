# 方案 A：Apps Script 綁在「正式表」（公司網域不給服務帳戶共用時）

## 這套在做什麼？

- 腳本**貼在正式表試算表裡**（綁定），用你的**公司帳號**權限執行，**不需要**把試算表共用給 `xxx@...gserviceaccount.com`。
- 定期（例如每週日）從 **Google Drive 某資料夾** 取 **修改時間最新** 的 `.csv`。
- 依正式表 **第 1 列欄名** 對齊 CSV 欄位。
- 預設用 **「影片素材編號」去重**：正式表裡已出現過的 ID 不會再附加；同一份 CSV 內重複 ID 只留第一筆。
- **不刪、不改**舊列，只在**最後一列下面**接續寫入。

> **注意**：Apps Script **無法**幫你登入 Facebook 下載 CSV。下載仍用你電腦上的 `meta_insights_pipeline.py`；下載後把 CSV 丟進 Drive 資料夾，再由這支腳本匯入正式表。

---

## 步驟 1：建立 Drive 資料夾（放 CSV）

1. 在 Google Drive 新建資料夾，例如：`Meta_CSV_匯入`
2. 打開資料夾，看網址列：  
   `https://drive.google.com/drive/folders/這裡是一長串ID`  
3. 複製 **資料夾 ID**（`folders/` 後面那段）。

---

## 步驟 2：把腳本貼到「正式表」

1. 用瀏覽器打開你的 **正式表**（例如網址含 `YOUR_GOOGLE_ID`）。
2. 上方選單：**擴充功能** → **Apps Script**。
3. 刪除編輯器裡預設的 `function myFunction(){}`（若有）。
4. 把專案裡的 **`正式表_週期匯入_Code.gs`** 全文複製貼上。
5. 修改最上方 `CONFIG`：
   - `DRIVE_FOLDER_ID: '請貼上你的資料夾ID'` → 改成步驟 1 複製的 ID。
   - `SHEET_NAME`：若你的分頁不叫「正式表」，改成實際分頁名稱。
6. 按 **儲存**（💾），專案名稱可自取，例如 `正式表_CSV匯入`。

---

## 步驟 3：第一次授權

1. 在編輯器上方函式下拉選 **`authorizeAndTest`**。
2. 按 **執行**（▶）。
3. 若出現「需要授權」→ **審查權限** → 選你的公司帳號 → **進階** → **前往…（不安全）**（若出現）→ **允許**。
4. 執行完後，點 **執行記錄**（或 **檢視** → **記錄**）看是否有錯誤；成功會看到「已附加 N 列」之類訊息。

---

## 步驟 4：建立每週日自動執行（可選）

1. 函式選 **`createWeeklySundayTrigger`** → **執行** 一次。  
2. 之後每 **週日**（預設 **9 點**，時區為你 Google 帳戶時區）會自動跑 `appendLatestCsvToFormalSheet`。

若要改時間：編輯 `CONFIG.HOUR`（0–23）或 `WEEK_DAY`。

若要關閉去重：設 `DEDUPE_BY_VIDEO_ID: false`。

---

## 步驟 5：平常怎麼用？

1. 用 Python 在電腦下載好 CSV（或手動下載）。
2. 把 `.csv` 上傳到步驟 1 的 **同一個資料夾**（覆蓋或新增皆可；腳本永遠取 **最新修改時間** 的那個 `.csv`）。
3. 手動測試：再執行一次 **`authorizeAndTest`**；或等週日自動跑。

---

## 與 Python 的分工建議

| 工作 | 工具 |
|------|------|
| 從 Meta 下載 CSV | `python meta_insights_pipeline.py --use-chrome` |
| 寫入公司「正式表」 | 本 Apps Script（避免服務帳戶共用限制） |

若你希望 **Python 只下載、不上傳**，可執行：

```bash
python meta_insights_pipeline.py --use-chrome --download-only
```

再把產生的 CSV 丟進 Drive 資料夾即可。
