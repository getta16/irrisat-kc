# /// script
# requires-python = ">=3.10"
# dependencies = ["requests>=2.31"]
# ///
"""หน้าเว็บในเครื่องสำหรับดึง Kc จาก IrriSAT: uv run irrisat_web.py [--port 8765] [--no-open]"""
import argparse
import json
import sys
import threading
import webbrowser
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import irrisat_kc as kc

PAGE = kc.HERE / "docs" / "index.html"  # ไฟล์เดียวกับที่ใช้บน GitHub Pages
LOCK = threading.Lock()
JOB = {"running": False, "cancel": False, "fields": [], "days": [], "error": None}
CATALOG = {}  # รายชื่อแปลงและวันที่ภาพล่าสุดที่โหลดไว้ ใช้ซ้ำตอนตรวจช่วงวันที่


def overview(_=None):
    api = kc.IrriSAT()
    CATALOG.update(fields=api.fields(), images=api.image_dates())
    iso = lambda f, k: kc.to_date(f[k]).isoformat() if f.get(k) else None
    return {"fields": [{"name": f["Name"], "plant": iso(f, "PlantingDate"), "harvest": iso(f, "HarvestDate"),
                        "selected": f["Name"] not in kc.EXCLUDE} for f in CATALOG["fields"]],
            "latest": CATALOG["images"][-1].isoformat(), "pending_restore": kc.RESTORE.exists()}


def selection(body):
    """(แปลงที่เลือก, วันที่ภาพในช่วง)"""
    try:
        start, end, names = date.fromisoformat(body["start"]), date.fromisoformat(body["end"]), set(body["fields"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("ข้อมูลที่ส่งมาไม่ถูกต้อง") from None
    if not CATALOG:
        overview()
    fields = [f for f in CATALOG["fields"] if f["Name"] in names]
    wanted = [d for d in CATALOG["images"] if start <= d <= end]
    if not fields:
        raise ValueError("ยังไม่ได้เลือกแปลง")
    if not wanted:
        raise ValueError(f"ไม่มีภาพในช่วงนี้ (ภาพล่าสุด {CATALOG['images'][-1]})")
    return fields, wanted


def plan(body):
    fields, wanted = selection(body)
    return {"limited": [f["Name"] for f in fields if kc.needed_changes(f, wanted)]}


def run_job(api, fields, wanted, expand):
    rows = {r["name"]: r for r in JOB["fields"]}
    try:
        for name, values, error in kc.fetch_all(api, fields, wanted, expand, lambda: JOB["cancel"]):
            rows[name]["values"] = {d.isoformat(): v for d, v in (values or {}).items()}
            rows[name]["error"] = error
            rows[name]["state"] = "failed" if error else "cancelled" if values is None else "done"
    except Exception as e:
        JOB["error"] = f"{type(e).__name__}: {e}"
    finally:
        JOB["running"] = False


def start_job(body):
    with LOCK:
        if JOB["running"]:
            raise ValueError("กำลังดึงข้อมูลอยู่ รอให้เสร็จก่อน")
        api, expand = kc.IrriSAT(), body.get("expand") is True
        if expand:  # ต้องใช้วันที่จริงล่าสุดเป็นค่าที่จะคืน
            kc.restore_all(api)
            overview()
        fields, wanted = selection(body)
        JOB.update(running=True, cancel=False, error=None, days=[d.isoformat() for d in wanted],
                   fields=[{"name": f["Name"], "state": "running", "values": {}, "error": None} for f in fields])
        threading.Thread(target=run_job, args=(api, fields, wanted, expand)).start()
    return {}


def cancel_job(_):
    JOB["cancel"] = True
    return {}


def restore_dates(_):
    with LOCK:
        if JOB["running"]:
            raise ValueError("กำลังดึงข้อมูลอยู่ รอให้เสร็จก่อน")
        kc.restore_all(kc.IrriSAT())
    return {}


class Handler(BaseHTTPRequestHandler):
    ROUTES = {("GET", "/api/overview"): overview, ("GET", "/api/status"): lambda _: JOB, ("POST", "/api/plan"): plan,
              ("POST", "/api/start"): start_job, ("POST", "/api/cancel"): cancel_job,
              ("POST", "/api/restore"): restore_dates}

    def log_message(self, *args):
        pass

    def reply(self, status, body):
        page = isinstance(body, bytes)
        data = body if page else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", f"{'text/html' if page else 'application/json'}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(data)

    def allowed(self):
        """กันเว็บอื่นสั่งงานผ่านเบราว์เซอร์ (CSRF และ DNS rebinding)"""
        hosts = {f"{h}:{self.server.server_port}" for h in ("localhost", "127.0.0.1")}
        return (self.headers.get("Host") in hosts
                and self.headers.get("Origin") in {None, *(f"http://{h}" for h in hosts)}
                and (self.command == "GET" or self.headers.get("Content-Type") == "application/json"))

    def do_GET(self):
        route = self.ROUTES.get((self.command, self.path))
        if not self.allowed():
            return self.reply(403, {"error": "forbidden"})
        if self.command == "GET" and self.path == "/":
            return self.reply(200, PAGE.read_bytes())
        if not route:
            return self.reply(404, {"error": "not found"})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            self.reply(200, route(body))
        except Exception as e:
            self.reply(400 if isinstance(e, ValueError) else 502, {"error": str(e) or type(e).__name__})

    do_POST = do_GET


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="หน้าเว็บดึง Kc จาก IrriSAT")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-open", action="store_true", help="ไม่เปิดเบราว์เซอร์อัตโนมัติ")
    a = p.parse_args()
    server, url = ThreadingHTTPServer(("127.0.0.1", a.port), Handler), f"http://localhost:{a.port}"
    print(f"เปิดที่ {url}  (กด Ctrl+C เพื่อปิด)", flush=True)
    if not a.no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        JOB["cancel"] = True  # แปลงที่กำลังดึงจะคืนค่าเดิมให้เสร็จก่อนโปรแกรมจบ


if __name__ == "__main__":
    main()
