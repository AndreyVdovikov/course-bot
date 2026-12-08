/**
 * Скрипт для Google Таблицы бота.
 * Вставить: Таблица → Расширения → Apps Script → заменить всё этим кодом.
 *
 * Делает две вещи:
 *  1) хранит учеников бота на листе "users" (бот читает и пишет сюда);
 *  2) раз в час будит бота на Render, чтобы он разослал уроки, кому пора.
 */

// ↓↓↓ ЗАПОЛНИ ↓↓↓
const SECRET  = 'ПРИДУМАЙ_ПАРОЛЬ';                  // тот же, что SECRET на Render (латиница, цифры, _ и -)
const BOT_URL = 'https://course-bot-gyja.onrender.com';  // адрес сервиса на Render
// ↑↑↑ ЗАПОЛНИ ↑↑↑

const SHEET = 'users';
const FIELDS = ['user_id', 'username', 'first_name', 'joined_at', 'started_at',
                'next_lesson', 'paused', 'offer_sent', 'blocked', 'reminded', 'source'];
const EXTRA = ['Пришёл', 'Начал курс', 'Уроков получено', 'Статус']; // для тебя, бот их не читает
// Поля оплаты (Stripe) — в конце строки, после колонок EXTRA, чтобы старые строки не съехали
const PAY_FIELDS = ['stripe_customer', 'stripe_sub', 'sub_status'];
const PAY_COL = FIELDS.length + EXTRA.length; // с какой колонки (0 = A) начинаются поля оплаты

function sheet_() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  let sh = ss.getSheetByName(SHEET);
  if (!sh) sh = ss.insertSheet(SHEET);
  if (sh.getLastRow() === 0) {
    sh.appendRow(FIELDS.concat(EXTRA));
    sh.setFrozenRows(1);
    sh.getRange(1, 1, 1, FIELDS.length + EXTRA.length).setFontWeight('bold');
  }
  // старая таблица без колонок оплаты — дописываем заголовки
  const head = sh.getRange(1, PAY_COL + 1, 1, PAY_FIELDS.length);
  if (String(head.getValues()[0][0]) !== PAY_FIELDS[0]) {
    head.setValues([PAY_FIELDS]).setFontWeight('bold');
  }
  return sh;
}

function json_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

