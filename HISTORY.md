# 開發歷程：marketing-insights-pipeline

> 這份文件記錄這個專案的「設計決策歷程」與「踩坑記錄」，給未來的你（或同事）一個 5 分鐘搞懂「當初為什麼這樣做」的快速入口。
>
> 內容從 AI 對話紀錄濃縮整理。

---

## 📌 一句話總結
**3 個月** 嘗試了 **5 種路線**，最後混合用 **Apps Script + Playwright** 解決 Meta API 對非 App-admin 帳號的限制，達成「Meta 廣告/直播洞察 → Google Sheet」的自動化。

---

## 🎯 最初需求（2026 年 1 月）

來自 [Meta Insights 自動化最初規劃](<id>)

> 「把 FB Meta business 的廣告投放數據下載，在 Meta business 的『洞察報告頁面』裡面的『內容』，篩選『媒體類型＝影片』、『時間＝今年』，最後在右上角的『匯出資料』匯出 CSV，最後拿這份要去我的企業級 google 帳號的 google sheet 自動貼上我需要的欄位。」

需要的欄位 11 個：
- 觸及人數
- 影片觀看 3 秒以上的次數
- 觀看秒 / 平均觀看秒
- 觀看影片 3 秒以上的觀眾人數
- 心情、留言和分享次數 / 心情 / 留言 / 分享
- 來自加強推廣的貼文的影片觀看 1 分鐘以上的次數
- 來自追蹤者的影片觀看 1 分鐘以上的次數

---

## 🛤️ 嘗試過的所有路線（按時間順序）

### ❌ 路線 1：直接用 Meta Graph API 抓 page insights
**嘗試**：用 Graph API Explorer，metric 設 `page_impressions_unique` 等
**結果**：error 100 — `The value must be a valid insights metric`
**原因**：metric 名稱拼錯 + 不同 endpoint 的 metric 不同

### ❌ 路線 2：用 `/{page-id}/live_videos` 抓所有直播
**嘗試**：直接呼叫 page 的 live_videos endpoint
**結果**：error 10
```
To use live-video-api on behalf of people who are not admins, 
developers and testers of your app, your use of this endpoint 
must be reviewed and approved by Facebook.
```
**致命限制**：Meta 要求 App Review 才能對「非自家 admin」用戶呼叫 live-video-api。我們不是要對自家用，是要對公司粉專用，所以被擋。

### ⚠️ 路線 3：把自己加入 App 開發者/測試者
**嘗試**：在 Meta 應用程式設定把自己加進去
**結果**：能跑了，但 `沒有取得任何影片` —— 因為要先確認 Page 也被 App 連結 + 系統使用者 token
**踩坑**：「無法新增在應用程式所屬企業管理平台擔任角色的用戶。若要將此用戶新增到應用程式，請前往企業管理平台並指派資產和存取權。」 — 必須走「企業管理平台 → 指派資產」這條路

### ❌ 路線 4：用 `/{page-id}/video_posts`
**嘗試**：改用 `video_posts` field
**結果**：error 100 — `Tried accessing nonexisting field (video_posts)` — **這個 field 根本不存在**
**教訓**：Meta 文件上有提的不一定真的可用

### ⚠️ 路線 5（半成功）：系統使用者 (System User) + 永久 Token
**做了什麼**：
1. 在 Meta Business Manager 建系統使用者 `Willie_L_Doge`
2. 給系統使用者「最高權限」+ 指派粉專資產
3. 用系統使用者產生**永久 token**（不會過期）
4. 用 token 呼叫 `/{page-id}/published_posts` 抓貼文清單
5. 篩選出 `media_type=VIDEO` 的拿到 video ID

**結果**：能拿到影片 ID + 建立時間 + permalink，**但拿不到觀看數、觸及、心情數**
**原因**：影片 insights 要打 `/{video-id}/video_insights` 另一個 endpoint，且每個 metric 名稱不同

**踩坑**：
- 系統使用者建立後權限沒選滿 → token 不夠用
- 圖形 API 介面要選對「Select app」+「Set expiration: 永不過期」
- `pages_show_list`、`ads_read`、`business_management` 等 scope 缺一不可

### ⚠️ 路線 6：每個 video ID 個別打 video_insights
**嘗試**：對每支影片 call `/{video-id}/video_insights?metric=total_video_views,total_video_view_time,...`
**結果**：部分 metric 抓到，部分仍空
**原因**：
- 影片要「足夠舊」才有完整數據
- 部分 metric 只給 admin 看
- 大量呼叫可能被 rate limit

### ✅ 路線 7（**最終正式版**）：Apps Script + 手動匯出 CSV
**緊急插隊出來的方案**：
> 「我這邊先岔開，先幫我處理另外一個緊急需求。我現在需要在我『下載』資料夾裡面把 CSV 檔案自動貼到我的某個 google sheet 上面。」

**架構**：
```
人工從 Meta 後台匯出 CSV
    ↓
存進 Google Drive 指定資料夾
    ↓
Apps Script (CSVToSheet_Overwrite.gs) 讀檔
    ↓
覆蓋到 MS訂單KOL詳細 Sheet
```

