# /// script
# requires-python = ">=3.10"
# dependencies = ["requests>=2.31"]
# ///
"""ดึง Kc (Average) จาก IrriSAT v2 ตามช่วงวันที่ที่เลือก

    uv run irrisat_kc.py                                        # 1 ม.ค. ปีนี้ ถึงวันนี้
    uv run irrisat_kc.py --start 2026-05-01 --end 2026-10-31
    uv run irrisat_kc.py --read-only                            # ไม่แก้วันปลูก/วันเก็บเกี่ยว
    uv run irrisat_kc.py --list                                 # ดูรายชื่อแปลง
    uv run irrisat_kc.py --read-only --json docs/data.json      # อัปเดตข้อมูลของ GitHub Pages

IrriSAT ให้ข้อมูลเฉพาะช่วงวันปลูกถึงวันเก็บเกี่ยว ถ้าขอช่วงกว้างกว่านั้นจะแก้วันที่ในบัญชี
ชั่วคราวแล้วคืนค่าเดิม ค่าเดิมถูกเก็บใน irrisat_restore.json ก่อนแก้เสมอ ถ้าโปรแกรมหยุด
กลางคัน การรันครั้งถัดไปจะคืนค่าให้ก่อน
"""
import argparse
import csv
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

BASE = "https://www.irrisat.app"
HERE = Path(__file__).resolve().parent
CONFIG = HERE / "irrisat_config.json"
RESTORE = HERE / "irrisat_restore.json"
RESTORE_LOCK = threading.Lock()
NO_DATA = -999
WORKERS = 8  # จำนวนแปลงที่ดึงพร้อมกัน
EXCLUDE = ["Subbasin_Krasiao", "ห้วยกระเสียว"]  # ต้องตรงชื่อทั้งหมด


def to_date(ts):
    return datetime.fromtimestamp(ts, timezone.utc).date()


def to_ts(d):
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())


def clean(value):
    """ค่าติดลบ (รวม -999 ที่ IrriSAT ส่งมาเอง) และค่าว่าง บันทึกเป็น -999"""
    return NO_DATA if value is None or value < 0 else round(value, 4)


class IrriSAT:
    def __init__(self):
        self.user_id = os.environ.get("IRRISAT_USER_ID")
        if not self.user_id and CONFIG.exists():
            self.user_id = json.loads(CONFIG.read_text(encoding="utf-8")).get("user_id")
        if not self.user_id:
            raise RuntimeError(f'ไม่พบรหัสผู้ใช้ ใส่ใน {CONFIG} เป็น {{"user_id": "..."}}')
        self.http = requests.Session()

    def call(self, method, path, body=None, tries=3):
        for attempt in range(1, tries + 1):
            try:
                r = self.http.request(method, BASE + path, params={"id": self.user_id}, timeout=180,
                                      data=None if body is None else json.dumps(body))
                r.raise_for_status()
                data = r.json()
                if "error" in data:
                    raise RuntimeError(data.get("message", "IrriSAT error"))
                return data
            except (requests.RequestException, ValueError, RuntimeError) as e:
                if attempt == tries:  # ซ่อนรหัสผู้ใช้ที่อยู่ใน URL
                    reason = str(e).replace(self.user_id, "***")
                    raise RuntimeError(f"เรียก {path} ไม่สำเร็จ: {reason}") from None
                time.sleep(3 * attempt)

    def fields(self):
        return self.call("GET", "/user/managementunits/get/")["ManagementUnits"]

    def image_dates(self):
        items = self.call("GET", "/api/v2/server/services/maps/dates")["items"]
        return sorted(date.fromisoformat(i["date"]) for i in items)

    def kc(self, field_id):
        """{วันที่: Kc ดิบ}; ซีรีส์ 'Kc' คือค่าที่หน้าเว็บแสดงชื่อ Kc (Average)"""
        s = self.call("GET", f"/user/managementunits/data/cropgrowth/{field_id}").get("Series")
        if not s:
            raise RuntimeError("IrriSAT ไม่ส่งข้อมูล Kc")
        return {to_date(t): v for t, v in zip(s["Timestamp"], s["Kc"])}

    def set_dates(self, field_id, name, dates):
        """dates: {"PlantingDate"/"HarvestDate": timestamp}; ตรวจว่าเซิร์ฟเวอร์บันทึกค่าจริง"""
        for key, ts in dates.items():
            body = {"Id": field_id, "Name": name, key: f"{to_date(ts)}T00:00:00"}
            if self.call("PUT", f"/user/managementunits/settings/set{key.lower()}", body).get(key) != ts:
                raise RuntimeError(f"ตั้ง {key} ของ {name} ไม่สำเร็จ")


