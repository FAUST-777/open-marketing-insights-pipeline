/**
 * Meta 粉專「全部直播影片」數據 → Google 試算表
 *
 * 使用方式：
 * 1. 開 Google 試算表 → 擴充功能 → Apps Script
 * 2. 把此檔案內容全部貼上，取代預設的 Code.gs
 * 3. 把 PAGE_ACCESS_TOKEN 改成你的粉專 Token（從 Graph API Explorer 的 me/accounts 取得）
 * 4. 儲存後，在試算表選單會出現「Meta 直播數據」→ 點「抓取全部直播數據」
 *    或在 Apps Script 編輯器選 function runFetchAllLiveVideos 按執行
 */

var PAGE_ID = '105909301827714';  // 你的粉專 ID（OP_shopTaiwan）
var PAGE_ACCESS_TOKEN = '這裡貼上你的_Page_Access_Token';

var BASE = 'https://graph.facebook.com/v21.0';

/** 開啟試算表時加入自訂選單 */
function onOpen() {
  SpreadsheetApp.getUi()
    .createMenu('Meta 直播數據')
    .addItem('抓取全部直播數據', 'runFetchAllLiveVideos')
    .addToUi();
}

var TARGET_SHEET_NAME = 'TEST01';  // 只寫入此工作表，不影響其他 sheet

/**
 * 主程式：抓取全部直播/影片的各種數據，寫入 TEST01 工作表
 * 若 live_videos 因審核被拒，會自動改抓「影片貼文」（含直播儲存後的影片）
 */
function runFetchAllLiveVideos() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var sheet = ss.getSheetByName(TARGET_SHEET_NAME);
  if (!sheet) {
    sheet = ss.insertSheet(TARGET_SHEET_NAME, 0);  // 若不存在則建立
  }
  sheet.clearContents();

  var allVideos = [];
  var sourceNote = '';
  try {
    allVideos = getAllLiveVideos();
    sourceNote = '資料來源：live_videos（直播）';
  } catch (e) {
    if (e.message && e.message.indexOf('(#10)') !== -1) {
      allVideos = getVideos();
      sourceNote = '資料來源：/videos（含直播儲存後的影片）。因 Live Video API 需 Facebook 審核，目前改由此取得。';
      if (allVideos.length === 0) {
        // 再試：從 published_posts 抓有影片的貼文
        allVideos = getVideoPostsFromPublishedPosts();
        sourceNote = '資料來源：published_posts（含影片的貼文）。';
      }
    } else {
      throw e;
    }
  }

  if (allVideos.length === 0) {
    sheet.getRange(1, 1).setValue('沒有取得任何影片。請到 developers.facebook.com → 你的 App → 角色 → 新增自己為「開發者」或「測試者」，再重新產生 Page Token 後重試。');
    return;
  }

  // 篩選：只保留「一年內」的影片
  var oneYearAgo = new Date();
  oneYearAgo.setFullYear(oneYearAgo.getFullYear() - 1);
  allVideos = allVideos.filter(function(v) {
    var d = v.created_time ? new Date(v.created_time) : null;
    return d && d >= oneYearAgo;
  });

  if (allVideos.length === 0) {
    sheet.getRange(1, 1).setValue('一年內沒有影片。');
    return;
  }

  // 以下只操作 TEST01，不影響其他 sheet

  // 表頭（對應你要的欄位，API 有回傳的會填，沒有的留空）
  var headers = [
    '影片ID', '標題', '建立時間', '連結',
    '觸及人數', '影片觀看3秒以上次數', '影片觀看1分鐘以上次數', '觀看秒', '平均觀看秒',
    '觀看3秒以上觀眾人數', '觀看1分鐘以上觀眾人數',
    '心情留言分享', '心情數', '留言', '分享',
    '來自加強推廣的影片觀看1分鐘以上', '來自追蹤者的影片觀看1分鐘以上', '來自推薦的影片觀看1分鐘以上'
  ];
  var rows = [headers];

  for (var i = 0; i < allVideos.length; i++) {
    var v = allVideos[i];
    var insightsRow = getVideoInsights(v.id, v.post_id || null);
    var row = [
      v.id,
      v.title || '',
      v.created_time || '',
      v.permalink_url || ('https://www.facebook.com/' + v.id)
    ].concat(insightsRow);
    rows.push(row);
  }

  if (rows.length > 1) {
    sheet.getRange(1, 1, rows.length, headers.length).setValues(rows);
    sheet.getRange(1, 1, 1, headers.length).setFontWeight('bold');
    if (sourceNote) {
      sheet.getRange(rows.length + 2, 1).setValue(sourceNote).setFontStyle(null);
    }
  }
}