**踩坑**：
- `Exception: Access denied: DriveApp.` → 要去 [https://myaccount.google.com/permissions](https://myaccount.google.com/permissions) 刪除舊授權再重新跑
- 要在 `appsscript.json` 加 `oauthScopes`：
  ```json
  {
    "oauthScopes": [
      "https://www.googleapis.com/auth/script.external_request",
      "https://www.googleapis.com/auth/spreadsheets",
      "https://www.googleapis.com/auth/drive"
    ]
  }
  ```
- `sheet.clearContent is not a function` → `getSheetByName()` 拼錯造成回傳 null

### ✅ 路線 8：Playwright 模擬瀏覽器
**做了什麼**：用 Python + Playwright 模擬登入 Meta 後台，自動點「匯出 CSV」按鈕，把人工那步去掉
**結果**：跑通了，現在是主力自動化方案

---

## 🧮 附加開發：KOL 月度統計

對話中段被插入一個分支需求（後來變成獨立的 `sql-data-extraction-tools` repo）：

> 「我現在 google sheet 有一個 sheet "MS訂單狀態test"，要用這邊的欄位去作一些統計，把統計結果放在另外一個 sheet "MS訂單KOL詳細"」

統計邏輯：
- 月份（從待確認時間 C 欄抓）
- 排行名次（按金額加總排序）
- 當月訂單數量、金額加總
- 該 KOL 當月總額占比 %
- 當月全 KOL 加總金額

這部分後來被獨立成另一個專案，請見 [`sql-data-extraction-tools`](https://github.com/FAUST-777/sql-data-extraction-tools)。

---

## 💡 關鍵決策回顧

| 時間 | 決策 | 為什麼 |
|---|---|---|
| 2026-01 | 一開始想用 Graph API | 想全自動、長期穩定 |
| 2026-02 | 改走 Apps Script | live-video-api 卡在 review |
| 2026-02 | 系統使用者 + 永久 token | 不要人工每次更新 token |
| 2026-03 | 緊急做 CSV → Sheet | 業務需求插隊 |
| 2026-03 | 補上 `appsscript.json` oauthScopes | 解 `Access denied: DriveApp` |
| 2026-04 | 加上 Playwright 全自動 | 把人工匯出 CSV 那步也去掉 |
| 2026-05 | 跟 TikTok 平行開發 | 多平台統一 |

---

## 🧯 踩坑 Top 10（給未來的你避免重複）

1. **Meta `live-video-api` 對外部用戶要 App Review** — 別浪費時間，直接走系統使用者或 CSV 路線
2. **`video_posts` field 不存在** — 用 `/published_posts` 然後 filter `attachments.media_type=VIDEO`
3. **系統使用者建立後權限要勾全** — 沒勾全 token 缺權限
4. **App admin / Page admin 是兩件事** — 都要設好才能 call API
5. **永久 token 要在「圖形 API 介面」上產生** — 不能用一般 user access token
6. **Apps Script `Access denied: DriveApp`** — 要清舊授權 + 加 oauthScopes manifest
7. **`sheet.clearContent is not a function`** — `getSheetByName()` 拿不到表，先檢查 tab 名稱
8. **Token expire 沒人通知** — 用永久 token + service account 規避
9. **單一影片的 video_insights 慢** — 批次打 API 還是會 rate limit，要加 sleep
10. **CSV 欄位順序變動會壞掉** — 寫 Apps Script 時用「欄位名稱對應」而不是「欄位位置」

---

## 📚 完整對話索引

- [Meta Insights 自動化最初規劃](<id>) — 185 個 user queries，主要對話
- [Docker / Apps Script 手動更新](<id>) — 後續關於 cron / 手動 trigger 的討論

---

## 🚧 未完成 / 未來想做

- [ ] 換成 Meta Conversions API 拿更穩定的轉換數據
- [ ] 跟 TikTok pipeline 整合 metrics
- [ ] 加 Slack webhook 錯誤通知
- [ ] 改成 GitHub Actions 雲端排程（取代本機 cron）
- [ ] 加 unit tests
- [ ] CSV 欄位變動偵測 + 自動 mapping
- [ ] 自動 refresh token 機制（系統使用者不過期，但備援）

---

## 🔑 認證 / 環境 cheatsheet

執行需要的東西：

```bash
# 1. Google API 認證
google_oauth_client_secret.json    # OAuth client (從 Google Cloud Console 下載)
google_drive_token.json            # 第一次跑會自動產生 (cache)
service_account_key.json           # (選用) Service Account 金鑰

# 2. Meta 認證
META_ACCESS_TOKEN                  # 系統使用者永久 token
META_PAGE_ID=105909301827714       # 公司粉專 ID
META_BUSINESS_ID=1111350252728791  # 公司企管平台 ID
META_ASSET_ID=105909301827714      # 同 page ID

# 3. Google Sheet
SPREADSHEET_ID=YOUR_GOOGLE_ID  # MS訂單KOL詳細
DRIVE_FOLDER_ID=YOUR_GOOGLE_ID            # CSV 暫存 Drive
```

> ⚠️ 真正的 token / key **不在這 repo 內**，請從你的密碼管理員 / 1Password / Bitwarden 拿。