def backups():
    return json.loads(RESTORE.read_text(encoding="utf-8")) if RESTORE.exists() else {}


def update_backup(field_id, entry):
    """เพิ่มค่าเดิมของแปลง หรือลบออกเมื่อ entry เป็น None"""
    with RESTORE_LOCK:
        data = backups()
        data.pop(str(field_id), None)
        if entry:
            data[str(field_id)] = entry
        if data:
            tmp = RESTORE.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(RESTORE)
        else:
            RESTORE.unlink(missing_ok=True)


def restore_one(api, field_id, entry):
    try:
        api.set_dates(entry["id"], entry["name"], entry["dates"])
    except RuntimeError as e:
        old = ", ".join(f"{k} {to_date(ts)}" for k, ts in entry["dates"].items())
        raise RuntimeError(f"คืนค่าเดิมของ {entry['name']} ไม่สำเร็จ ({old}): {e}") from None
    update_backup(field_id, None)


def restore_all(api):
    for field_id, entry in backups().items():
        restore_one(api, field_id, entry)


def needed_changes(field, wanted):
    """วันที่ที่ต้องแก้ชั่วคราวเพื่อให้ได้ครบทุกภาพใน wanted (เรียงแล้ว)"""
    changes, plant, harvest = {}, field.get("PlantingDate"), field.get("HarvestDate")
    if wanted and plant and to_date(plant) > wanted[0]:
        changes["PlantingDate"] = to_ts(wanted[0])
    # ภาพที่เริ่มตรงกับวันเก็บเกี่ยวจะไม่ถูกส่งมา จึงต้องเลยไป 1 วัน
    if wanted and harvest and to_date(harvest) <= wanted[-1]:
        changes["HarvestDate"] = to_ts(wanted[-1] + timedelta(days=1))
    return changes


def fetch(api, field, wanted, expand):
    changes = needed_changes(field, wanted) if expand else {}
    if changes:
        entry = {"id": field["Id"], "name": field["Name"], "dates": {k: field[k] for k in changes}}
        update_backup(field["Id"], entry)
    try:
        if changes:
            api.set_dates(field["Id"], field["Name"], changes)
        raw = api.kc(field["Id"])
    finally:
        if changes:
            restore_one(api, field["Id"], entry)
    return {d: clean(raw[d]) for d in wanted if d in raw}


def fetch_all(api, fields, wanted, expand, stopped=lambda: False):
    """ดึงหลายแปลงพร้อมกัน คืน (ชื่อ, ค่า หรือ None, ข้อผิดพลาด หรือ None) ตามลำดับที่เสร็จ"""
    run = lambda f: None if stopped() else fetch(api, f, wanted, expand)
    with ThreadPoolExecutor(WORKERS) as pool:
        jobs = {pool.submit(run, f): f["Name"] for f in fields}
        try:
            for job in as_completed(jobs):
                error = job.exception()
                yield jobs[job], None if error else job.result(), error and str(error)
        finally:  # Ctrl+C: ไม่เริ่มแปลงใหม่ แต่รอแปลงที่ค้างคืนค่าให้เสร็จ
            pool.shutdown(cancel_futures=True)


