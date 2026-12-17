/**
 * ดึง Kc (Average) จาก IrriSAT v2 ลงชีตนี้ ใช้จากเมนู IrriSAT
 * รหัสผู้ใช้และวันที่เดิมที่รอคืนค่าเก็บใน Script Properties ไม่ได้อยู่ในโค้ด
 * @OnlyCurrentDoc
 */
const BASE = 'https://www.irrisat.app';
const TAB = 'IrriSAT Kc';
const NO_DATA = -999;
const DAY = 86400000;
const EXCLUDE = ['Subbasin_Krasiao', 'ห้วยกระเสียว'];
const props = () => PropertiesService.getScriptProperties();
const iso = ts => new Date(ts * 1000).toISOString().slice(0, 10);
const toTs = day => Date.parse(day) / 1000;

function onOpen() {
  SpreadsheetApp.getUi().createMenu('IrriSAT')
    .addItem('ดึง Kc', 'showDialog')
    .addSeparator()
    .addItem('ตั้งรหัสผู้ใช้ IrriSAT', 'askUserId')
    .addItem('ดึงอัตโนมัติทุกสัปดาห์', 'startWeekly')
    .addItem('หยุดดึงอัตโนมัติ', 'stopWeekly')
    .addToUi();
}

function askUserId() {
  const ui = SpreadsheetApp.getUi();
  const answer = ui.prompt('รหัสผู้ใช้ IrriSAT', 'ตัวเลขจาก user_id ใน irrisat_config.json', ui.ButtonSet.OK_CANCEL);
  if (answer.getSelectedButton() !== ui.Button.OK) return;
  const id = answer.getResponseText().trim();
  if (!/^\d+$/.test(id)) return ui.alert('รหัสต้องเป็นตัวเลขเท่านั้น');
  props().setProperty('USER_ID', id);
  ui.alert('บันทึกแล้ว');
}

function showDialog() {
  SpreadsheetApp.getUi().showModalDialog(
    HtmlService.createHtmlOutputFromFile('Dialog').setWidth(440).setHeight(600), 'ดึง Kc จาก IrriSAT');
}

/** เรียกหลายคำขอพร้อมกัน คืน [{data} หรือ {error}] ตามลำดับเดิม */
function callAll(calls, tries = 3) {
  const id = props().getProperty('USER_ID');
  if (!id) throw new Error('ยังไม่ได้ตั้งรหัสผู้ใช้ ไปที่เมนู IrriSAT > ตั้งรหัสผู้ใช้ IrriSAT');
  if (!calls.length) return [];
  const requests = calls.map(c => ({
    url: `${BASE}${c.path}?id=${id}`, method: c.body ? 'put' : 'get', muteHttpExceptions: true,
    ...(c.body && { contentType: 'application/json', payload: JSON.stringify(c.body) }),
  }));
  let out;
  try {
    out = UrlFetchApp.fetchAll(requests).map(r => {
      try {
        const data = JSON.parse(r.getContentText());
        return r.getResponseCode() === 200 && !('error' in data) ? { data } : { error: data.message || `HTTP ${r.getResponseCode()}` };
      } catch (e) { return { error: `HTTP ${r.getResponseCode()}` }; }
    });
  } catch (e) {
    out = calls.map(() => ({ error: String(e.message).split(id).join('***') }));
  }
  const bad = out.flatMap((r, i) => r.error ? [i] : []);
  if (bad.length && tries > 1) {
    Utilities.sleep(3000);
    callAll(bad.map(i => calls[i]), tries - 1).forEach((r, k) => { out[bad[k]] = r; });
  }
  return out;
}

function catalog() {
  const [units, images] = callAll([{ path: '/user/managementunits/get/' }, { path: '/api/v2/server/services/maps/dates' }]);
  if (units.error || images.error) throw new Error(`ติดต่อ IrriSAT ไม่ได้: ${units.error || images.error}`);
  return { fields: units.data.ManagementUnits, images: images.data.items.map(i => i.date).sort() };
}

/** ข้อมูลสำหรับหน้าต่างเลือก */
function getOptions() {
  const { fields, images } = catalog();
  return {
    latest: images[images.length - 1],
    fields: fields.map(f => ({ name: f.Name, selected: !EXCLUDE.includes(f.Name),
      plant: f.PlantingDate ? iso(f.PlantingDate) : '', harvest: f.HarvestDate ? iso(f.HarvestDate) : '' })),
  };
}

