/**
 * 正式表 — 綁定試算表版（適合公司網域禁止共用服務帳戶時使用）
 * ----------------------------------------------------------------
 * 貼上位置：開啟「正式表」試算表 → 擴充功能 → Apps Script
 *
 * 流程：從 Google Drive 指定資料夾讀「最新 .csv」→ 依第 1 列欄名對齊 →
 *       以「影片素材編號」去重 → 只附加尚未出現過的列
 *
 * 設定：只須改 CONFIG.DRIVE_FOLDER_ID（放 CSV 的資料夾）
 *
 * 排程時間依 Apps Script「專案設定」的時區（檔案 → 專案設定 → 時區）。
 */

var CONFIG = {
  /**
   * 選填：若腳本「未綁在試算表」才需要填試算表 ID。
   * 綁在正式表時請留空 ''，會自動用 getActiveSpreadsheet()
   */
  SPREADSHEET_ID: '',
  /** 分頁名稱（須與下方分頁一致） */
  SHEET_NAME: '正式表',
  /** 放 CSV 的 Drive 資料夾 ID（網址 .../folders/ 後面那串） */
  DRIVE_FOLDER_ID: '請貼上你的資料夾ID',
  /** 是否依「影片素材編號」去重（預設 true） */
  DEDUPE_BY_VIDEO_ID: true,
  /**
   * 自動觸發：每週二、三、四、五、日 各一次（不含週一、六）
   * 時刻為當日 00:00（午夜，0–1 時區間的起點）
   */
  SCHEDULE_WEEKDAYS: [
    ScriptApp.WeekDay.TUESDAY,
    ScriptApp.WeekDay.WEDNESDAY,
    ScriptApp.WeekDay.THURSDAY,
    ScriptApp.WeekDay.FRIDAY,
    ScriptApp.WeekDay.SUNDAY,
  ],
  SCHEDULE_HOUR: 0,
};

/** 手動測試一次（會跳出授權，請允許） */
function authorizeAndTest() {
  appendLatestCsvToFormalSheet();
}

/**
 * 建立／重建排程：每週二、三、四、五、日 的 00:00 各跑「appendLatestCsvToFormalSheet」一次（共 5 個時間觸發器）。
 * 執行本函式後，請到「觸發條件」確認已出現 5 筆。
 */
function createScheduledTriggers() {
  var handler = 'appendLatestCsvToFormalSheet';
  var triggers = ScriptApp.getProjectTriggers();
  for (var i = 0; i < triggers.length; i++) {
    if (triggers[i].getHandlerFunction() === handler) {
      ScriptApp.deleteTrigger(triggers[i]);
    }
  }
  var days = CONFIG.SCHEDULE_WEEKDAYS;
  for (var j = 0; j < days.length; j++) {
    ScriptApp.newTrigger(handler)
      .timeBased()
      .everyWeeks(1)
      .onWeekDay(days[j])
      .atHour(CONFIG.SCHEDULE_HOUR)
      .create();
  }
}

/** 舊名稱保留：等同 createScheduledTriggers() */
function createWeeklySundayTrigger() {
  createScheduledTriggers();
}

function getTargetSpreadsheet_() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  if (ss) return ss;
  var id = CONFIG.SPREADSHEET_ID;
  if (id && String(id).trim() !== '') {
    return SpreadsheetApp.openById(id);
  }
  throw new Error('請從「正式表」試算表開啟 Apps Script，或設定 CONFIG.SPREADSHEET_ID');
}

function appendLatestCsvToFormalSheet() {
  if (CONFIG.DRIVE_FOLDER_ID === '請貼上你的資料夾ID') {
    throw new Error('請先設定 CONFIG.DRIVE_FOLDER_ID');
  }
  var folder = DriveApp.getFolderById(CONFIG.DRIVE_FOLDER_ID);
  var files = folder.getFiles();
  var latest = null;
  var latestTime = 0;
  while (files.hasNext()) {
    var f = files.next();
    var name = f.getName();
    if (!/\.csv$/i.test(name)) continue;
    var t = f.getLastUpdated().getTime();
    if (t > latestTime) {
      latestTime = t;
      latest = f;
    }
  }
  if (!latest) {
    Logger.log('資料夾內沒有 .csv');
    return;
  }

  var csvText = latest.getBlob().getDataAsString('UTF-8');
  var table = Utilities.parseCsv(csvText);
  if (!table || table.length < 2) {
    Logger.log('CSV 沒有資料列');
    return;
  }

  var ss = getTargetSpreadsheet_();
  var sheet = ss.getSheetByName(CONFIG.SHEET_NAME);
  if (!sheet) {
    throw new Error('找不到工作表：' + CONFIG.SHEET_NAME);
  }

  var lastCol = sheet.getLastColumn();
  if (lastCol < 1) lastCol = 1;
  var targetHeaders = sheet.getRange(1, 1, 1, lastCol).getValues()[0];
  var sourceHeaders = table[0];
  var colMap = buildColumnMap_(targetHeaders, sourceHeaders);

  var rowsToAppend = [];
  for (var r = 1; r < table.length; r++) {
    var srcRow = table[r];
    var outRow = [];
    for (var tc = 0; tc < targetHeaders.length; tc++) {
      var si = colMap[tc];
      if (si === null || si === undefined) {
        outRow.push('');
      } else {
        outRow.push(si < srcRow.length ? srcRow[si] : '');
      }
    }
    rowsToAppend.push(outRow);
  }

  if (CONFIG.DEDUPE_BY_VIDEO_ID) {
    var idCol = findVideoIdColumnIndex_(targetHeaders);
    var lastRow = sheet.getLastRow();
    var existingIds = collectExistingVideoIds_(sheet, idCol, lastRow);
    var filtered = [];
    var seenBatch = {};
    var skipped = 0;
    for (var i = 0; i < rowsToAppend.length; i++) {
      var row = rowsToAppend[i];
      var vid =
        idCol < row.length && row[idCol] !== null && row[idCol] !== undefined
          ? String(row[idCol]).trim()
          : '';
      if (!vid) {
        filtered.push(row);
        continue;
      }
      if (existingIds[vid] || seenBatch[vid]) {
        skipped++;
        continue;
      }
      seenBatch[vid] = true;
      filtered.push(row);
    }
    rowsToAppend = filtered;
    Logger.log('去重：略過 ' + skipped + ' 筆（已存在或同批重複）');
  }

  if (rowsToAppend.length === 0) {
    Logger.log('沒有新列可附加');
    return;
  }

  // 依「發佈時間」升冪排序（舊 -> 新），因此新資料會在下面
  rowsToAppend = sortRowsByPublishTime_(rowsToAppend, targetHeaders);

  var startRow = sheet.getLastRow() + 1;
  sheet.getRange(startRow, 1, rowsToAppend.length, targetHeaders.length).setValues(rowsToAppend);
  Logger.log('已附加 ' + rowsToAppend.length + ' 列，來源：' + latest.getName());
}

