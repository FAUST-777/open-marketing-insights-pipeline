# 正式表：週期匯入（Apps Script）說明

## 和 Python 腳本的差異

| 方式 | 優點 | 說明 |
|------|------|------|
| **本機 `meta_insights_pipeline.py`** | 可自動開 Meta 下載 CSV、整理 17 欄、寫入試算表 | 適合你人在電腦前或搭配 Mac `launchd` / `cron` 排程 |
| **Google Apps Script** | 在 Google 雲端每週自動跑，不必開電腦 | 通常從 **Drive 資料夾** 讀「最新 CSV」，再附加到試算表 |

兩者都可以 **不動舊資料、只往下接列**。Python 預設已是「接續附加」；Apps Script 範例同樣只 `append` 資料列。

## 要不要下載「正式表」給我對欄？

- **若正式表第 1 列** 已經和你 Meta 匯出／Python 整理後的 **17 個欄名一致**，通常**不必**再下載，沿用現有對應即可。
- **若欄名或順序不同**（例如多一欄「備註」、或名稱略有出入），請提供 **第 1 列欄名**（複製貼上成一行文字）或匯出成 CSV 第一列，我可以幫你調整 Python 的 `SHEET_EXPORT_COLUMNS` / `_COLUMN_MATCHERS`，或 Apps Script 的 `buildColumnMap_` 規則。

## Apps Script 使用步驟（摘要）

1. 在 Google Drive **新建資料夾**，專門放「要匯入的 CSV」（或讓 Zapier／手動上傳到這裡）。
2. 複製資料夾網址中的 **folder ID**，填入 `Code.gs` 的 `CONFIG.DRIVE_FOLDER_ID`。
3. 開啟你的試算表 → **擴充功能** → **Apps Script** → 貼上 `正式表_週期匯入_Code.gs`。
4. 確認 `SHEET_NAME` 與試算表分頁名稱一致（例如 `正式表`）。
5. 先執行 `authorizeAndTest` 完成授權與測試。
6. 再執行 `createWeeklySundayTrigger` 建立每週日觸發（時間可在 `CONFIG.HOUR` 調整）。

## 本機每週日跑 Python（替代方案）

若你寧願繼續用現有腳本、只是固定週日執行，可在 Mac 用 `launchd` 或 crontab，例如每週日 09:00：

```bash
0 9 * * 0 cd ~/MS_New_BA && .venv/bin/python meta_insights_pipeline.py --upload-only
```

（會自動選 `meta_downloads` / `Downloads` 裡**最新**的 CSV 並接續寫入正式表。）

## 注意

- Apps Script 與 Python **不要對同一份 CSV 重複排程又同時寫入**，以免重複列；擇一為主即可。
- 試算表須對服務帳戶／執行帳戶開 **編輯** 權限。

## Python 上傳：以「影片素材編號」去重（預設開啟）

`meta_insights_pipeline.py` 在 **接續附加** 時，預設會讀取正式表既有列的 **影片素材編號**，只把 **尚未出現過的 ID** 往下加（同一份 CSV 內重複 ID 也只留第一筆）。  
若要改回「整份 CSV 全附加」：`META_DEDUPE_BY_VIDEO_ID=0 python meta_insights_pipeline.py --upload-only`