/** วันที่ที่ต้องแก้ชั่วคราวเพื่อให้ได้ครบทุกภาพใน wanted */
function neededChanges(field, wanted) {
  const changes = {}, last = wanted[wanted.length - 1];
  if (field.PlantingDate && iso(field.PlantingDate) > wanted[0]) changes.PlantingDate = toTs(wanted[0]);
  if (field.HarvestDate && iso(field.HarvestDate) <= last) changes.HarvestDate = toTs(last) + DAY / 1000;
  return changes;
}

/** entries: [{id, name, dates}] คืนรายการที่ตั้งไม่สำเร็จ */
function setDates(entries) {
  const calls = entries.flatMap(e => Object.entries(e.dates).map(([key, ts]) => ({
    entry: e, key, ts, path: `/user/managementunits/settings/set${key.toLowerCase()}`,
    body: { Id: e.id, Name: e.name, [key]: `${iso(ts)}T00:00:00` },
  })));
  const results = callAll(calls);
  return [...new Set(calls.filter((c, i) => results[i].error || results[i].data[c.key] !== c.ts).map(c => c.entry))];
}

/** คืนวันที่เดิมที่ค้างอยู่ทั้งหมด เก็บเฉพาะรายการที่ยังคืนไม่สำเร็จ */
function restoreDates() {
  const pending = JSON.parse(props().getProperty('RESTORE') || '[]');
  if (!pending.length) return;
  const failed = setDates(pending);
  if (!failed.length) return props().deleteProperty('RESTORE');
  props().setProperty('RESTORE', JSON.stringify(failed));
  throw new Error('คืนวันที่เดิมไม่สำเร็จ ให้ดึงซ้ำเพื่อคืนค่า หรือแก้ใน IrriSAT: ' + failed.map(e =>
    `${e.name} (${Object.entries(e.dates).map(([k, ts]) => `${k} ${iso(ts)}`).join(', ')})`).join('; '));
}

function readKc(fields, wanted) {
  const results = callAll(fields.map(f => ({ path: `/user/managementunits/data/cropgrowth/${f.Id}` })));
  return results.map((r, i) => {
    const s = r.data && r.data.Series, values = {};
    if (!s) return { name: fields[i].Name, error: r.error || 'IrriSAT ไม่ส่งข้อมูล Kc' };
    s.Timestamp.forEach((ts, k) => {
      const v = s.Kc[k];
      if (wanted.includes(iso(ts))) values[iso(ts)] = v == null || v < 0 ? NO_DATA : Math.round(v * 1e4) / 1e4;
    });
    return { name: fields[i].Name, values };
  });
}

/** คืน {วันที่: [ค่า, เป็นค่าประมาณหรือไม่]}; mode: '' | 'gaps' | 'daily' */
function series(values, days, mode) {
  const out = {}, real = days.filter(d => values[d] >= 0);
  days.forEach(d => { out[d] = [d in values ? values[d] : '', false]; });
  if (mode) real.slice(1).forEach((b, i) => {
    const a = real[i], from = Date.parse(a), span = Date.parse(b) - from;
    for (let t = from + DAY; t < from + span; t += DAY) {
      const d = new Date(t).toISOString().slice(0, 10);
      if (mode === 'daily' || d in out) out[d] = [Math.round((values[a] + (values[b] - values[a]) * (t - from) / span) * 1e4) / 1e4, true];
    }
  });
  return out;
}

function writeSheet(results, wanted, mode) {
  const columns = results.map(r => series(r.values, wanted, mode));
  const days = [...new Set([...wanted, ...columns.flatMap(c => Object.keys(c))])].sort();
  const cells = days.map(d => columns.map(c => c[d] || ['', false]));
  const book = SpreadsheetApp.getActive(), sheet = book.getSheetByName(TAB) || book.insertSheet(TAB);
  sheet.clear();
  sheet.getRange(1, 1, 1, results.length + 1).setValues([['วันที่', ...results.map(r => r.name)]])
    .setFontWeight('bold').setBackground('#d9ead3').setHorizontalAlignment('center').setWrap(true);
  sheet.getRange(2, 1, days.length, 1).setNumberFormat('yyyy-mm-dd').setValues(days.map(d => [d]));
  sheet.getRange(2, 2, days.length, results.length).setNumberFormat('[=-999]0;0.0000')
    .setValues(cells.map(r => r.map(c => c[0])))
    .setFontColors(cells.map(r => r.map(c => c[1] ? '#1f6b45' : '#000000')))
    .setFontStyles(cells.map(r => r.map(c => c[1] ? 'italic' : 'normal')));
  sheet.getRange(1, 1).setNote(`IrriSAT Kc (Average) ดึงเมื่อ ${Utilities.formatDate(new Date(), 'Asia/Bangkok', 'yyyy-MM-dd HH:mm')}\n`
    + '-999 = ไม่มีข้อมูลหรือค่าติดลบ\nตัวเอียงสีเขียว = ค่าประมาณจากการเติมค่า');
  sheet.setFrozenRows(1);
  sheet.setFrozenColumns(1);
  return days.length;
}