function findVideoIdColumnIndex_(headers) {
  for (var i = 0; i < headers.length; i++) {
    var h = String(headers[i] || '').trim();
    if (/影片素材|Video\s*asset|Content\s*ID|Post\s*ID|媒體編號/i.test(h)) {
      return i;
    }
  }
  return 0;
}

function collectExistingVideoIds_(sheet, idCol, lastRow) {
  var set = {};
  if (lastRow < 2) return set;
  var col = idCol + 1;
  var vals = sheet.getRange(2, col, lastRow, col).getValues();
  for (var i = 0; i < vals.length; i++) {
    var v = String(vals[i][0] || '').trim();
    if (v) set[v] = true;
  }
  return set;
}

function buildColumnMap_(targetHeaders, sourceHeaders) {
  var map = [];
  var usedSource = {};
  for (var t = 0; t < targetHeaders.length; t++) {
    map[t] = null;
    var th = normHeader_(targetHeaders[t]);
    if (!th) continue;
    for (var s = 0; s < sourceHeaders.length; s++) {
      if (usedSource[s]) continue;
      var sh = normHeader_(sourceHeaders[s]);
      if (!sh) continue;
      if (th === sh || sh.indexOf(th) !== -1 || th.indexOf(sh) !== -1) {
        map[t] = s;
        usedSource[s] = true;
        break;
      }
    }
  }
  return map;
}

function normHeader_(s) {
  if (s === null || s === undefined) return '';
  return String(s)
    .replace(/\s/g, '')
    .replace(/　/g, '')
    .toLowerCase();
}

function findPublishTimeColumnIndex_(headers) {
  for (var i = 0; i < headers.length; i++) {
    var h = String(headers[i] || '').trim();
    if (/發佈時間|發布時間|發佈日期|發布日期|published|posted/i.test(h)) {
      return i;
    }
  }
  return -1;
}

function parseDateValue_(v) {
  if (v === null || v === undefined) return null;
  if (Object.prototype.toString.call(v) === '[object Date]') {
    var d0 = v;
    return isNaN(d0.getTime()) ? null : d0;
  }
  var s = String(v).trim();
  if (!s) return null;
  // yyyy/mm/dd hh:mm[:ss] or yyyy-mm-dd ...
  var m = s.match(/^(\d{4})[\/\-](\d{1,2})[\/\-](\d{1,2})[ T_](\d{1,2}):(\d{2})(?::(\d{2}))?$/);
  if (m) return new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0));
  // mm/dd/yyyy hh:mm[:ss]
  m = s.match(/^(\d{1,2})[\/\-](\d{1,2})[\/\-](\d{4})[ T_](\d{1,2}):(\d{2})(?::(\d{2}))?$/);
  if (m) return new Date(+m[3], +m[1] - 1, +m[2], +m[4], +m[5], +(m[6] || 0));
  var d = new Date(s);
  return isNaN(d.getTime()) ? null : d;
}

function sortRowsByPublishTime_(rows, headers) {
  var col = findPublishTimeColumnIndex_(headers);
  if (col < 0) return rows;
  var arr = rows.slice();
  arr.sort(function (a, b) {
    var da = col < a.length ? parseDateValue_(a[col]) : null;
    var db = col < b.length ? parseDateValue_(b[col]) : null;
    if (!da && !db) return 0;
    if (!da) return 1; // 無日期放後面
    if (!db) return -1;
    return da.getTime() - db.getTime(); // 舊到新
  });
  return arr;
}
