"""
從本機「下載」資料夾的 CSV 覆蓋到指定 Google Sheet。
需先設定：Google 服務帳戶金鑰、把試算表共用給服務帳戶 email。

使用方式：
  pip install google-auth google-api-python-client
  設定 SPREADSHEET_ID、SHEET_GID、CSV 路徑與金鑰路徑後執行：
  python csv_to_sheet_overwrite.py
"""

import csv
import os
import glob
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build

SPREADSHEET_ID = 'YOUR_GOOGLE_ID'
SHEET_GID = 60491284   # 要覆蓋的工作表 gid
# CSV：可改為固定檔名或用下面 pattern 取最新一筆
DOWNLOADS_CSV_PATTERN = os.path.expanduser('~/Downloads/MS總金額排行_*.csv')
SERVICE_ACCOUNT_JSON = 'service_account_key.json'  # 金鑰檔路徑（與此腳本同目錄或填絕對路徑）

SCOPES = ['https://www.googleapis.com/auth/spreadsheets']


def get_latest_csv():
    """下載資料夾中檔名符合 MS總金額排行_*.csv 的最新檔案"""
    files = glob.glob(DOWNLOADS_CSV_PATTERN)
    if not files:
        return None
    return max(files, key=os.path.getmtime)


def read_csv_rows(path):
    """讀取 CSV 為 list of list（UTF-8）"""
    rows = []
    with open(path, 'r', encoding='utf-8-sig', newline='') as f:
        reader = csv.reader(f)
        for row in reader:
            rows.append(row)
    return rows


def get_sheet_title_by_gid(service, spreadsheet_id, gid):
    """依 gid 取得工作表標題"""
    res = service.spreadsheets().get(
        spreadsheetId=spreadsheet_id,
        fields='sheets(properties(sheetId,title))'
    ).execute()
    for s in res.get('sheets', []):
        if s['properties'].get('sheetId') == gid:
            return s['properties'].get('title', '')
    return None


def main():
    csv_path = get_latest_csv()
    if not csv_path:
        print('找不到 CSV，請確認路徑：', DOWNLOADS_CSV_PATTERN)
        return

    key_path = SERVICE_ACCOUNT_JSON
    if not os.path.isabs(key_path):
        key_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), key_path)
    if not os.path.isfile(key_path):
        print('找不到服務帳戶金鑰：', key_path)
        return

    creds = Credentials.from_service_account_file(key_path, scopes=SCOPES)
    service = build('sheets', 'v4', credentials=creds)

    sheet_title = get_sheet_title_by_gid(service, SPREADSHEET_ID, SHEET_GID)
    if not sheet_title:
        print('找不到 gid=', SHEET_GID, ' 的工作表')
        return

    data = read_csv_rows(csv_path)
    if not data:
        print('CSV 為空')
        return

    range_name = "'{0}'!A1:Z{1}".format(sheet_title.replace("'", "''"), len(data))
    body = {'values': data}

    service.spreadsheets().values().clear(
        spreadsheetId=SPREADSHEET_ID,
        range="'{0}'!A:Z".format(sheet_title.replace("'", "''")),
        body={}
    ).execute()

    service.spreadsheets().values().update(
        spreadsheetId=SPREADSHEET_ID,
        range=range_name,
        valueInputOption='USER_ENTERED',
        body=body
    ).execute()

    print('已從', csv_path, '覆蓋', len(data), '列到試算表工作表', sheet_title)


if __name__ == '__main__':
    main()
