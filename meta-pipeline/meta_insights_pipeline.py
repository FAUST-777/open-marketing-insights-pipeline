#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Meta Business Suite「洞察 → 內容」匯出 CSV，並覆寫到指定 Google 試算表工作表。

目標試算表（正式表，預設）：
  https://docs.google.com/spreadsheets/d/YOUR_GOOGLE_ID/edit?gid=190178246
  新資料預設接續在現有資料下方；整表覆寫請設 META_SHEET_APPEND=0

事前準備
----------
1) pip install -r requirements_meta_pipeline.txt
2) python -m playwright install chromium   （務必用「同一個 venv」執行，否則會找不到瀏覽器）
3) Google Cloud：建立「服務帳戶」並下載 JSON 金鑰，存成此目錄下的 service_account_key.json
4) 在試算表按「共用」，加入服務帳戶 email（編輯者）

使用方式
----------
  # 開瀏覽器 → 請你手動完成匯出（最穩），偵測到新 CSV 後自動上傳
  python meta_insights_pipeline.py

  # 只上傳（自動選專案 meta_downloads/ 或下載資料夾內最新的 .csv）
  python meta_insights_pipeline.py --upload-only

  # 只上傳指定 CSV（路徑含空格務必加引號）
  python meta_insights_pipeline.py --upload-only --csv "/path/to/ok test.csv"

  # 只開瀏覽器並等待下載（不上傳）
  python meta_insights_pipeline.py --download-only

  # 全自動失敗時才改為「等手動匯出」（除錯用）
  python meta_insights_pipeline.py --manual-fallback

  # 強制不要全自動，只用舊版「等手動下載」模式
  python meta_insights_pipeline.py --no-auto-export

