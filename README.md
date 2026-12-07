# 🪓 Roblox Auto-Chop Bot (v8.4 Final — Cross-Platform Windows & macOS)

บอทตัดไม้อัตโนมัติสำหรับมินิเกมตัดไม้ใน Roblox (แนว Timberman) ที่รองรับทั้ง **Windows** และ **macOS** ทุกความละเอียดหน้าจอ (16:9, 16:10, 21:9 Ultrawide, Windowed)

## ✨ จุดเด่นของเวอร์ชัน Final (v8.4)
- **รองรับทั้ง Windows และ macOS**: ส่งปุ่มระดับ Low-Level (`Win32 SendInput` บน Windows / `Quartz CGEvent` บน macOS) และหน้าต่างควบคุม UI โทนมืดเฉพาะแพลตฟอร์ม (`Tkinter` บน Windows / Native `AppKit` บน macOS)
- **Auto-Calibrate ทุกขนาดหน้าจอ (`auto_calibrate.py`)**: ตรวจจับตำแหน่งแถบเวลาอัตโนมัติแล้วปรับสัดส่วนกรอบ ROI ทั้งหมดให้เข้ากับหน้าจอของคุณภายใน 1 คำสั่ง (16:9, 16:10, 21:9, 4K)
- **ระบบตรวจจับ 3 คู่ (Tri-Sensor 3-Pair Vision)**:
  - `S6` (บนสุด) อ่านกิ่งหลักเข้าคิว 5 ช่อง ด้วย CIELAB Background Subtraction รองรับต้นไม้ทุกสี
  - `S5` (กลางบน) ยืนยันและซ่อมคิวเมื่อ `S6` พลาด
  - `S4` (ล่างฝั่งตัวละคร) ป้องกันกิ่งฉุกเฉินก่อนถึงหัว
- **ฐานข้อมูลแยกกลยุทธ์ 20 ชนิดต้นไม้ (`trees.json`)**: ปรับความเร็วและความไวแยกตามชนิดต้นไม้ (ต้นเกมไวเก็บเวลาเต็ม 62–65ms, ต้นมะพร้าวนิ่ง 78ms, ท้ายเกมนิ่งจับภาพทัน 60–65ms) ทำสถิติสูงสุด **606+ คะแนน**
- **เลือกเป้าหมายคะแนนต่อรอบได้**: `[100]` `[200]` `[300]` `[400]` `[MAX]`
- **Live Transparent Overlay (macOS)**: วาดกรอบ 3 คู่, `%` กิ่ง, คิว 5 ช่อง, ชื่อต้นไม้ และการตัดสินใจทับหน้าเกมแบบโปร่งใส คลิกทะลุได้ และล่องหนต่อระบบจับภาพ (`NSWindowSharingNone`)
- **Self-Learning Engine + Session Recorder**: เรียนรู้ปรับจูนอัตโนมัติพร้อม Auto-Rollback และเลือกเปิดเก็บ Log + ภาพ Replay (`recordings/`) เพื่อวิเคราะห์ด้วย `analyze_session.py`

---

## 1. การติดตั้งและรันใช้งาน

### บน macOS
ดับเบิลคลิกไฟล์ **`Start_Bot.command`** (จะสร้าง `.venv` และติดตั้งแพ็กเกจให้อัตโนมัติในครั้งแรก) หรือรันใน Terminal:
```bash
./Start_Bot.command
```

> **สิทธิ์ที่ต้องเปิดบน macOS** (**System Settings > Privacy & Security**):
> 1. **Accessibility** — ให้แอป Terminal / Python ส่งปุ่ม `A`/`D`, คลิก `Play Again` และรับปุ่มลัด `F6`/`F8`/`F9`/`F10`
> 2. **Screen Recording** — ให้บอทจับภาพหน้าจอ Roblox

### บน Windows
1. ติดตั้ง **Python 3.10+** จาก https://www.python.org/downloads/ (ติ๊ก **"Add python.exe to PATH"**)
2. ดับเบิลคลิก **`Start_Bot.bat`** (จะสร้าง `.venv` และติดตั้งแพ็กเกจให้อัตโนมัติในครั้งแรก) หรือรันใน PowerShell:
```powershell
pip install -r requirements.txt
python ui.py
```
> แนะนำให้รันแบบ **Run as Administrator** บน Windows เพื่อให้ Global Hotkey `F6`/`F8` ทำงานได้ขณะโฟกัสหน้าต่าง Roblox

---

## 2. การปรับกรอบสำหรับหน้าจอใหม่ (สำคัญมากเมื่อเปลี่ยนเครื่อง/เปลี่ยนจอ!)

### วิธีที่ 1: ปรับกรอบอัตโนมัติใน 2 วินาที (แนะนำ)
เปิดเกม Roblox ให้เห็นหน้าต้นไม้และแถบเวลาด้านบน แล้วรัน:
- **macOS:** `.venv/bin/python auto_calibrate.py`
- **Windows:** `.venv\Scripts\python.exe auto_calibrate.py`

บอทจะจับภาพแถบเวลาแล้วคำนวณตำแหน่ง `S6`, `S5`, `S4`, `trunk`, `Play Again` ใหม่ทั้งหมดให้ตรงกับขนาดจอของคุณและบันทึกลง `config.json` อัตโนมัติ

### วิธีที่ 2: ลากกรอบด้วยตัวเอง (Manual Calibration)
```bash
python calibrate.py
```
- กดเลข `1`–`6` เลือกกรอบ, ลากเมาส์วาดใหม่, กด `R` จับภาพใหม่, กด `S` บันทึก, กด `Q` ออก

---

## 3. ปุ่มควบคุมขณะใช้งาน
- **`F6`** : เริ่มตัด / หยุดชั่วคราว (สลับไปหน้าต่าง Roblox ก่อนกด)
- **`F9` / `F10`** : ปรับช้าลง / เร็วขึ้นทีละ 5ms (คลิกตัวเลขบน UI เพื่อรีเซ็ต)
- **`F8`** : ปิดโปรแกรม

---

## 4. โครงสร้างไฟล์หลัก
| ไฟล์ | หน้าที่ |
|---|---|
| `ui.py` / `ui_macos.py` | หน้าต่างควบคุมหลัก (Windows Tkinter / macOS AppKit) |
| `bot.py` | ลูปหลัก, Queue 5 ช่อง, 3-Pair Tri-Sensor, Target Score, Auto Play Again |
| `detector.py` | วิเคราะห์ภาพ CIELAB + Background Subtraction + Timer Bar + Popup Check |
| `trees.json` / `tree_profiles.py` | ฐานข้อมูลกลยุทธ์แยก 20 ชนิดต้นไม้ (แก้ไขค่าความเร็ว/ความไวรายต้นได้) |
| `learner.py` | ระบบ Self-Learning + Auto-Rollback (สร้าง `brain_v7.json` อัตโนมัติ) |
| `overlay_macos.py` | Transparent Click-Through Overlay ทับหน้าเกม (macOS) |
| `auto_calibrate.py` / `calibrate.py` | เครื่องมือปรับกรอบอัตโนมัติและแบบลากเองสำหรับทุกขนาดหน้าจอ |
| `input_backend.py` / `input_win32.py` / `input_macos.py` | ระบบส่งปุ่ม, คลิกเมาส์ และ Global Hotkeys ข้ามแพลตฟอร์ม |
| `recorder.py` / `analyze_session.py` | ระบบบันทึก Log/Replay และสรุปผลวิเคราะห์ย้อนหลัง |