function doPost(e) {
  let req;
  try { req = JSON.parse(e.postData.contents); } catch (err) { return json_({ok: false, error: 'bad json'}); }
  if (req.key !== SECRET) return json_({ok: false, error: 'wrong key'});

  const lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    const sh = sheet_();
    if (req.action === 'list') {
      const values = sh.getDataRange().getValues();
      const users = values.slice(1).map(r => {
        const o = {};
        FIELDS.forEach((f, i) => o[f] = r[i]);
        PAY_FIELDS.forEach((f, i) => o[f] = r[PAY_COL + i]);
        return o;
      });
      return json_({ok: true, users: users});
    }
    if (req.action === 'upsert') {
      const u = req.user;
      const row = FIELDS.map(f => (u[f] === null || u[f] === undefined) ? '' : u[f]);
      const toDate = t => t ? new Date(Number(t) * 1000) : '';
      const paid = (u.sub_status === 'active' || u.sub_status === 'trialing') ? 'в сообществе (платит)' : '';
      const status = paid ? paid : u.blocked ? 'заблокировал бота' : u.offer_sent ? 'получил оффер'
                   : u.paused ? 'отписался, пауза' : u.started_at ? 'проходит курс' : 'не подписался';
      const pay = PAY_FIELDS.map(f => (u[f] === null || u[f] === undefined) ? '' : u[f]);
      const full = row.concat([toDate(u.joined_at), toDate(u.started_at), u.next_lesson || 0, status], pay);

      const ids = sh.getRange(1, 1, Math.max(sh.getLastRow(), 1), 1).getValues().map(r => String(r[0]));
      const idx = ids.indexOf(String(u.user_id));
      if (idx > 0) {
        sh.getRange(idx + 1, 1, 1, full.length).setValues([full]);
      } else {
        sh.appendRow(full);
      }
      return json_({ok: true});
    }
    if (req.action === 'prices') {
      return json_({ok: true, works: table_('Работы'), rules: rows_('Правила')});
    }
    if (req.action === 'members') {
      const sh = memberSheet_();
      const ids = sh.getLastRow() > 1
        ? sh.getRange(2, 1, sh.getLastRow() - 1, 1).getValues().map(r => String(r[0]).trim()).filter(Boolean)
        : [];
      return json_({ok: true, members: ids});
    }
    if (req.action === 'member_add') {
      const sh = memberSheet_();
      const id = String(req.id).trim();
      const ids = sh.getRange(1, 1, Math.max(sh.getLastRow(), 1), 1).getValues().map(r => String(r[0]).trim());
      if (ids.indexOf(id) < 0) sh.appendRow([id, req.name || '', new Date(), req.comment || '']);
      return json_({ok: true});
    }
    if (req.action === 'member_del') {
      const sh = memberSheet_();
      const id = String(req.id).trim();
      const ids = sh.getRange(1, 1, Math.max(sh.getLastRow(), 1), 1).getValues().map(r => String(r[0]).trim());
      const idx = ids.indexOf(id);
      if (idx > 0) sh.deleteRow(idx + 1);
      return json_({ok: true, removed: idx > 0});
    }
    if (req.action === 'report_snapshot') {
      const ss = SpreadsheetApp.getActiveSpreadsheet();
      let sh = ss.getSheetByName('Отчёты');
      if (!sh) { sh = ss.insertSheet('Отчёты'); sh.appendRow(['Дата', 'Снимок (JSON)', 'Записан']); sh.setFrozenRows(1); }
      const n = sh.getLastRow() - 1;
      const rows = n > 0 ? sh.getRange(2, 1, n, 2).getValues() : [];
      const last = rows.length ? rows[rows.length - 1] : null;
      const lastSnap = last ? String(last[1]) : '';
      if (req.save) {
        if (last && String(last[0]) === String(req.date)) {
          return json_({ok: true, already: true, last: lastSnap});
        }
        sh.appendRow(["'" + req.date, JSON.stringify(req.snap), new Date()]);
      }
      return json_({ok: true, already: false, prev: lastSnap, last: lastSnap});
    }
    if (req.action === 'groups' || req.action === 'group_add' || req.action === 'group_del') {
      const ss = SpreadsheetApp.getActiveSpreadsheet();
      let sh = ss.getSheetByName('Группы');
      if (!sh) { sh = ss.insertSheet('Группы'); sh.appendRow(['ID чата', 'Название', 'Добавлена']); sh.setFrozenRows(1); }
      const n = sh.getLastRow() - 1;
      const rows = n > 0 ? sh.getRange(2, 1, n, 2).getValues() : [];
      const idx = rows.findIndex(r => String(r[0]) === String(req.id));
      if (req.action === 'group_add') {
        if (idx >= 0) sh.getRange(idx + 2, 2).setValue(req.title || '');
        else sh.appendRow(["'" + req.id, req.title || '', new Date()]);
      } else if (req.action === 'group_del') {
        if (idx >= 0) sh.deleteRow(idx + 2);
      }
      const now = sh.getLastRow() - 1;
      const all = now > 0 ? sh.getRange(2, 1, now, 2).getValues() : [];
      return json_({ok: true, groups: all.filter(r => r[0] !== '').map(r => ({id: String(r[0]), title: String(r[1])}))});
    }
    return json_({ok: false, error: 'unknown action'});
  } finally {
    lock.releaseLock();
  }
}

/** Лист как массив объектов по заголовкам первой строки (для базы работ). */
function table_(name) {
  const sh = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(name);
  if (!sh) return [];
  const v = sh.getDataRange().getValues();
  if (v.length < 2) return [];
  const head = v[0].map(String);
  return v.slice(1).filter(r => String(r[0]).trim()).map(r => {
    const o = {}; head.forEach((h, i) => o[h] = r[i]); return o;
  });
}

/** Лист как строки (для правил). */
function rows_(name) {
  const sh = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(name);
  return sh ? sh.getDataRange().getValues() : [];
}

function memberSheet_() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  let sh = ss.getSheetByName('Участники');
  if (!sh) { sh = ss.insertSheet('Участники'); sh.appendRow(['telegram_id', 'Имя', 'Добавлен', 'Комментарий']); }
  return sh;
}

/** Будит бота. Вызывается триггером раз в час. */
function tick() {
  UrlFetchApp.fetch(BOT_URL + '/tick?key=' + encodeURIComponent(SECRET), {muteHttpExceptions: true});
}

/** Запусти ОДИН раз вручную (кнопка ▶ Run): создаёт лист и ежечасный будильник. */
function setup() {
  sheet_();
  ScriptApp.getProjectTriggers().forEach(t => ScriptApp.deleteTrigger(t));
  ScriptApp.newTrigger('tick').timeBased().everyHours(1).create();
}