/**
 * 取得所有直播影片（自動處理分頁）- 需 App 審核或 App 角色
 */
function getAllLiveVideos() {
  var list = [];
  var url = BASE + '/' + PAGE_ID + '/live_videos?fields=id,title,description,created_time,permalink_url,length&access_token=' + PAGE_ACCESS_TOKEN;

  while (url) {
    var res = UrlFetchApp.fetch(url, { muteHttpExceptions: true });
    var code = res.getResponseCode();
    var body = res.getContentText();

    if (code !== 200) {
      throw new Error('live_videos 請求失敗: ' + code + ' ' + body);
    }

    var json = JSON.parse(body);
    if (json.data && json.data.length) {
      list = list.concat(json.data);
    }
    url = json.paging && json.paging.next ? json.paging.next : null;
  }

  return list;
}

/**
 * 從 published_posts 抓有影片的貼文（當 live_videos / videos 都無資料時）
 */
function getVideoPostsFromPublishedPosts() {
  var list = [];
  var url = BASE + '/' + PAGE_ID + '/published_posts?fields=id,message,created_time,permalink_url,attachments{media_type,media}&limit=100&access_token=' + PAGE_ACCESS_TOKEN;

  while (url) {
    var res = UrlFetchApp.fetch(url, { muteHttpExceptions: true });
    if (res.getResponseCode() !== 200) return list;
    var json = JSON.parse(res.getContentText());
    var posts = json.data || [];
    for (var i = 0; i < posts.length; i++) {
      var p = posts[i];
      var att = p.attachments && p.attachments.data && p.attachments.data[0];
      if (!att) continue;
      var media = att.media;
      var mediaType = att.media_type || (media && media.type);
      if (mediaType === 'video' && media && media.id) {
        list.push({
          id: media.id,
          post_id: p.id,
          title: p.message || '',
          created_time: p.created_time,
          permalink_url: p.permalink_url || ('https://www.facebook.com/' + p.id)
        });
      }
      if (att.subattachments && att.subattachments.data) {
        for (var j = 0; j < att.subattachments.data.length; j++) {
          var sub = att.subattachments.data[j];
          if ((sub.media_type || (sub.media && sub.media.type)) === 'video' && sub.media && sub.media.id) {
            list.push({
              id: sub.media.id,
              post_id: p.id,
              title: p.message || '',
              created_time: p.created_time,
              permalink_url: p.permalink_url || ('https://www.facebook.com/' + p.id)
            });
          }
        }
      }
    }
    url = json.paging && json.paging.next ? json.paging.next : null;
  }
  return list;
}

/**
 * 取得粉專所有影片（/videos，含直播存檔）- 通常不需審核
 */
function getVideos() {
  var list = [];
  var url = BASE + '/' + PAGE_ID + '/videos?fields=id,title,description,created_time,permalink_url,length&access_token=' + PAGE_ACCESS_TOKEN;

  while (url) {
    var res = UrlFetchApp.fetch(url, { muteHttpExceptions: true });
    var code = res.getResponseCode();
    var body = res.getContentText();

    if (code !== 200) {
      throw new Error('videos 請求失敗: ' + code + ' ' + body);
    }

    var json = JSON.parse(body);
    if (json.data && json.data.length) {
      list = list.concat(json.data);
    }
    url = json.paging && json.paging.next ? json.paging.next : null;
  }

  return list;
}

/**
 * 取得單一影片的 video_insights（period=lifetime，使用官方 metric 名稱）
 * 若 video 來自貼文且 video_insights 無資料，改試 post_insights
 */