與 Apps Script 的關係
----------
- 本腳本：本機／排程用 Playwright 匯出 Meta CSV → 可上傳試算表（服務帳戶）。
- 「Drive 最新 CSV → 正式表」若用 Apps Script，排程在該腳本內設定（與本檔獨立），不必為排程改 Python。
"""

from __future__ import annotations

import argparse
import csv
import glob
import os
import platform
import re
import shutil
import sys
import time
from typing import List, Optional, Set, Tuple

# -----------------------------------------------------------------------------
# 設定（可依需求修改）
# -----------------------------------------------------------------------------
META_INSIGHTS_URL = (
    "https://business.facebook.com/latest/insights/content?"
    "business_id=1111350252728791&asset_id=105909301827714"
)

# 正式表試算表（可環境變數 META_SPREADSHEET_ID 覆寫）
SPREADSHEET_ID = (
    os.environ.get("META_SPREADSHEET_ID", "").strip()
    or "YOUR_GOOGLE_ID"
)
# 工作表 gid（正式表分頁，可 META_SHEET_GID 覆寫）
SHEET_GID = int(os.environ.get("META_SHEET_GID", "190178246"))
# 預設：新資料「接續」在現有資料下方；設 META_SHEET_APPEND=0 改回整表覆寫
SHEET_APPEND_BELOW = os.environ.get("META_SHEET_APPEND", "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "overwrite",
)
# 以「影片素材編號」為唯一鍵：僅附加正式表中尚未出現的 ID（META_DEDUPE_BY_VIDEO_ID=0 關閉）
SHEET_DEDUPE_BY_VIDEO_ID = os.environ.get("META_DEDUPE_BY_VIDEO_ID", "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)

VIDEO_ID_HEADER_RE = re.compile(
    r"影片\s*素材\s*編號|Video\s*asset|Content\s*ID|Post\s*ID|媒體\s*編號|影片\s*素材",
    re.I,
)

# 寫入試算表時僅保留以下欄位（順序固定）；對應 Meta 匯出欄位名稱可能略有差異，以 regex 模糊比對
SHEET_EXPORT_COLUMNS: Tuple[str, ...] = (
    "影片素材編號",
    "粉絲專頁名稱",
    "標題",
    "時間長度（秒）",
    "發佈時間",
    "直播日期/時間",
    "觸及人數",
    "影片觀看 3 秒以上的次數",
    "影片觀看 1 分鐘以上的次數",
    "觀看秒",
    "平均觀看秒",
    "觀看影片 3 秒以上的觀眾人數",
    "觀看影片 1 分鐘以上的觀眾人數",
    "心情、留言和分享次數",
    "心情數",
    "留言",
    "分享",
)

# 每個目標欄位：多個比對樣式（任一命中即採用來源欄）；優先序為列表順序
_COLUMN_MATCHERS: Tuple[Tuple[str, Tuple[re.Pattern, ...]], ...] = (
    (
        "影片素材編號",
        (
            re.compile(r"影片\s*素材\s*編號", re.I),
            re.compile(r"Video\s*asset\s*ID|Content\s*ID|Post\s*ID|媒體\s*編號|影片\s*ID", re.I),
        ),
    ),
    (
        "粉絲專頁名稱",
        (
            re.compile(r"粉絲專頁名稱|Page\s*name", re.I),
            re.compile(r"粉絲專頁(?!.*編號)", re.I),
        ),
    ),
    ("標題", (re.compile(r"^標題$|Title", re.I),)),
    (
        "時間長度（秒）",
        (
            re.compile(r"時間長度|影片長度|長度.*秒|Duration|Length|Video\s*length", re.I),
        ),
    ),
    (
        "發佈時間",
        (
            re.compile(r"發佈時間|發佈日期|Date\s*published|Published\s*time|Posted", re.I),
        ),
    ),
    (
        "直播日期/時間",
        (
            re.compile(r"直播日期|直播時間|Live\s*(date|time|start)", re.I),
        ),
    ),
    ("觸及人數", (re.compile(r"觸及人數|Reach(?!.*廣告)", re.I),)),
    (
        "影片觀看 3 秒以上的次數",
        (
            re.compile(r"影片觀看\s*3\s*秒以上.*次數|3[\s-]*second.*video.*view|3\s*秒.*觀看.*次數", re.I),
            re.compile(r"ThruPlay|3\s*Sec", re.I),
        ),
    ),
    (
        "影片觀看 1 分鐘以上的次數",
        (
            re.compile(r"影片觀看\s*1\s*分鐘以上.*次數|1[\s-]*minute.*video|60\s*秒", re.I),
        ),
    ),
    (
        "觀看秒",
        (
            re.compile(r"^觀看秒$|總觀看秒|Seconds?\s*viewed|Video\s*seconds?\s*viewed", re.I),
        ),
    ),
    (
        "平均觀看秒",
        (
            re.compile(r"平均觀看秒|Average\s*(watch|view)|Avg\.\s*watch", re.I),
        ),
    ),
    (
        "觀看影片 3 秒以上的觀眾人數",
        (
            re.compile(r"觀看影片\s*3\s*秒以上.*觀眾|3[\s-]*second.*unique|3\s*秒.*觀眾", re.I),
        ),
    ),
    (
        "觀看影片 1 分鐘以上的觀眾人數",
        (
            re.compile(r"觀看影片\s*1\s*分鐘以上.*觀眾|1[\s-]*minute.*unique", re.I),
        ),
    ),
    (
        "心情、留言和分享次數",
        (
            re.compile(r"心情.*留言.*分享|Reactions?.*comments?.*shares?", re.I),
            re.compile(r"互動|Engagement", re.I),
        ),
    ),
    ("心情數", (re.compile(r"心情數|Reactions?(?!.*留言)", re.I),)),
    ("留言", (re.compile(r"^留言$|Comments?", re.I),)),
    ("分享", (re.compile(r"^分享$|Shares?", re.I),)),
)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
# 可設 GOOGLE_SERVICE_ACCOUNT_JSON=/絕對/路徑/金鑰.json 覆寫預設路徑
SERVICE_ACCOUNT_JSON = (
    os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    or os.path.join(SCRIPT_DIR, "service_account_key.json")
)
# Chromium 與 Chrome 分開 profile，避免切換 channel 時互相干擾
PLAYWRIGHT_USER_DIR = os.path.join(SCRIPT_DIR, ".meta-playwright-profile")
PLAYWRIGHT_USER_DIR_CHROME = os.path.join(SCRIPT_DIR, ".meta-playwright-profile-chrome")
# 預設下載到 Mac「下載項目」：~/Downloads（與 Finder 的「下載項目」相同）
# 若要改路徑： META_DOWNLOADS_DIR=/路徑 python meta_insights_pipeline.py
META_DOWNLOADS_DIR = (
    os.environ.get("META_DOWNLOADS_DIR", "").strip()
    or os.path.join(os.path.expanduser("~"), "Downloads")
)
# 成功下載後自動複製一份到此資料夾，供後續寫入 Google Sheet（與主檔同檔名）
PROJECT_MIRROR_DIR = os.path.join(SCRIPT_DIR, "meta_downloads")

# 匯出彈窗「粉絲專頁」候選名稱（擇一匹配；實際畫面常為 OP_shopTaiwan）
FANPAGE_NAME_CANDIDATES = (
    "OP_shopTaiwan",
    "op_shop",
    "OP_shop",
    "17 shop",
    "OP_SHOP",
    "17 Shop Taiwan",
)
# 用於比對 option 文字（正則）
FANPAGE_OPTION_PATTERN = re.compile(
    r"17\s*Shop\s*Taiwan|OP_shopTaiwan|17\s*shop|OP_shop",
    re.I,
)
# 「衡量指標預設值」需勾選的項目
METRIC_PRESET_ITEMS = ("成效", "觀眾")

# Chrome／Meta 有時下載成「無副檔名、僅 UUID 檔名」
UUID_FILENAME_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.I,
)

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
DRIVE_UPLOAD_SCOPE = ["https://www.googleapis.com/auth/drive.file"]
OAUTH_CLIENT_SECRET_JSON = (
    os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
    or os.path.join(SCRIPT_DIR, "google_oauth_client_secret.json")
)
DRIVE_TOKEN_JSON = (
    os.environ.get("GOOGLE_DRIVE_TOKEN_JSON", "").strip()
    or os.path.join(SCRIPT_DIR, "google_drive_token.json")
)

# 完整流程（下載+上傳）共 5 步，終端機會印 [步驟 N/5] 方便對照
STEP_TOTAL_DOWNLOAD = 5


def _phase(step: int, total: int, msg: str) -> None:
    """在終端機標示目前進度（有 flush，避免以為卡住）。"""
    print(f"[步驟 {step}/{total}] {msg}", flush=True)


def col_index_to_a1(n: int) -> str:
    """1-based 欄索引轉 A1 欄名（1->A, 27->AA）。"""
    if n < 1:
        return "A"
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def read_csv_rows(path: str) -> List[List[str]]:
    rows: List[List[str]] = []
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.reader(f):
            rows.append(row)
    return rows


def map_source_columns(headers: List[str]) -> Tuple[List[Optional[int]], List[str]]:
    """
    將來源 CSV 第一列對應到 SHEET_EXPORT_COLUMNS 順序。
    回傳 (每欄對應的來源欄索引或 None, 未匹配到的目標欄名列表)。
    """
    headers_clean = [(h or "").strip() for h in headers]
    n = len(SHEET_EXPORT_COLUMNS)
    mapping: List[Optional[int]] = [None] * n
    used: set[int] = set()
    for di, (_canonical, pats) in enumerate(_COLUMN_MATCHERS):
        for j, h in enumerate(headers_clean):
            if j in used or not h:
                continue
            for pat in pats:
                if pat.search(h):
                    mapping[di] = j
                    used.add(j)
                    break
            if mapping[di] is not None:
                break
    missing = [SHEET_EXPORT_COLUMNS[i] for i in range(n) if mapping[i] is None]
    return mapping, missing


def _csv_cell_to_sheet_str(v: object) -> str:
    """
    單一儲存格寫入試算表用的字串。
    勿用 `v or ""`：會把數字 0 變成空白（與 Apps Script 的 nzMetric_ 同理）。
    """
    if v is None:
        return ""
    if isinstance(v, str):
        return v.strip()
    return str(v)


def transform_meta_csv_for_sheet(rows: List[List[str]]) -> Tuple[List[List[str]], List[str]]:
    """
    依 SHEET_EXPORT_COLUMNS 重新排序並只保留這些欄位（表頭改為標準名稱）。
    回傳 (新表格列、缺欄清單)。
    """
    if not rows:
        return [], list(SHEET_EXPORT_COLUMNS)
    header = rows[0]
    mapping, missing = map_source_columns(header)
    out: List[List[str]] = [list(SHEET_EXPORT_COLUMNS)]
    for row in rows[1:]:
        line: List[str] = []
        for di in range(len(SHEET_EXPORT_COLUMNS)):
            src = mapping[di]
            if src is None:
                line.append("")
            else:
                raw = row[src] if src < len(row) else None
                line.append(_csv_cell_to_sheet_str(raw))
        out.append(line)
    return out, missing


def find_video_id_column_index(header_row: List[str]) -> int:
    """試算表／CSV 第一列中，找出「影片素材編號」欄索引（0-based）；找不到則 0。"""
    for i, h in enumerate(header_row):
        if h is None:
            continue
        cell = str(h).strip()
        if cell and VIDEO_ID_HEADER_RE.search(cell):
            return i
    return 0


def collect_existing_video_ids(sheet_rows: List[List[str]], id_col: int) -> Set[str]:
    """從第 2 列起收集該欄非空 ID。"""
    ids: Set[str] = set()
    for row in sheet_rows[1:]:
        if id_col < len(row):
            v = str(row[id_col]).strip()
            if v:
                ids.add(v)
    return ids


def filter_rows_by_new_video_ids(
    body_rows: List[List[str]],
    existing_ids: Set[str],
    id_col_in_data: int,
) -> Tuple[List[List[str]], int]:
    """
    僅保留「影片素材編號」尚未在 existing_ids 的列；同批內重複 ID 只保留第一筆。
    影片素材編號為空白者仍會附加（無法去重）。
    回傳 (要附加的列, 略過筆數)。
    """
    seen_batch: Set[str] = set()
    out: List[List[str]] = []
    skipped = 0
    for row in body_rows:
        if id_col_in_data < len(row):
            vid = str(row[id_col_in_data]).strip() if row[id_col_in_data] is not None else ""
        else:
            vid = ""
        if not vid:
            out.append(row)
            continue
        if vid in existing_ids or vid in seen_batch:
            skipped += 1
            continue
        seen_batch.add(vid)
        out.append(row)
    return out, skipped


def get_sheet_title_by_gid(service, spreadsheet_id: str, gid: int) -> Optional[str]:
    res = (
        service.spreadsheets()
        .get(spreadsheetId=spreadsheet_id, fields="sheets(properties(sheetId,title))")
        .execute()
    )
    for s in res.get("sheets", []):
        if s["properties"].get("sheetId") == gid:
            return s["properties"].get("title", "")
    return None


def upload_csv_to_sheet(
    csv_path: str,
    step: int = 5,
    step_total: int = STEP_TOTAL_DOWNLOAD,
    transform_columns: bool = True,
) -> bool:
    try:
        from google.oauth2.service_account import Credentials
        from googleapiclient.discovery import build
    except ImportError:
        print("請先執行: pip install google-auth google-api-python-client")
        return False

    if not os.path.isfile(SERVICE_ACCOUNT_JSON):
        print("找不到金鑰檔:", SERVICE_ACCOUNT_JSON)
        print("請將 Google 服務帳戶 JSON 放在上述路徑，並將試算表共用給該服務帳戶（編輯者）。")
        return False

    _phase(
        step,
        step_total,
        "整理欄位並寫入 Google 試算表…"
        if transform_columns
        else "正在寫入 Google 試算表（CSV 原樣）…",
    )

    creds = Credentials.from_service_account_file(SERVICE_ACCOUNT_JSON, scopes=SCOPES)
    service = build("sheets", "v4", credentials=creds)

    title = get_sheet_title_by_gid(service, SPREADSHEET_ID, SHEET_GID)
    if not title:
        print("找不到 gid=", SHEET_GID, " 的工作表，請確認網址中的 gid 是否正確。")
        return False

    raw = read_csv_rows(csv_path)
    if not raw:
        print("CSV 為空:", csv_path)
        return False

    missing_cols: List[str] = []
    if transform_columns:
        data, missing_cols = transform_meta_csv_for_sheet(raw)
        mapping, _ = map_source_columns(raw[0])
        print("【欄位對應】目標欄 ← 來源 CSV 欄名", flush=True)
        for di, name in enumerate(SHEET_EXPORT_COLUMNS):
            j = mapping[di]
            if j is not None and j < len(raw[0]):
                src_h = (raw[0][j] or "").strip()
                print(f"  {name} ← 第{j + 1} 欄「{src_h}」", flush=True)
            else:
                print(f"  {name} ← （未匹配）", flush=True)
        if missing_cols:
            print("【缺欄警告】以下欄位在來源 CSV 未匹配到，將以空白寫入：", flush=True)
            for c in missing_cols:
                print(f"  - {c}", flush=True)
        else:
            print("【欄位檢查】已對應全部 17 個欄位。", flush=True)
        print(
            f"【整理結果】{len(data) - 1} 筆資料列 × {len(SHEET_EXPORT_COLUMNS)} 欄（含表頭）",
            flush=True,
        )
    else:
        data = raw

    max_cols = max(len(r) for r in data)
    end_col = col_index_to_a1(max_cols)
    nrows = len(data)
    esc = title.replace("'", "''")

    if SHEET_APPEND_BELOW:
        res = (
            service.spreadsheets()
            .values()
            .get(spreadsheetId=SPREADSHEET_ID, range=f"'{esc}'!A1:ZZ")
            .execute()
        )
        existing = res.get("values") or []

        def _row_nonempty(row: List) -> bool:
            for c in row:
                if c is None:
                    continue
                if str(c).strip():
                    return True
            return False

        has_any = any(_row_nonempty(r) for r in existing)

        if not has_any:
            # 工作表空白：寫入表頭 + 資料（等同首次建立）
            update_range = f"'{esc}'!A1:{end_col}{nrows}"
            service.spreadsheets().values().update(
                spreadsheetId=SPREADSHEET_ID,
                range=update_range,
                valueInputOption="USER_ENTERED",
                body={"values": data},
            ).execute()
            print(
                f"已寫入（含表頭）{nrows} 列 × {max_cols} 欄 → 工作表「{title}」",
                flush=True,
            )
            return True

        # 已有資料：只附加「資料列」，不重複表頭
        body_rows = data[1:] if len(data) > 1 else []
        if not body_rows:
            print("沒有資料列可附加（僅表頭或空資料）。", flush=True)
            return True

        if SHEET_DEDUPE_BY_VIDEO_ID:
            header_existing = existing[0] if existing else []
            id_col_sheet = find_video_id_column_index(header_existing)
            existing_ids = collect_existing_video_ids(existing, id_col_sheet)
            id_col_data = (
                0
                if transform_columns
                else find_video_id_column_index(data[0] if data else [])
            )
            body_rows, skipped_dup = filter_rows_by_new_video_ids(
                body_rows, existing_ids, id_col_data
            )
            print(
                f"【影片素材編號】正式表已有 {len(existing_ids)} 個不重複 ID；"
                f"本次略過已存在／重複 {skipped_dup} 筆。",
                flush=True,
            )
            if not body_rows:
                print("沒有新影片素材編號可附加（全部已存在）。", flush=True)
                return True

        service.spreadsheets().values().append(
            spreadsheetId=SPREADSHEET_ID,
            range=f"'{esc}'!A1:ZZ",
            valueInputOption="USER_ENTERED",
            insertDataOption="INSERT_ROWS",
            body={"values": body_rows},
        ).execute()
        print(
            f"已接續附加 {len(body_rows)} 列（不含表頭）→ 工作表「{title}」現有資料下方",
            flush=True,
        )
        return True

    # --- 整表覆寫模式（META_SHEET_APPEND=0）---
    clear_range = f"'{esc}'!A:ZZ"
    service.spreadsheets().values().clear(
        spreadsheetId=SPREADSHEET_ID,
        range=clear_range,
        body={},
    ).execute()

    update_range = f"'{esc}'!A1:{end_col}{nrows}"
    service.spreadsheets().values().update(
        spreadsheetId=SPREADSHEET_ID,
        range=update_range,
        valueInputOption="USER_ENTERED",
        body={"values": data},
    ).execute()

    print(f"已覆寫 {nrows} 列 × {max_cols} 欄 → 工作表「{title}」", flush=True)
    return True


def _watched_directories() -> List[str]:
    """同時監聽：系統下載、桌面、主下載目錄、專案 meta_downloads（去重）。"""
    dirs = [
        os.path.expanduser("~/Downloads"),
        os.path.expanduser("~/Desktop"),
        META_DOWNLOADS_DIR,
        PROJECT_MIRROR_DIR,
    ]
    seen: set[str] = set()
    out: List[str] = []
    for d in dirs:
        if not d:
            continue
        a = os.path.normpath(os.path.abspath(d))
        if a in seen:
            continue
        seen.add(a)
        out.append(d)
    return out


def sniff_download_file_kind(path: str) -> Optional[str]:
    """
    辨識無副檔名下載：'csv'（含 UTF-8 BOM）、'xlsx'（ZIP／OOXML）。
    """
    try:
        with open(path, "rb") as f:
            head = f.read(16384)
    except OSError:
        return None
    if len(head) < 4:
        return None
    if head.startswith(b"PK\x03\x04"):
        return "xlsx"
    if head.startswith(b"\xef\xbb\xbf"):
        return "csv"
    try:
        text = head.decode("utf-8", errors="strict")
    except Exception:
        try:
            text = head.decode("utf-8", errors="replace")
        except Exception:
            return None
    if len(text) >= 8 and "\n" in text and ("," in text or "\t" in text):
        return "csv"
    return None


def normalize_downloaded_file(path: str) -> str:
    """
    無副檔名、或檔名為 UUID 時，依內容重新命名為 .csv / .xlsx，方便試算表流程使用。
    """
    if not path or not os.path.isfile(path):
        return path
    base = os.path.basename(path)
    name, ext = os.path.splitext(base)
    ext_lower = ext.lower()
    known = (".csv", ".xlsx", ".xls", ".zip")
    need = (not ext_lower) or (ext_lower not in known) or bool(UUID_FILENAME_RE.match(name))
    if not need:
        return path
    kind = sniff_download_file_kind(path)
    if not kind:
        print(
            f"[提示] 無法辨識檔案類型（若下載未完成請稍候再試）：{path}",
            flush=True,
        )
        return path
    suffix = ".csv" if kind == "csv" else ".xlsx"
    dirname = os.path.dirname(path)
    new_path = os.path.join(dirname, name + suffix)
    if os.path.exists(new_path):
        new_path = os.path.join(dirname, f"{name}_{int(time.time())}{suffix}")
    try:
        os.rename(path, new_path)
        print(f"[自動] 無副檔名／UUID 檔已依內容重新命名為：{new_path}", flush=True)
        return new_path
    except OSError as e:
        print(f"[自動] 重新命名失敗：{e}", flush=True)
        return path


def mirror_export_to_project(primary_path: str) -> str:
    """
    主檔保留在 META_DOWNLOADS_DIR（預設 ~/Downloads）；
    複製一份到 PROJECT_MIRROR_DIR，上傳試算表時優先使用專案內路徑。
    設 META_NO_PROJECT_MIRROR=1 可關閉複製。
    """
    if not primary_path or not os.path.isfile(primary_path):
        return primary_path
    primary_path = normalize_downloaded_file(primary_path)
    if not primary_path or not os.path.isfile(primary_path):
        return primary_path
    if os.environ.get("META_NO_PROJECT_MIRROR", "").strip() in ("1", "true", "True", "yes", "YES"):
        return primary_path
    proj_abs = os.path.normpath(os.path.abspath(PROJECT_MIRROR_DIR))
    p_abs = os.path.normpath(os.path.abspath(primary_path))
    if p_abs.startswith(proj_abs + os.sep):
        return primary_path
    os.makedirs(proj_abs, exist_ok=True)
    base = os.path.basename(primary_path)
    mirror = os.path.join(proj_abs, base)
    try:
        shutil.copy2(primary_path, mirror)
        print(
            f"[自動] 已複製到專案資料夾（寫入 Google Sheet 用）：{mirror}",
            flush=True,
        )
        return mirror
    except Exception as e:
        print(f"[自動] 複製到專案資料夾失敗，改用主檔：{e}", flush=True)
        return primary_path


def _list_export_files() -> List[str]:
    """專案要偵測的匯出檔（僅 .csv 會自動上傳；.xlsx 會提示）。"""
    out: List[str] = []
    for d in _watched_directories():
        if not os.path.isdir(d):
            continue
        for pat in ("*.csv", "*.CSV", "*.xlsx", "*.XLSX"):
            out.extend(glob.glob(os.path.join(d, pat)))
    return out


def _snapshot_downloads() -> dict:
    """各監聽路徑內檔案 → 最後修改時間。"""
    snap = {}
    for path in _list_export_files():
        try:
            snap[path] = os.path.getmtime(path)
        except OSError:
            continue
    # 無副檔名、僅 UUID（Chrome 常見）
    for d in _watched_directories():
        if not os.path.isdir(d):
            continue
        try:
            for fn in os.listdir(d):
                if os.path.splitext(fn)[1] != "":
                    continue
                if not UUID_FILENAME_RE.match(fn):
                    continue
                fp = os.path.join(d, fn)
                if not os.path.isfile(fp):
                    continue
                try:
                    snap[fp] = os.path.getmtime(fp)
                except OSError:
                    continue
        except OSError:
            continue
    return snap


def wait_for_new_csv(
    start_ts: float,
    snap: dict,
    wait_seconds: int,
    heartbeat_sec: int = 30,
    step_no: int = 4,
    step_total: int = STEP_TOTAL_DOWNLOAD,
    page=None,
) -> Optional[str]:
    """輪詢：新出現的 CSV，或同名檔案被覆寫（mtime 變新）。定期印出等候訊息。"""
    dirs_hint = "、".join(_watched_directories())
    _phase(
        step_no,
        step_total,
        f"正在監聽以下資料夾的新檔：{dirs_hint}"
        " — 程式執行中，不是卡住。"
        " 請在「腳本開啟的」瀏覽器完成「匯出→產生」；"
        f"約每 {heartbeat_sec} 秒回報一次。",
    )
    deadline = time.time() + wait_seconds
    last_beat = 0.0
    xlsx_warned = False
    while time.time() < deadline:
        for path in _list_export_files():
            try:
                m = os.path.getmtime(path)
                old = snap.get(path)
                if old is None or m > old:
                    if m < start_ts - 2:
                        continue
                    lower = path.lower()
                    if lower.endswith(".xlsx"):
                        if not xlsx_warned:
                            print(
                                "[提示] 偵測到新的 .xlsx，但本腳本自動上傳僅支援 .csv。"
                                " 請在 Meta 匯出時選 CSV，或匯出後另存 CSV 到上述資料夾。",
                                flush=True,
                            )
                            xlsx_warned = True
                        continue
                    if lower.endswith(".csv"):
                        return path
            except OSError:
                continue
        now = time.time()
        if now - last_beat >= heartbeat_sec:
            left = int(deadline - now)
            url_hint = ""
            try:
                if page is not None:
                    url_hint = f" 目前網址：{page.url[:120]}{'…' if len(page.url or '') > 120 else ''}"
            except Exception:
                pass
            print(
                f"[步驟 {step_no}/{step_total} · 等候 CSV] 尚未偵測到新 .csv，剩餘約 {left} 秒。"
                " 請在「腳本開啟的」瀏覽器（勿用另一個 Chrome 視窗）完成匯出。"
                f"{url_hint}",
                flush=True,
            )
            last_beat = now
        time.sleep(2)
    return None


def _url_looks_like_login(url: str) -> bool:
    """
    僅在「明確像登入／驗證」時回 True。
    注意：不可用 'login' in url 這種寬鬆判斷，query 參數裡常出現 login 字樣會誤判。
    """
    if not url:
        return False
    u = url.strip().lower()
    if "insights/content" in u:
        return False
    patterns = (
        r"facebook\.com/login(\?|/|$)",
        r"m\.facebook\.com/login",
        r"facebook\.com/login\.php",
        r"facebook\.com/checkpoint",
        r"facebook\.com/two_factor",
        r"facebook\.com/two_step_verification",
        r"facebook\.com/dialog/oauth",
        r"facebook\.com/device",
        r"business\.facebook.com/business/login",
    )
    return any(re.search(p, u) for p in patterns)


def _find_page_with_insights(context) -> Optional[object]:
    """Meta 常在登入後用『新分頁』開啟洞察；掃描所有分頁網址。"""
    try:
        for pg in list(context.pages):
            try:
                u = (pg.url or "").lower()
                if "insights/content" in u:
                    return pg
            except Exception:
                continue
    except Exception:
        pass
    return None


def ensure_insights_content_page(page, context, max_wait_sec: int = 900):
    """
    先開洞察網址；若停在登入/驗證，等使用者完成後再帶回「洞察→內容」。
    登入後若被導到動態牆等頁面，會自動再導向洞察網址。
    若洞察開在『另一個分頁』，會自動切到該分頁。
    回傳：應使用的 Page（含洞察頁的那個分頁）。
    """
    _phase(2, STEP_TOTAL_DOWNLOAD, "開啟／確認「洞察→內容」頁面（若出現登入請在此視窗完成）…")
    page.goto(META_INSIGHTS_URL, wait_until="domcontentloaded", timeout=120000)

    deadline = time.time() + max_wait_sec
    last_login_hint = 0.0
    last_redirect_hint = 0.0
    while time.time() < deadline:
        # 優先：任一分頁若已是洞察頁（登入後常開新分頁）
        p_ins = _find_page_with_insights(context)
        if p_ins is not None:
            try:
                p_ins.bring_to_front()
            except Exception:
                pass
            _phase(2, STEP_TOTAL_DOWNLOAD, "已進入「洞察→內容」頁面（已偵測到對應分頁）。")
            return p_ins

        try:
            url = page.url or ""
        except Exception:
            url = ""

        # 主分頁網址已是洞察
        if "insights/content" in url.lower():
            _phase(2, STEP_TOTAL_DOWNLOAD, "已進入「洞察→內容」頁面。")
            return page

        if _url_looks_like_login(url):
            if time.time() - last_login_hint > 15:
                print(
                    "目前『此分頁』仍顯示登入或安全驗證 — 請在 Playwright 視窗內完成登入／2FA。"
                    " 若你已登入且洞察在『另一個分頁』，請勿關閉該分頁，腳本會自動偵測。",
                    flush=True,
                )
                last_login_hint = time.time()
            time.sleep(2)
            continue

        # 已登入但主分頁不在洞察：導向洞察網址
        if time.time() - last_redirect_hint > 15:
            print("登入完成，正在帶你到「洞察 → 內容」…", flush=True)
            last_redirect_hint = time.time()
        try:
            page.goto(META_INSIGHTS_URL, wait_until="domcontentloaded", timeout=120000)
        except Exception as e:
            print("重新載入洞察頁時發生錯誤（可手動貼網址到網址列）:", e, flush=True)
        time.sleep(2)

    _phase(
        2,
        STEP_TOTAL_DOWNLOAD,
        "等待逾時：若仍看不到洞察頁，請手動在網址列貼上洞察網址後再匯出。",
    )
    p_ins = _find_page_with_insights(context)
    return p_ins if p_ins is not None else page


def _get_visible_dialog(page):
    """取得目前可見的 dialog（匯出衡量指標／下載小視窗）。"""
    dlg = page.get_by_role("dialog")
    if dlg.count() > 0:
        try:
            first = dlg.first
            first.wait_for(state="visible", timeout=5000)
            return first
        except Exception:
            pass
    return None


def _scroll_export_dialog(dialog) -> None:
    """彈窗內可能需捲動才看得到『衡量指標預設值』。"""
    for txt in ("衡量指標預設值", "Metric preset", "衡量指標"):
        try:
            dialog.get_by_text(txt, exact=False).first.scroll_into_view_if_needed(timeout=5000)
            time.sleep(0.35)
            return
        except Exception:
            continue
    try:
        dialog.evaluate("el => { el.scrollTop = Math.min(el.scrollTop + 400, el.scrollHeight); }")
        time.sleep(0.3)
    except Exception:
        pass


def _modal_pick_fanpage_multiselect(dialog, page) -> bool:
    """
    Meta 新版：粉絲專頁為『搜尋列 + 多選 checkbox + 全選』，不是單選 option。
    """
    time.sleep(0.35)
    # 搜尋框
    typed = False
    for loc in (
        page.get_by_placeholder(re.compile(r"搜尋|Search|Find", re.I)),
        dialog.get_by_placeholder(re.compile(r"搜尋|Search|Find", re.I)),
        page.locator('input[placeholder*="搜"]'),
        page.locator('input[placeholder*="Search"]'),
        page.locator('input[role="searchbox"]'),
        dialog.locator('input[type="text"]').first,
    ):
        try:
            if loc.count() > 0:
                loc.first.click(timeout=5000)
                time.sleep(0.2)
                if platform.system() == "Darwin":
                    page.keyboard.press("Meta+A")
                else:
                    page.keyboard.press("Control+A")
                time.sleep(0.06)
                page.keyboard.type("OP_shopTaiwan", delay=35)
                typed = True
                print("[自動] 已在搜尋框輸入 OP_shopTaiwan（多選列表）", flush=True)
                time.sleep(1.0)
                break
        except Exception:
            continue
    if not typed:
        try:
            page.keyboard.type("OP_shopTaiwan", delay=35)
            time.sleep(0.8)
            print("[自動] 已直接鍵入 OP_shopTaiwan（無法鎖定搜尋框）", flush=True)
        except Exception:
            pass

    # 勾選 OP_shopTaiwan
    for cb_try in (
        lambda: page.get_by_role("checkbox", name=re.compile(r"OP_shopTaiwan", re.I)),
        lambda: dialog.get_by_role("checkbox", name=re.compile(r"OP_shopTaiwan", re.I)),
        lambda: page.locator(
            "xpath=//*[contains(.,'OP_shopTaiwan')]//input[@type='checkbox']"
        ),
        lambda: page.locator("label").filter(has_text=re.compile(r"OP_shopTaiwan", re.I)).locator(
            "input[type='checkbox']"
        ),
    ):
        try:
            cb = cb_try()
            if cb.count() > 0:
                el = cb.first
                if not el.is_checked():
                    el.click(timeout=6000)
                else:
                    el.click(timeout=2000)
                print("[自動] 已處理 OP_shopTaiwan 核取方塊", flush=True)
                time.sleep(0.45)
                try:
                    page.keyboard.press("Escape")
                except Exception:
                    pass
                time.sleep(0.45)
                return True
        except Exception:
            continue

    # 點擊整列（勾選列）
    try:
        row = page.locator("div").filter(has_text=re.compile(r"OP_shopTaiwan", re.I)).first
        if row.count() > 0:
            row.click(timeout=6000)
            print("[自動] 已點擊 OP_shopTaiwan 列（多選）", flush=True)
            time.sleep(0.45)
            page.keyboard.press("Escape")
            time.sleep(0.45)
            return True
    except Exception:
        pass
    return False


def _click_matching_fanpage_option(page) -> bool:
    """
    下拉已開：只接受『明確點到』符合 OP_shop / OP_shopTaiwan 的 option。
    不再用 Enter 結束（會誤判成功）。
    """
    # 先找明確文字（含 OP_shopTaiwan）
    for pat in (
        FANPAGE_OPTION_PATTERN,
        re.compile(r"OP_shopTaiwan", re.I),
        re.compile(r"17\s*Shop\s*Taiwan", re.I),
    ):
        try:
            opt = page.locator("[role='option']").filter(has_text=pat).first
            if opt.count() > 0:
                opt.scroll_into_view_if_needed(timeout=3000)
                opt.click(timeout=8000)
                print("[自動] 已點選粉絲專頁 option（文字匹配）", flush=True)
                time.sleep(0.6)
                return True
        except Exception:
            continue

    for cand in FANPAGE_NAME_CANDIDATES:
        try:
            page.locator("[role='option']").filter(
                has_text=re.compile(re.escape(cand), re.I)
            ).first.click(timeout=7000)
            print(f"[自動] 已點選粉絲專頁 option：{cand}", flush=True)
            time.sleep(0.6)
            return True
        except Exception:
            continue
    # 部分介面用 div 包文字、無 role=option
    try:
        page.locator("div").filter(has_text=re.compile(r"OP_shopTaiwan", re.I)).first.click(
            timeout=6000
        )
        print("[自動] 已點選粉絲專頁（div 文字 OP_shopTaiwan）", flush=True)
        time.sleep(0.6)
        return True
    except Exception:
        pass
    return False


def _modal_pick_option_after_filter(page) -> bool:
    """下拉已開：輸入篩選字，再強制點選符合的 option（必須 _click_matching_fanpage_option 成功）。"""
    try:
        cb = page.locator('[role="combobox"][aria-expanded="true"]').first
        if cb.count() > 0:
            cb.click(timeout=4000)
    except Exception:
        pass

    for text in ("OP_shopTaiwan", "op_shop", "OP_shop", "17"):
        try:
            if platform.system() == "Darwin":
                page.keyboard.press("Meta+A")
            else:
                page.keyboard.press("Control+A")
            time.sleep(0.08)
            page.keyboard.type(text, delay=55)
            time.sleep(1.2)
            if _click_matching_fanpage_option(page):
                return True
        except Exception:
            continue

    return _click_matching_fanpage_option(page)


def _locate_fanpage_combobox(dialog):
    """優先依 accessible name 找『粉絲專頁』欄位，避免誤點日期範圍。"""
    try:
        by_name = dialog.get_by_role(
            "combobox",
            name=re.compile(r"粉絲專頁|Fan page|Facebook page", re.I),
        )
        if by_name.count() > 0:
            return by_name.first
    except Exception:
        pass
    try:
        near = dialog.locator("text=粉絲專頁").first.locator(
            "xpath=following::*[@role='combobox'][1]"
        )
        if near.count() > 0:
            return near
    except Exception:
        pass
    return None


def _modal_fill_fanpage(dialog, page) -> bool:
    """
    彈窗內：粉絲專頁 → 選 OP_shopTaiwan。
    必須『點到 option』才算成功，不可只用 Enter。
    """
    time.sleep(0.4)

    n_combo = dialog.locator('[role="combobox"]').count()
    print(f"[自動] 彈窗內偵測到 {n_combo} 個 combobox", flush=True)

    def _try_pick_after_open(label: str, loc) -> bool:
        try:
            loc.scroll_into_view_if_needed(timeout=5000)
            loc.click(timeout=12000)
            print(f"[自動] 已點擊：{label}", flush=True)
        except Exception as e:
            print(f"[自動] 點擊失敗 {label}：{e}", flush=True)
            return False
        time.sleep(0.8)
        # 新版 UI：搜尋 + 多選 checkbox（優先）
        if _modal_pick_fanpage_multiselect(dialog, page):
            return True
        try:
            page.locator("[role='option']").first.wait_for(state="visible", timeout=12000)
        except Exception:
            pass
        if _modal_pick_option_after_filter(page):
            return True
        try:
            page.keyboard.press("Escape")
            time.sleep(0.45)
        except Exception:
            pass
        return False

    named = _locate_fanpage_combobox(dialog)
    if named is not None and _try_pick_after_open("粉絲專頁（名稱／鄰近）", named):
        return True

    for idx in range(min(n_combo, 4) if n_combo else 0):
        if _try_pick_after_open(f"第 {idx + 1} 個 combobox", dialog.locator('[role="combobox"]').nth(idx)):
            return True

    for click_open in (
        lambda: dialog.locator('[aria-haspopup="listbox"]').first.click(timeout=12000),
        lambda: dialog.get_by_label(re.compile(r"粉絲專頁|Fan page", re.I)).click(timeout=10000),
    ):
        try:
            click_open()
            print("[自動] 備援：listbox／label", flush=True)
            time.sleep(0.8)
            try:
                page.locator("[role='option']").first.wait_for(state="visible", timeout=8000)
            except Exception:
                pass
            if _modal_pick_fanpage_multiselect(dialog, page):
                return True
            if _modal_pick_option_after_filter(page):
                return True
        except Exception:
            continue

    print("[自動] 無法選取粉絲專頁（請確認列表是否出現 OP_shopTaiwan）", flush=True)
    return False


def _modal_fill_metric_presets(dialog, page) -> bool:
    """彈窗內：衡量指標預設值 → 勾選 成效、觀眾（多選下拉／checkbox 皆嘗試）。"""
    opened = False
    for opener in (
        lambda: dialog.get_by_role(
            "combobox",
            name=re.compile(r"衡量指標預設|Metric preset|preset", re.I),
        ).click(timeout=10000),
        lambda: dialog.locator("text=衡量指標預設值").first.click(timeout=9000),
        lambda: dialog.locator('[aria-label*="衡量指標"]').first.click(timeout=9000),
        lambda: dialog.locator("text=衡量指標預設值").locator(
            "xpath=following::*[@role='combobox' or @role='button'][1]"
        ).click(timeout=9000),
    ):
        try:
            opener()
            print("[自動] 已展開「衡量指標預設值」", flush=True)
            opened = True
            time.sleep(1.0)
            break
        except Exception:
            continue

    if not opened:
        print("[自動] 無法展開衡量指標預設值欄位", flush=True)

    ok = 0
    for item in METRIC_PRESET_ITEMS:
        clicked = False
        for scope in (dialog, page):
            try:
                scope.get_by_role("checkbox", name=re.compile(rf"^{re.escape(item)}$", re.I)).first.click(
                    timeout=4000
                )
                clicked = True
                break
            except Exception:
                pass
            try:
                scope.get_by_role("menuitemcheckbox", name=item).first.click(timeout=4000)
                clicked = True
                break
            except Exception:
                pass
            try:
                scope.locator("[role='option']").filter(has_text=re.compile(rf"^{re.escape(item)}$")).first.click(
                    timeout=5000
                )
                clicked = True
                break
            except Exception:
                pass
            try:
                scope.get_by_text(item, exact=True).first.click(timeout=4000)
                clicked = True
                break
            except Exception:
                pass
        if clicked:
            ok += 1
            print(f"[自動] 已勾選衡量指標：{item}", flush=True)
            time.sleep(0.4)
        else:
            print(f"[自動] 未能勾選：{item}", flush=True)

    try:
        page.keyboard.press("Escape")
        time.sleep(0.3)
    except Exception:
        pass
    return ok >= 1


def _modal_ensure_video_selected(dialog) -> None:
    """內容層級選「影片」（若尚未選）。"""
    try:
        vid = dialog.get_by_role("radio", name=re.compile("影片|Video", re.I))
        if vid.count() > 0 and not vid.first.is_checked():
            vid.first.click(timeout=5000)
            print("[自動] 已選內容層級：影片", flush=True)
    except Exception:
        try:
            dialog.locator("label").filter(has_text=re.compile(r"^影片$")).first.click(timeout=4000)
            print("[自動] 已選內容層級：影片（label）", flush=True)
        except Exception:
            pass


def _click_first_export_data_button(page) -> bool:
    """內容頁上點第一個『匯出資料』（用來開啟衡量指標彈窗）。"""
    for fr in page.frames:
        try:
            b = fr.get_by_role("button", name=re.compile(r"匯出資料|Export\s*data", re.I))
            if b.count() > 0:
                b.first.click(timeout=20000)
                print("[自動] 已點擊「匯出資料」（開啟設定彈窗）", flush=True)
                return True
        except Exception:
            continue
    try:
        page.locator("text=匯出資料").first.click(timeout=15000)
        print("[自動] 已點擊「匯出資料」（文字）", flush=True)
        return True
    except Exception:
        return False


def _refresh_content_via_overview(page) -> None:
    """
    Meta 前端常有快取：先切到「總覽」，再回「內容」可刷新影片列表。
    失敗不拋錯，僅記錄。
    """
    def _click_nav(label_re: re.Pattern) -> bool:
        for fr in page.frames:
            try:
                nav = fr.get_by_role("link", name=label_re)
                if nav.count() > 0:
                    nav.first.click(timeout=8000)
                    return True
            except Exception:
                pass
            try:
                btn = fr.get_by_role("button", name=label_re)
                if btn.count() > 0:
                    btn.first.click(timeout=8000)
                    return True
            except Exception:
                pass
            try:
                txt = fr.get_by_text(label_re, exact=False)
                if txt.count() > 0:
                    txt.first.click(timeout=8000)
                    return True
            except Exception:
                pass
        return False

    def _dismiss_overlay_banners() -> None:
        """
        關閉可能遮住左側導覽的蓋板／提示（回顧、教學、公告）。
        嘗試多種常見按鈕文字與 close icon，失敗不拋錯。
        """
        close_patterns = (
            re.compile(r"關閉|Close|Got it|知道了|我知道了|稍後|Not now|略過|Skip", re.I),
            re.compile(r"×|✕|x", re.I),
        )
        for _ in range(4):
            clicked_any = False
            for fr in page.frames:
                for pat in close_patterns:
                    for role in ("button", "link"):
                        try:
                            el = fr.get_by_role(role, name=pat)
                            if el.count() > 0 and el.first.is_visible():
                                el.first.click(timeout=3000)
                                clicked_any = True
                                print("[自動] 已關閉覆蓋提示（button/link）", flush=True)
                                time.sleep(0.35)
                                break
                        except Exception:
                            pass
                    if clicked_any:
                        break
                if clicked_any:
                    break
                # 備援：dialog 右上角常見關閉鈕
                try:
                    dlg = fr.get_by_role("dialog")
                    if dlg.count() > 0 and dlg.first.is_visible():
                        xbtn = dlg.first.locator(
                            "button[aria-label*='關閉'],button[aria-label*='close'],button[title*='關閉'],button[title*='Close']"
                        )
                        if xbtn.count() > 0:
                            xbtn.first.click(timeout=2500)
                            clicked_any = True
                            print("[自動] 已關閉覆蓋提示（dialog close）", flush=True)
                            time.sleep(0.35)
                except Exception:
                    pass
            if not clicked_any:
                break

    try:
        if _click_nav(re.compile(r"^總覽$|Overview", re.I)):
            print("[自動] 已切到「總覽」刷新快取", flush=True)
            time.sleep(1.6)
            _dismiss_overlay_banners()
        else:
            print("[自動] 未找到「總覽」導覽，略過刷新", flush=True)
            return

        _dismiss_overlay_banners()
        if _click_nav(re.compile(r"^內容$|Content", re.I)):
            print("[自動] 已回到「內容」頁，等待列表更新…", flush=True)
            time.sleep(2.2)
            try:
                page.wait_for_load_state("networkidle", timeout=25000)
            except Exception:
                pass
        else:
            print("[自動] 無法切回「內容」，改用網址直接導回內容頁…", flush=True)
            try:
                page.goto(META_INSIGHTS_URL, wait_until="domcontentloaded", timeout=90000)
                time.sleep(1.8)
                try:
                    page.wait_for_load_state("networkidle", timeout=25000)
                except Exception:
                    pass
            except Exception as e2:
                print(f"[自動] 直接導回內容頁也失敗，沿用目前頁面：{e2}", flush=True)
    except Exception as e:
        print(f"[自動] 內容刷新步驟失敗（略過）：{e}", flush=True)


def _click_export_data_for_download_after_generate(page) -> bool:
    """
    「產生」之後：應觸發下載或小型選單，而不是再開一次完整匯出精靈。
    若頁面上有兩個以上『匯出資料』，優先點第二個（第一個常是開設定彈窗）。
    """
    for fr in page.frames:
        try:
            b = fr.get_by_role("button", name=re.compile(r"匯出資料|Export\s*data", re.I))
            n = b.count()
            if n >= 2:
                b.nth(1).click(timeout=22000)
                print(
                    "[自動] 已點擊第二個「匯出資料」（下載／歷史匯出；避免與開設定為同一顆）",
                    flush=True,
                )
                return True
            if n == 1:
                b.first.click(timeout=22000)
                print(
                    "[自動] 已點擊「匯出資料」（頁面僅一顆；觸發下載或選單）",
                    flush=True,
                )
                return True
        except Exception:
            continue
    try:
        loc = page.locator("text=匯出資料")
        if loc.count() >= 2:
            loc.nth(1).click(timeout=18000)
            print("[自動] 已點擊第二處「匯出資料」文字", flush=True)
            return True
        if loc.count() == 1:
            loc.first.click(timeout=18000)
            print("[自動] 已點擊「匯出資料」文字（僅一處）", flush=True)
            return True
    except Exception:
        pass
    return False


def _dismiss_export_metric_wizard_if_open(page) -> None:
    """若誤開『匯出衡量指標資料』大彈窗，先關掉再試下載按鈕。"""
    dlg = page.get_by_role("dialog").filter(
        has_text=re.compile(r"匯出衡量指標|Export.*metric|衡量指標", re.I)
    )
    try:
        if dlg.count() > 0 and dlg.first.is_visible():
            print("[自動] 偵測到又開啟匯出設定彈窗，按 Escape 關閉…", flush=True)
            page.keyboard.press("Escape")
            time.sleep(0.55)
    except Exception:
        pass


def _wait_and_click_download(page, max_wait_sec: float = 24.0) -> bool:
    """
    小視窗／選單／列上的『下載』『Download』。
    Meta 常延遲顯示選單，且第一個匹配的節點可能是隱藏的 → 輪詢「可見」節點再點。
    """
    name_re = re.compile(r"下載|Download", re.I)
    deadline = time.time() + max_wait_sec
    last_log = 0.0
    while time.time() < deadline:
        if time.time() - last_log > 7:
            print("[自動] 仍搜尋可點擊的「下載」…（選單可能尚未展開）", flush=True)
            last_log = time.time()
        for fr in page.frames:
            for role in ("button", "link", "menuitem"):
                try:
                    loc = fr.get_by_role(role, name=name_re)
                    cnt = int(loc.count())
                    for i in range(min(cnt, 10)):
                        try:
                            cand = loc.nth(i)
                            if cand.is_visible():
                                cand.scroll_into_view_if_needed(timeout=3000)
                                cand.click(timeout=8000)
                                print(
                                    f"[自動] 已點擊下載相關控制（{role}，第 {i + 1} 個，可見）",
                                    flush=True,
                                )
                                time.sleep(0.55)
                                return True
                        except Exception:
                            continue
                except Exception:
                    continue
        # 常見：文字在 div[role=button] 或 span（非原生 button）
        try:
            rb = page.locator("[role='button']").filter(
                has_text=re.compile(r"^(下載|Download)$", re.I)
            )
            for i in range(min(int(rb.count()), 8)):
                try:
                    c = rb.nth(i)
                    if c.is_visible():
                        c.click(timeout=7000)
                        print("[自動] 已點擊 [role=button]「下載」", flush=True)
                        time.sleep(0.5)
                        return True
                except Exception:
                    continue
        except Exception:
            pass
        try:
            sp = page.locator("span").filter(
                has_text=re.compile(r"^(下載|Download)$", re.I)
            )
            for i in range(min(int(sp.count()), 8)):
                try:
                    c = sp.nth(i)
                    if c.is_visible():
                        c.click(timeout=7000)
                        print("[自動] 已點擊 span「下載」", flush=True)
                        time.sleep(0.5)
                        return True
                except Exception:
                    continue
        except Exception:
            pass
        for txt, exact in (("下載", True), ("Download", True)):
            try:
                el = page.get_by_text(txt, exact=exact).first
                if el.is_visible():
                    el.click(timeout=7000)
                    print(f"[自動] 已點擊文字「{txt}」", flush=True)
                    time.sleep(0.5)
                    return True
            except Exception:
                pass
        time.sleep(0.4)
    print(
        "[自動] 逾時未點到「下載」：請改 --manual-fallback 手動點下載，"
        "或確認「產生」完成後是否出現匯出列表。",
        flush=True,
    )
    return False


def _is_blankish_url(url: str) -> bool:
    u = (url or "").strip().lower()
    return u in ("about:blank", "about:") or u.startswith("about:blank")


def _post_download_click_handle_blank_tabs(
    page,
    pending_dl: List,
    timeout_sec: float = 28.0,
) -> None:
    """
    Meta 點「下載」後常開新分頁 about:blank（之後才導向 blob／下載），
    若一直空白會讓人以為卡住。此處：主頁帶到前景、短等 download 事件；
    逾時仍全為空白則關閉空白分頁，避免卡在新分頁。
    """
    ctx = page.context
    main = page
    end = time.time() + timeout_sec
    last_beat = 0.0
    while time.time() < end:
        if pending_dl:
            return
        if time.time() - last_beat > 6:
            print("[自動] 等候下載事件或新分頁導向…（若前景空白分頁可忽略）", flush=True)
            last_beat = time.time()
        try:
            main.bring_to_front()
        except Exception:
            pass
        extras = [p for p in ctx.pages if p != main]
        if not extras:
            return
        any_navigated = False
        for p in extras:
            try:
                if not _is_blankish_url(p.url or ""):
                    any_navigated = True
                    break
            except Exception:
                any_navigated = True
                break
        if any_navigated:
            print("[自動] 新分頁已導向（非空白），繼續等候下載…", flush=True)
            return
        time.sleep(0.4)

    for p in list(ctx.pages):
        if p == main:
            continue
        try:
            if _is_blankish_url(p.url or ""):
                print("[自動] 關閉未導向的 about:blank 分頁（下載若已觸發，檔案仍會進下載資料夾）", flush=True)
                p.close()
        except Exception:
            pass
    try:
        main.bring_to_front()
    except Exception:
        pass


def _find_new_export_file_since(start_ts: float, snap_before: dict) -> Optional[str]:
    """在監聽資料夾內尋找產生後新出現或更新的 .csv（必要時含 .xlsx、UUID 無副檔名）。"""
    for path in _list_export_files():
        try:
            m = os.path.getmtime(path)
            if m < start_ts - 2:
                continue
            old = snap_before.get(path)
            if old is None or m > old:
                lower = path.lower()
                if lower.endswith(".csv"):
                    return normalize_downloaded_file(path)
                if lower.endswith(".xlsx"):
                    return path
        except OSError:
            continue
    for d in _watched_directories():
        if not os.path.isdir(d):
            continue
        try:
            for fn in os.listdir(d):
                if os.path.splitext(fn)[1] != "":
                    continue
                if not UUID_FILENAME_RE.match(fn):
                    continue
                fp = os.path.join(d, fn)
                if not os.path.isfile(fp):
                    continue
                try:
                    m = os.path.getmtime(fp)
                    if m < start_ts - 2:
                        continue
                    old = snap_before.get(fp)
                    if old is None or m > old:
                        return normalize_downloaded_file(fp)
                except OSError:
                    continue
        except OSError:
            continue
    return None


def automate_meta_export(page) -> Optional[str]:
    """
    全自動（與實際 Meta 流程一致）：
    1) 內容頁點「匯出資料」→ 開啟「匯出衡量指標資料」彈窗
    2) 填：粉絲專頁（op_shop 等）、衡量指標預設值（成效＋觀眾）、內容層級影片
    3) 按「產生」→ 回到內容頁（此時尚無檔案下載）
    4) 再按「匯出資料」→ 小視窗／下載 → expect_download
    """
    print("[自動] 全自動匯出：等待頁面載入…", flush=True)
    try:
        page.wait_for_load_state("networkidle", timeout=120000)
    except Exception:
        try:
            page.wait_for_load_state("domcontentloaded", timeout=60000)
        except Exception:
            pass
    time.sleep(2)
    _refresh_content_via_overview(page)

    # 主頁篩選：媒體「影片」（可選）
    picked_media = False
    for lbl in ("影片", "视频", "Video"):
        if picked_media:
            break
        for fr in page.frames:
            try:
                b = fr.get_by_role("button", name=re.compile(rf"^{re.escape(lbl)}$", re.I))
                if b.count() > 0:
                    b.first.click(timeout=5000)
                    print(f"[自動] 已點選主頁媒體：{lbl}", flush=True)
                    time.sleep(1)
                    picked_media = True
                    break
            except Exception:
                continue

    # --- ① 開啟「匯出衡量指標資料」彈窗 ---
    if not _click_first_export_data_button(page):
        print("[自動] 找不到「匯出資料」以開啟彈窗。", flush=True)
        return None
    time.sleep(2)

    dialog = page.get_by_role("dialog").filter(
        has_text=re.compile("匯出衡量指標|Export.*metric|衡量指標", re.I)
    )
    dlg = None
    try:
        if dialog.count() > 0:
            dialog.first.wait_for(state="visible", timeout=45000)
            dlg = dialog.first
    except Exception:
        dlg = None
    if dlg is None:
        dlg = _get_visible_dialog(page)
    if dlg is None:
        try:
            dlg = page.get_by_role("dialog").first
            dlg.wait_for(state="visible", timeout=15000)
        except Exception:
            print("[自動] 未偵測到匯出彈窗。", flush=True)
            return None
    print("[自動] 已開啟匯出彈窗，開始填寫欄位…", flush=True)

    _modal_fill_fanpage(dlg, page)
    time.sleep(0.5)
    _scroll_export_dialog(dlg)
    _modal_fill_metric_presets(dlg, page)
    time.sleep(0.5)
    _modal_ensure_video_selected(dlg)

    # 等待「產生」可點（紅框錯誤消失後）
    gen_btn = dlg.get_by_role("button", name=re.compile(r"^產生$|^Generate$", re.I))
    for _ in range(90):
        try:
            if gen_btn.count() > 0 and gen_btn.first.is_enabled():
                break
        except Exception:
            pass
        time.sleep(0.5)
    else:
        print("[自動] 「產生」按鈕仍不可用，可能欄位未填完。", flush=True)

    try:
        gen_btn.first.click(timeout=15000)
        print("[自動] 已點擊「產生」", flush=True)
    except Exception as e:
        print(f"[自動] 無法點擊「產生」：{e}", flush=True)
        try:
            dlg.locator("text=產生").first.click(timeout=10000)
        except Exception:
            return None

    # 彈窗關閉、回到內容頁
    try:
        dlg.wait_for(state="hidden", timeout=120000)
    except Exception:
        time.sleep(3)
    time.sleep(2)

    # --- ② 真正下載：勿再點「第一個」匯出資料（會又開設定彈窗）；改點第二顆並輪詢檔案 ---
    from playwright.sync_api import Download as _PWDownload

    snap_gen = _snapshot_downloads()
    ts_gen = time.time()
    pending_dl: List[_PWDownload] = []

    def _on_download(d: _PWDownload) -> None:
        pending_dl.append(d)

    page.context.on("download", _on_download)
    try:
        if not _click_export_data_for_download_after_generate(page):
            print("[自動] 無法再次點擊「匯出資料」以觸發下載。", flush=True)

        print("[自動] 第二次「匯出資料」已點，等候選單／匯出列表出現…", flush=True)
        time.sleep(2.2)
        _dismiss_export_metric_wizard_if_open(page)
        if not _wait_and_click_download(page, max_wait_sec=24.0):
            time.sleep(0.6)
            _dismiss_export_metric_wizard_if_open(page)
            _wait_and_click_download(page, max_wait_sec=18.0)
        # 點「下載」後常開 about:blank 新分頁，避免卡住前景
        print("[自動] 處理下載／空白分頁並輪詢檔案…", flush=True)
        _post_download_click_handle_blank_tabs(page, pending_dl, timeout_sec=28.0)

        dest: Optional[str] = None
        deadline = time.time() + 240
        last_poll_log = 0.0
        while time.time() < deadline:
            if pending_dl:
                download = pending_dl.pop(0)
                try:
                    fname = download.suggested_filename or "meta_insights_export.csv"
                    dest = os.path.join(META_DOWNLOADS_DIR, fname)
                    os.makedirs(META_DOWNLOADS_DIR, exist_ok=True)
                    download.save_as(dest)
                    dest = normalize_downloaded_file(dest)
                    print(f"[自動] 下載完成（瀏覽器 download 事件）：{dest}", flush=True)
                except Exception as ex:
                    print(f"[自動] 儲存 Playwright 下載失敗：{ex}", flush=True)
                if dest:
                    break

            found = _find_new_export_file_since(ts_gen, snap_gen)
            if found:
                lower = found.lower()
                if lower.endswith(".xlsx"):
                    print(
                        "[提示] 偵測到 .xlsx；自動上傳僅支援 .csv，請在 Meta 選 CSV 或另存。",
                        flush=True,
                    )
                meta_abs = os.path.abspath(META_DOWNLOADS_DIR)
                if not os.path.abspath(found).startswith(meta_abs + os.sep):
                    base = os.path.basename(found)
                    dest = os.path.join(META_DOWNLOADS_DIR, base)
                    os.makedirs(META_DOWNLOADS_DIR, exist_ok=True)
                    shutil.copy2(found, dest)
                    dest = normalize_downloaded_file(dest)
                    print(f"[自動] 已取得檔案（資料夾輪詢）：{dest} ← {found}", flush=True)
                else:
                    dest = normalize_downloaded_file(found)
                    print(f"[自動] 已取得檔案（資料夾輪詢）：{dest}", flush=True)
                break

            if time.time() - last_poll_log > 30:
                left = int(deadline - time.time())
                print(
                    f"[自動] 輪詢下載資料夾中… 剩餘約 {left} 秒（主檔目錄：{META_DOWNLOADS_DIR}）",
                    flush=True,
                )
                last_poll_log = time.time()
            time.sleep(1.2)

        if not dest:
            print(
                "[自動] 未取得下載檔：若畫面有『下載』請手動點；或改跑 "
                "python meta_insights_pipeline.py --manual-fallback",
                flush=True,
            )
            return None
        return mirror_export_to_project(dest)
    except Exception as e:
        print(f"[自動] 擷取下載失敗：{e}", flush=True)
        return None


def download_via_browser(
    wait_seconds: int = 600,
    use_chrome: bool = False,
    full_auto: bool = True,
    manual_fallback: bool = False,
) -> Optional[str]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("請先執行: pip install playwright && python -m playwright install chromium")
        return None

    os.makedirs(META_DOWNLOADS_DIR, exist_ok=True)
    user_dir = PLAYWRIGHT_USER_DIR_CHROME if use_chrome else PLAYWRIGHT_USER_DIR
    os.makedirs(user_dir, exist_ok=True)
    start_ts = time.time()
    snap = _snapshot_downloads()

    with sync_playwright() as p:
        launch_kw = dict(
            user_data_dir=user_dir,
            headless=False,
            accept_downloads=True,
            viewport={"width": 1440, "height": 900},
            locale="zh-TW",
            downloads_path=META_DOWNLOADS_DIR,
        )
        if use_chrome:
            launch_kw["channel"] = "chrome"
        try:
            context = p.chromium.launch_persistent_context(**launch_kw)
        except Exception as e:
            err = str(e)
            if "Executable doesn't exist" in err or "BrowserType.launch" in err:
                print("")
                print("Playwright 找不到瀏覽器執行檔。")
                print("請在「已啟用 venv」的終端機執行（務必用 python -m）：")
                print("")
                if use_chrome:
                    print("  python -m playwright install chrome")
                else:
                    print("  python -m playwright install chromium")
                print("")
                print("若仍失敗：  python -m playwright install")
                print("")
            else:
                print("啟動瀏覽器失敗:", err)
            return None
        page = context.pages[0] if context.pages else context.new_page()
        browser_name = "Google Chrome（本機）" if use_chrome else "Chromium（Playwright 內建）"
        _phase(
            1,
            STEP_TOTAL_DOWNLOAD,
            f"已啟動 {browser_name} — 請只使用「此視窗」登入與匯出。"
            f" 主檔目錄：{META_DOWNLOADS_DIR}；成功後會複製到專案：{PROJECT_MIRROR_DIR}",
        )
        page = ensure_insights_content_page(page, context)

        if full_auto:
            _phase(
                3,
                STEP_TOTAL_DOWNLOAD,
                "全自動：填寫匯出彈窗→「產生」→再按「匯出資料」擷取下載…",
            )
            csv_auto = automate_meta_export(page)
            if csv_auto:
                context.close()
                _phase(4, STEP_TOTAL_DOWNLOAD, f"已取得檔案：{csv_auto}")
                return csv_auto
            print("[自動] 全自動匯出未成功。", flush=True)
            if not manual_fallback:
                print(
                    "未指定 --manual-fallback，程式結束。"
                    " 建議再試：加 --use-chrome；或除錯時加 --manual-fallback。",
                    flush=True,
                )
                context.close()
                return None
            print("改為「手動匯出等待模式」（因已指定 --manual-fallback）…", flush=True)
        else:
            print("[提示] 已停用全自動（--no-auto-export），僅等待手動匯出。", flush=True)

        print("")
        _phase(3, STEP_TOTAL_DOWNLOAD, "手動匯出模式：請在瀏覽器內完成匯出：")
        print("─" * 60)
        print("  1) 確認粉專為 OP_shopTaiwan")
        print("  2) 日期區間、內容層級選「影片」")
        print("  3) 點「匯出資料」→ 彈窗內再確認 → 按「產生」")
        print("  4) 建議匯出前先 Cmd+Shift+R 強制重新整理，避免舊資料")
        print("  5) 若仍無下載：請改跑  python meta_insights_pipeline.py --use-chrome")
        print("─" * 60)
        path = wait_for_new_csv(start_ts, snap, wait_seconds, page=page)
        context.close()
        if path:
            path = mirror_export_to_project(path)
            _phase(4, STEP_TOTAL_DOWNLOAD, f"已取得 CSV：{path}")
            return path
        print("[步驟 4/5] 逾時：未取得新 CSV。", flush=True)
        return None


def find_latest_csv_for_upload() -> Optional[str]:
    """
    全自動選檔：優先專案 meta_downloads/，再主下載目錄（預設 ~/Downloads）。
    取修改時間最新的一個 .csv。
    """
    candidates: List[Tuple[float, str]] = []
    for d in (PROJECT_MIRROR_DIR, META_DOWNLOADS_DIR):
        if not os.path.isdir(d):
            continue
        for pat in ("*.csv", "*.CSV"):
            for fp in glob.glob(os.path.join(d, pat)):
                try:
                    if os.path.isfile(fp):
                        candidates.append((os.path.getmtime(fp), fp))
                except OSError:
                    continue
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


def upload_csv_to_drive_folder(csv_path: str, folder_id: str) -> bool:
    """
    以使用者 OAuth 將 CSV 上傳到指定 Drive 資料夾（供 Apps Script 讀取）。
    初次執行會跳出瀏覽器授權，之後使用 refresh token。
    """
    if not folder_id:
        print("未指定 Drive 資料夾 ID（請用 --drive-folder-id 或 META_DRIVE_FOLDER_ID）。")
        return False
    if not os.path.isfile(csv_path):
        print("找不到 CSV：", csv_path)
        return False
    if not os.path.isfile(OAUTH_CLIENT_SECRET_JSON):
        print("找不到 OAuth 用戶端憑證：", OAUTH_CLIENT_SECRET_JSON)
        print(
            "請在 Google Cloud 建立 OAuth Client ID（Desktop app），"
            "下載 JSON 後存成上述檔名；或設 GOOGLE_OAUTH_CLIENT_SECRET。"
        )
        return False

    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload
    except ImportError:
        print("請先安裝：pip install google-auth-oauthlib google-api-python-client")
        return False

    creds = None
    if os.path.isfile(DRIVE_TOKEN_JSON):
        try:
            creds = Credentials.from_authorized_user_file(DRIVE_TOKEN_JSON, DRIVE_UPLOAD_SCOPE)
        except Exception:
            creds = None

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception:
                creds = None
        if not creds or not creds.valid:
            flow = InstalledAppFlow.from_client_secrets_file(
                OAUTH_CLIENT_SECRET_JSON, DRIVE_UPLOAD_SCOPE
            )
            creds = flow.run_local_server(port=0)
        with open(DRIVE_TOKEN_JSON, "w", encoding="utf-8") as token:
            token.write(creds.to_json())
        print(f"[自動] 已更新 Drive OAuth token：{DRIVE_TOKEN_JSON}", flush=True)

    try:
        service = build("drive", "v3", credentials=creds)
        base = os.path.basename(csv_path)
        # 避免覆蓋同名檔：統一命名為 <原檔名去副檔名>_YYYYMMDD_HHMMSS.csv
        # 並移除尾端既有時間戳，避免重複疊加。
        name, _ext = os.path.splitext(base)
        name = re.sub(r"_\d{8}_\d{6}$", "", name)
        name = re.sub(r"\s+", " ", name).strip()
        upload_name = f"{name}_{time.strftime('%Y%m%d_%H%M%S')}.csv"
        meta = {"name": upload_name, "parents": [folder_id], "mimeType": "text/csv"}
        media = MediaFileUpload(csv_path, mimetype="text/csv", resumable=False)
        out = (
            service.files()
            .create(body=meta, media_body=media, fields="id,name,mimeType,webViewLink,createdTime")
            .execute()
        )
        print(
            f"[自動] 已上傳到 Drive：{out.get('name')} (id={out.get('id')}, mime={out.get('mimeType')})\n"
            f"      {out.get('webViewLink', '')}",
            flush=True,
        )
        return True
    except Exception as e:
        print(f"上傳到 Drive 失敗：{e}", flush=True)
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Meta 洞察 CSV → Google Sheet")
    parser.add_argument("--download-only", action="store_true", help="只開瀏覽器並等待下載")
    parser.add_argument("--upload-only", action="store_true", help="只上傳 CSV，不下載")
    parser.add_argument(
        "--csv",
        type=str,
        default="",
        help="與 --upload-only 併用：CSV 路徑（含空格請加引號，例如 --csv '~/Downloads/ok test.csv'）。"
        " 省略則自動選專案 meta_downloads/ 或下載資料夾內「最新」的 .csv",
    )
    parser.add_argument(
        "--manual-fallback",
        action="store_true",
        help="全自動失敗時改為等待手動匯出（預設：全自動失敗即結束）",
    )
    parser.add_argument(
        "--no-auto-export",
        action="store_true",
        help="不執行全自動點擊，改為僅等待手動匯出（除錯用）",
    )
    parser.add_argument("--wait", type=int, default=600, help="手動匯出等待秒數（預設 600）")
    parser.add_argument(
        "--use-chrome",
        action="store_true",
        help="改用本機 Google Chrome 開啟（Meta 在內建 Chromium 常無法下載時請試此選項）",
    )
    parser.add_argument(
        "--no-transform-columns",
        action="store_true",
        help="上傳時不重整為 17 欄，將 CSV 原樣寫入試算表",
    )
    parser.add_argument(
        "--upload-drive",
        action="store_true",
        help="將本次 CSV 上傳到 Google Drive 資料夾（供 Apps Script 匯入）",
    )
    parser.add_argument(
        "--drive-only",
        action="store_true",
        help="僅上傳到 Google Drive，不寫入 Google Sheet",
    )
    parser.add_argument(
        "--drive-folder-id",
        type=str,
        default=os.environ.get("META_DRIVE_FOLDER_ID", ""),
        help="Drive 目標資料夾 ID（可改用環境變數 META_DRIVE_FOLDER_ID）",
    )
    args = parser.parse_args()

    if args.upload_only and args.download_only:
        print("請勿同時使用 --upload-only 與 --download-only。")
        return 1
    if args.drive_only:
        args.upload_drive = True

    csv_path: Optional[str] = None

    if args.upload_only:
        csv_path = args.csv.strip() or None
        if not csv_path:
            csv_path = find_latest_csv_for_upload()
            if not csv_path:
                print(
                    "找不到可上傳的 .csv：請先將檔案放在 "
                    f"{PROJECT_MIRROR_DIR} 或 {META_DOWNLOADS_DIR}，"
                    "或明確指定：python meta_insights_pipeline.py --upload-only --csv \"/完整/路徑/檔名.csv\"",
                    flush=True,
                )
                return 1
            print(f"[自動] 未指定 --csv，已選最新檔案：{csv_path}", flush=True)
        elif not os.path.isfile(csv_path):
            print("找不到檔案:", csv_path)
            return 1
        _phase(1, 2, "僅上傳模式：讀取 CSV 並寫入試算表…")
    else:
        use_chrome = args.use_chrome or (
            os.environ.get("META_USE_CHROME", "").strip() in ("1", "true", "True", "yes", "YES")
        )
        csv_path = download_via_browser(
            wait_seconds=args.wait,
            use_chrome=use_chrome,
            full_auto=not args.no_auto_export,
            manual_fallback=args.manual_fallback,
        )
        if not csv_path:
            return 1

    if args.download_only:
        print("已指定 --download-only，略過上傳。")
        return 0

    if args.upload_drive:
        _phase(2 if args.upload_only else 5, 2 if args.upload_only else STEP_TOTAL_DOWNLOAD, "上傳 CSV 到 Google Drive…")
        ok_drive = upload_csv_to_drive_folder(csv_path, args.drive_folder_id.strip())
        if not ok_drive:
            return 1
        if args.drive_only:
            print("已指定 --drive-only，略過 Google Sheet 寫入。")
            return 0

    ok = upload_csv_to_sheet(
        csv_path,
        step=2 if args.upload_only else 5,
        step_total=2 if args.upload_only else STEP_TOTAL_DOWNLOAD,
        transform_columns=not args.no_transform_columns,
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
