# marketing-insights-pipeline

> 公司行銷數據自動化管線：Meta（FB）廣告 / 直播 / 內容洞察資料 → Google Sheet → 後續報表

## 🎯 用途

把 Meta Business 後台的影片 / 直播 / 廣告投放數據，自動化匯入 Google Sheet，給行銷團隊看月報、做 Looker Studio 視覺化。

包含兩條路徑：
- **Apps Script 半自動**：人工從 Meta 匯出 CSV → Drive → Apps Script 自動覆蓋 Sheet
- **Playwright 全自動**：Python 模擬瀏覽器，無人值守跑完整流程

## 🗂️ 內容

```
marketing-insights-pipeline/
├── apps-script/                 # Google Apps Script 工具
│   ├── CSVToSheet_Overwrite.gs        # 從 Drive CSV 覆蓋 Sheet
│   ├── MetaLiveVideosToSheet.gs       # 直播影片 API → Sheet
│   ├── 正式表_週期匯入_Code.gs         # 週期匯入正式表
│   └── docs/                          # Apps Script 操作文件
├── meta-pipeline/               # Python Playwright 自動化
│   ├── meta_insights_pipeline.py     # 主程式：登入 Meta + 抓 CSV + 寫 Sheet
│   ├── csv_to_sheet_overwrite.py     # 獨立的 CSV → Sheet 工具
│   ├── run_fb_pipeline.sh            # 一鍵 wrapper
│   └── requirements_*.txt
└── docs/META_PIPELINE_README.md  # 原始開發文件
```

## 🚀 快速開始

### Apps Script 端
1. 開啟目標 Google Sheet → 擴充功能 → Apps Script
2. 把 `apps-script/*.gs` 內容貼進去
3. 設定觸發條件（手動 / 排程）

詳細見 `apps-script/docs/方案A_綁定正式表_步驟.md`

### Python 端
```bash
cd meta-pipeline/
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements_meta_pipeline.txt
playwright install chromium

# 第一次跑會開瀏覽器讓你登入 Meta
python meta_insights_pipeline.py

# 之後用 wrapper
./run_fb_pipeline.sh
```

## ⚠️ 執行前需要

| 項目 | 說明 |
|---|---|
| `google_oauth_client_secret.json` | Google Cloud OAuth client 設定（**不在 repo，請從密碼管理員拿**） |
| `google_drive_token.json` | 第一次跑會自動產生 |
| `service_account_key.json` | （選用）Service Account 金鑰 |
| Meta 帳號 | 有目標粉專管理員權限 |
| Google Sheet 編輯權限 | 目標 sheet 要 share 給你或 SA |

## 🔐 安全提醒

- `.gitignore` 已排除所有 token / key / venv / cache
- **千萬不要**把 `*_secret.json`、`*_token.json`、`service_account*.json` commit 進來
- 如果不小心 commit 了，立刻去 Google Cloud Console 撤銷該 token / key

## 📜 開發歷程

完整的設計決策、踩坑記錄、API 限制歷程 → 看 [HISTORY.md](./HISTORY.md)

## 📊 狀態

| 模組 | 狀態 |
|---|---|
| Apps Script CSV 覆蓋 | ✅ 上線運行 |
| Apps Script 週期匯入 | ✅ 上線運行 |
| Playwright Meta 自動化 | ✅ 上線運行 |
| Meta Live Videos API | ⚠️ 受限（需 App Review） |
| Slack 錯誤通知 | 🚧 未做（規劃中） |
| GitHub Actions 排程 | 🚧 未做（規劃中） |

## 🔗 相關專案

- [`social-platform-toolkit`](https://github.com/FAUST-777/social-platform-toolkit) — TikTok 版本
- [`n8n-marketing-workflows`](https://github.com/FAUST-777/n8n-marketing-workflows) — n8n 重做版本
- [`sql-data-extraction-tools`](https://github.com/FAUST-777/sql-data-extraction-tools) — 後續 SQL 報表工具