def merge_json(path, names, result, wanted):
    """รวมค่าใหม่เข้ากับไฟล์เดิม ค่าเก่าที่อยู่นอกช่วงวันปลูกปัจจุบันจึงไม่หาย"""
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"days": [], "fields": {}}
    for name in names:
        values = data["fields"].setdefault(name, {})
        values.update({d.isoformat(): v for d, v in result[name].items()})
        data["fields"][name] = dict(sorted(values.items()))
    data["days"] = sorted({*data["days"], *(d.isoformat() for d in wanted)})
    data["updated"] = datetime.now(timezone(timedelta(hours=7))).strftime("%Y-%m-%d")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="ดึง Kc (Average) จาก IrriSAT v2")
    p.add_argument("--start", type=date.fromisoformat, help="YYYY-MM-DD (ปกติ: 1 ม.ค. ของปี --end)")
    p.add_argument("--end", type=date.fromisoformat, default=date.today(), help="YYYY-MM-DD (ปกติ: วันนี้)")
    p.add_argument("--exclude", nargs="*", default=EXCLUDE, metavar="ชื่อ", help="แปลงที่ไม่ดึง (ปกติ: %(default)s)")
    p.add_argument("--only", nargs="+", metavar="ชื่อ", help="ดึงเฉพาะแปลงเหล่านี้")
    p.add_argument("--out", type=Path, help="ไฟล์ CSV ปลายทาง")
    p.add_argument("--json", type=Path, help="รวมผลเข้าไฟล์ JSON ของ GitHub Pages แทนการเขียน CSV")
    p.add_argument("--read-only", action="store_true", help="ไม่แก้วันปลูก/วันเก็บเกี่ยว")
    p.add_argument("--list", action="store_true", help="แสดงรายชื่อแปลงแล้วจบ")
    a = p.parse_args()
    start = a.start or date(a.end.year, 1, 1)

    api = IrriSAT()
    if not (a.read_only or a.list):
        restore_all(api)
    fields = api.fields()
    if a.list:
        for f in fields:
            plant, harvest = (to_date(f[k]) if f.get(k) else "-" for k in ("PlantingDate", "HarvestDate"))
            print(f"{f['Name']}  ปลูก {plant}  เก็บเกี่ยว {harvest}")
        return
    if unknown := set(a.only or []) - {f["Name"] for f in fields}:
        raise RuntimeError(f"ไม่พบแปลง: {', '.join(unknown)}")
    fields = [f for f in fields if (f["Name"] in a.only if a.only else f["Name"] not in a.exclude)]
    wanted = [d for d in api.image_dates() if start <= d <= a.end]
    if not wanted or not fields:
        raise RuntimeError(f"ไม่มีแปลงหรือไม่มีภาพในช่วง {start} ถึง {a.end}")

    print(f"{start} ถึง {a.end}: {len(wanted)} วันที่, {len(fields)} แปลง")
    result, failed = {}, []
    for name, values, error in fetch_all(api, fields, wanted, not a.read_only):
        if error:
            failed.append(name)
            print(f"  {name}: ผิดพลาด {error}")
            continue
        result[name] = values
        print(f"  {name}: {len(values)}/{len(wanted)} วันที่, เป็น -999 {list(values.values()).count(NO_DATA)}")
    names = [f["Name"] for f in fields if f["Name"] in result]
    if names and a.json:
        merge_json(a.json, names, result, wanted)
        print(f"อัปเดต {a.json}")
    elif names:
        out = a.out or HERE / f"kc_{start}_{a.end}.csv"
        with open(out, "w", newline="", encoding="utf-8-sig") as fh:
            csv.writer(fh).writerows([["วันที่", *names],
                                      *([d, *(result[n].get(d, "") for n in names)] for d in wanted)])
        print(f"บันทึก {out}")
    if failed:
        raise RuntimeError(f"ดึงไม่สำเร็จ: {', '.join(failed)}")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        sys.exit(f"!! {e}")
