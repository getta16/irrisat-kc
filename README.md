# IrriSAT Kc

ดึงค่า Kc (Average) รายแปลงจาก [IrriSAT](https://www.irrisat.app) ตามช่วงวันที่ที่เลือก พร้อมเติมค่าที่ไม่มี (interpolation)

| ส่วน | ใช้ทำอะไร |
|---|---|
| `docs/` | หน้าเว็บ บน GitHub Pages แสดงข้อมูลจาก `data.json` ที่อัปเดตทุกวันจันทร์ |
| `irrisat_web.py` | เว็บเดียวกันแต่รันในเครื่องและดึงสดได้: `uv run irrisat_web.py` หรือ `start_web.bat` |
| `irrisat_kc.py` | ดึงจากคำสั่ง ได้ไฟล์ CSV ดูตัวเลือกด้วย `uv run irrisat_kc.py --help` |
| `apps_script/` | เมนูดึง Kc ใน Google Sheet |

## ตั้งค่า

ต้องมี [uv](https://docs.astral.sh/uv/) แล้วสร้าง `irrisat_config.json` (ไม่ถูก commit):

```json
{"user_id": "รหัสผู้ใช้ IrriSAT ของคุณ"}
```

สำหรับ GitHub Actions ให้ใส่รหัสเดียวกันเป็น repository secret ชื่อ `IRRISAT_USER_ID`

## ความหมายของค่า

- ข้อมูลมาทุก 8 วัน วันที่คือวันแรกของช่วงภาพ
- `-999` คือไม่มีข้อมูลหรือค่าติดลบ ต้องตัดออกก่อนคำนวณ
- ตัวเอียงสีเขียวคือค่าประมาณเชิงเส้น ไม่ใช่ค่าจาก IrriSAT