/** o: {start, end, names, expand, fill}; end ว่าง = ถึงวันนี้ */
function pullKc(o) {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(1000)) throw new Error('กำลังดึงข้อมูลอยู่ รอให้เสร็จก่อน');
  try {
    if (o.expand) restoreDates(); // ต้องใช้วันที่จริงเป็นค่าที่จะคืน
    const end = o.end || Utilities.formatDate(new Date(), 'Asia/Bangkok', 'yyyy-MM-dd');
    const { fields: all, images } = catalog();
    const fields = all.filter(f => o.names.includes(f.Name)), wanted = images.filter(d => o.start <= d && d <= end);
    if (!fields.length) throw new Error('ยังไม่ได้เลือกแปลง');
    if (!wanted.length) throw new Error(`ไม่มีภาพในช่วงนี้ (ภาพล่าสุด ${images[images.length - 1]})`);

    const plans = fields.map(f => ({ field: f, dates: neededChanges(f, wanted) })).filter(p => Object.keys(p.dates).length);
    let results, skipped = [];
    if (o.expand && plans.length) {
      props().setProperty('RESTORE', JSON.stringify(plans.map(p => ({ id: p.field.Id, name: p.field.Name,
        dates: Object.fromEntries(Object.keys(p.dates).map(k => [k, p.field[k]])) }))));
      try {
        skipped = setDates(plans.map(p => ({ id: p.field.Id, name: p.field.Name, dates: p.dates }))).map(e => e.name);
        results = readKc(fields, wanted);
      } finally {
        restoreDates();
      }
    } else {
      results = readKc(fields, wanted);
      skipped = plans.map(p => p.field.Name);
    }
    const good = results.filter(r => r.values), bad = results.filter(r => r.error);
    if (!good.length) throw new Error(`ดึงไม่สำเร็จ: ${bad[0].error}`);
    const rows = writeSheet(good, wanted, o.fill);
    props().setProperty('LAST', JSON.stringify(o));
    return `ได้ ${good.length} จาก ${fields.length} แปลง, ${rows} วันที่ ลงแท็บ "${TAB}"`
      + (skipped.length ? `\nข้อมูลไม่ครบช่วง (ติดวันปลูก/วันเก็บเกี่ยว): ${skipped.join(', ')}` : '')
      + (bad.length ? `\nดึงไม่สำเร็จ: ${bad.map(r => `${r.name} (${r.error})`).join(', ')}` : '');
  } finally {
    lock.releaseLock();
  }
}

/** ตัวตั้งเวลาเรียก: ใช้ตัวเลือกของการดึงครั้งล่าสุด แต่ถึงวันปัจจุบัน */
function weeklyPull() {
  pullKc({ ...JSON.parse(props().getProperty('LAST')), end: '' });
}

function removeTriggers() {
  ScriptApp.getProjectTriggers().filter(t => t.getHandlerFunction() === 'weeklyPull').forEach(t => ScriptApp.deleteTrigger(t));
}

function startWeekly() {
  const ui = SpreadsheetApp.getUi(), last = JSON.parse(props().getProperty('LAST') || 'null');
  if (!last) return ui.alert('ดึงด้วยตัวเองให้สำเร็จหนึ่งครั้งก่อน แล้วระบบจะใช้ตัวเลือกเดียวกัน');
  const ok = ui.alert('ดึงอัตโนมัติทุกวันจันทร์ช่วงเช้า', `ตั้งแต่ ${last.start} ถึงวันที่ดึง, ${last.names.length} แปลง\n`
    + `แก้วันปลูก/วันเก็บเกี่ยวชั่วคราว: ${last.expand ? 'ใช่' : 'ไม่'}\nแท็บ "${TAB}" จะถูกเขียนทับทุกครั้ง`, ui.ButtonSet.OK_CANCEL);
  if (ok !== ui.Button.OK) return;
  removeTriggers();
  ScriptApp.newTrigger('weeklyPull').timeBased().onWeekDay(ScriptApp.WeekDay.MONDAY).atHour(7).create();
  ui.alert('ตั้งเวลาแล้ว');
}

function stopWeekly() {
  removeTriggers();
  SpreadsheetApp.getUi().alert('หยุดดึงอัตโนมัติแล้ว');
}