function getVideoInsights(videoId, postId) {
  var period = '&period=lifetime';
  // 官方文件 metric：觸及、3秒/1分鐘觀看、觀看時間、觀眾人數、心情、留言分享、推廣/追蹤者
  var metrics = [
    'total_video_impressions_unique',
    'total_video_views',
    'total_video_60s_excludes_shorter_views',
    'total_video_view_total_time',
    'total_video_avg_time_watched',
    'total_video_views_unique',
    'total_video_complete_views_unique',
    'total_video_reactions_by_type_total',
    'total_video_stories_by_action_type',
    'total_video_views_paid',
    'total_video_views_organic',
    'total_video_complete_views_paid',
    'total_video_complete_views_organic'
  ].join(',');
  var url = BASE + '/' + videoId + '/video_insights?metric=' + encodeURIComponent(metrics) + period + '&access_token=' + PAGE_ACCESS_TOKEN;
  var res = UrlFetchApp.fetch(url, { muteHttpExceptions: true });
  var body = res.getContentText();
  var json = { data: [] };
  try { json = JSON.parse(body); } catch (e) { json = { data: [] }; }

  if (res.getResponseCode() !== 200 || (json.error && json.error.code === 100)) {
    var basicMetrics = 'total_video_impressions_unique,total_video_views,total_video_60s_excludes_shorter_views,total_video_view_total_time,total_video_avg_time_watched,total_video_views_unique';
    url = BASE + '/' + videoId + '/video_insights?metric=' + basicMetrics + period + '&access_token=' + PAGE_ACCESS_TOKEN;
    res = UrlFetchApp.fetch(url, { muteHttpExceptions: true });
    body = res.getContentText();
    try { json = JSON.parse(body); } catch (e2) { json = { data: [] }; }
  }

  var row = insightsToRow(json.data || []);
  var hasAny = row.some(function(x) { return x !== '' && x !== null; });

  if (!hasAny && postId) {
    row = getPostInsights(postId);
  }
  return row;
}

/**
 * 從貼文 ID 取 post_insights（當 video_insights 無資料時）
 */
function getPostInsights(postId) {
  var metrics = 'post_impressions,post_impressions_unique,post_video_views_organic,post_video_views_paid,post_engaged_users,post_reactions_like_total,post_comments,post_shares';
  var url = BASE + '/' + postId + '/insights?metric=' + encodeURIComponent(metrics) + '&period=lifetime&access_token=' + PAGE_ACCESS_TOKEN;
  var res = UrlFetchApp.fetch(url, { muteHttpExceptions: true });
  if (res.getResponseCode() !== 200) return makeEmptyInsightsRow();
  var json = JSON.parse(res.getContentText());
  return postInsightsToRow(json.data || []);
}

/**
 * 數值指標寫入儲存格：API 常回傳 0，若用 (v || '') 會把 0 變成空白。
 */
function nzMetric_(v) {
  return (v !== undefined && v !== null) ? v : '';
}

function pickReach_(map) {
  var u = map['total_video_impressions_unique'];
  if (u !== undefined && u !== null) return u;
  return map['total_video_impressions'];
}

function pickPaid1m_(map) {
  var a = map['total_video_complete_views_paid'];
  if (a !== undefined && a !== null) return a;
  return map['total_video_views_paid'];
}

function pickOrganic1m_(map) {
  var a = map['total_video_complete_views_organic'];
  if (a !== undefined && a !== null) return a;
  return map['total_video_views_organic'];
}

/**
 * 把 API 回傳的 data 陣列轉成對應表頭的一列陣列
 */
