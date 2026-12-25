/**
 * 從 Google Drive 的 CSV 覆蓋到指定試算表
 * 使用方式：
 * 1. 開啟試算表 https://docs.google.com/spreadsheets/d/YOUR_GOOGLE_ID/
 * 2. 擴充功能 → Apps Script，貼上此程式碼
 * 3. 把 CSV 上傳到「你的 Google Drive」任一處（檔名需包含「MS總金額排行」且為 .csv）
 * 4. 執行 runOverwriteFromCSV，或從試算表選單「從 CSV 覆蓋」執行
 */

var SPREADSHEET_ID = 'YOUR_GOOGLE_ID';
var SHEET_GID = 60491284;  // 要覆蓋的那張工作表

function onOpen() {
  SpreadsheetApp.getUi()
    .createMenu('從 CSV 覆蓋')
    .addItem('從 Drive CSV 覆蓋此表', 'runOverwriteFromCSV')
    .addToUi();
}

/**
 * 在 Drive 找檔名包含「MS總金額排行」的 CSV，取最新一筆，覆蓋到指定工作表
 */
function runOverwriteFromCSV() {
  var file = findLatestCSVInDrive();
  if (!file) {
    SpreadsheetApp.getUi().alert('找不到 CSV：請在 Drive 上傳檔名包含「MS總金額排行」的 .csv 檔案。');
    return;
  }

  var blob = file.getBlob();
  var csvText = blob.getDataAsString();
  var data = parseCSV(csvText);

  if (!data || data.length === 0) {
    SpreadsheetApp.getUi().alert('CSV 為空或解析失敗。');
    return;
  }

  var ss = SpreadsheetApp.openById(SPREADSHEET_ID);
  var sheet = getSheetByGid(ss, SHEET_GID);
  if (!sheet) {
    SpreadsheetApp.getUi().alert('找不到工作表 gid=' + SHEET_GID);
    return;
  }

  sheet.clearContent();
  var rows = data.length;
  var cols = data[0].length;
  sheet.getRange(1, 1, rows, cols).setValues(data);
  SpreadsheetApp.getUi().alert('已從「' + file.getName() + '」覆蓋 ' + rows + ' 列資料。');
}

/** 找 Drive 中檔名包含「MS總金額排行」的 CSV，回傳最新修改的那個 */
function findLatestCSVInDrive() {
  var keyword = 'MS總金額排行';
  var iter = DriveApp.searchFiles('title contains "' + keyword + '" and trashed = false');
  var latest = null;
  var latestTime = 0;
  while (iter.hasNext()) {
    var f = iter.next();
    var name = f.getName();
    if (name.indexOf('.csv') === -1 && f.getMimeType() !== 'text/csv') continue;
    var updated = f.getLastUpdated().getTime();
    if (updated > latestTime) {
      latestTime = updated;
      latest = f;
    }
  }
  return latest;
}

/** 依 gid 取得工作表 */
function getSheetByGid(ss, gid) {
  var sheets = ss.getSheets();
  for (var i = 0; i < sheets.length; i++) {
    if (sheets[i].getSheetId() === gid) return sheets[i];
  }
  return null;
}

/** 簡易 CSV 解析（支援欄位內含逗號、換行用雙引號包住） */
function parseCSV(str) {
  if (!str || str.trim() === '') return [];
  return Utilities.parseCsv(str);
}