function insightsToRow(data) {
  var map = {};
  if (data && data.length) {
    for (var i = 0; i < data.length; i++) {
      var d = data[i];
      var name = d.name;
      var val = d.values && d.values.length ? d.values[0].value : (d.value !== undefined ? d.value : 0);
      map[name] = val;
    }
  }

  var viewTotalMs = map['total_video_view_total_time'];
  var avgMs = map['total_video_avg_time_watched'];
  var viewTotalSec = (viewTotalMs !== undefined && viewTotalMs !== '' && !isNaN(Number(viewTotalMs))) ? (Number(viewTotalMs) / 1000) : '';
  var avgSec = (avgMs !== undefined && avgMs !== '' && !isNaN(Number(avgMs))) ? (Number(avgMs) / 1000) : '';

  var stories = map['total_video_stories_by_action_type'];
  var comments = '', shares = '', reactionsTotal = '';
  if (typeof stories === 'object' && stories !== null) {
    if (stories.comment !== undefined) comments = stories.comment;
    if (stories.share !== undefined) shares = stories.share;
  }
  var reactions = map['total_video_reactions_by_type_total'];
  if (typeof reactions === 'object' && reactions !== null) {
    var sum = 0;
    for (var k in reactions) { if (reactions.hasOwnProperty(k)) sum += Number(reactions[k]) || 0; }
    reactionsTotal = nzMetric_(sum);
  } else if (reactions !== undefined && reactions !== '' && reactions !== null) {
    reactionsTotal = reactions;
  }

  return [
    nzMetric_(pickReach_(map)),
    nzMetric_(map['total_video_views']),
    nzMetric_(map['total_video_60s_excludes_shorter_views']),
    viewTotalSec,
    avgSec,
    nzMetric_(map['total_video_views_unique']),
    nzMetric_(map['total_video_complete_views_unique']),
    reactionsTotal,
    reactionsTotal,
    comments,
    shares,
    nzMetric_(pickPaid1m_(map)),
    nzMetric_(pickOrganic1m_(map)),
    nzMetric_(map['total_video_impressions_viral'])
  ];
}

/**
 * 把 post_insights 的 data 轉成與 insightsToRow 相同格式的陣列
 */
function postInsightsToRow(data) {
  var map = {};
  if (data && data.length) {
    for (var i = 0; i < data.length; i++) {
      var d = data[i];
      var name = d.name;
      var val = d.values && d.values.length ? d.values[0].value : (d.value !== undefined ? d.value : 0);
      if (typeof val === 'object') val = val.toString ? val.toString() : JSON.stringify(val);
      map[name] = val;
    }
  }
  var vidOrganic = parseInt(map['post_video_views_organic'] || 0, 10);
  var vidPaid = parseInt(map['post_video_views_paid'] || 0, 10);
  var imp = map['post_impressions_unique'];
  if (imp === undefined || imp === null) imp = map['post_impressions'];
  return [
    nzMetric_(imp),
    nzMetric_(vidOrganic + vidPaid),
    '',  // 1分鐘觀看（post 無直接對應）
    '',
    '',
    nzMetric_(map['post_engaged_users']),
    '',
    nzMetric_(map['post_reactions_like_total']),
    nzMetric_(map['post_reactions_like_total']),
    nzMetric_(map['post_comments']),
    nzMetric_(map['post_shares']),
    nzMetric_(map['post_video_views_paid']),
    nzMetric_(map['post_video_views_organic']),
    ''
  ];
}

function makeEmptyInsightsRow() {
  return ['', '', '', '', '', '', '', '', '', '', '', '', '', ''];
}

/**
 * 【除錯用】只跑第一支影片的 video_insights，把 API 回傳寫進日誌
 * 執行後：左側「執行紀錄」→ 點最近一次執行 → 看「日誌」，確認 API 實際回傳內容
 */
function debugFirstVideoInsights() {
  var allVideos = [];
  try {
    allVideos = getAllLiveVideos();
  } catch (e) {
    if (e.message && e.message.indexOf('(#10)') !== -1) {
      allVideos = getVideos();
      if (allVideos.length === 0) allVideos = getVideoPostsFromPublishedPosts();
    } else { throw e; }
  }
  if (allVideos.length === 0) {
    Logger.log('沒有影片可除錯');
    return;
  }
  var v = allVideos[0];
  var videoId = v.id;
  var postId = v.post_id || null;
  var url = BASE + '/' + videoId + '/video_insights?metric=total_video_views,total_video_impressions_unique&period=lifetime&access_token=' + PAGE_ACCESS_TOKEN;
  var res = UrlFetchApp.fetch(url, { muteHttpExceptions: true });
  var body = res.getContentText();
  Logger.log('影片ID: ' + videoId);
  Logger.log('post_id: ' + postId);
  Logger.log('HTTP code: ' + res.getResponseCode());
  Logger.log('video_insights 回傳: ' + body);
}
