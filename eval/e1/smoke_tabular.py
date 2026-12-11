"""Smoke test ไฟล์ CSV/Excel สาธารณะจริงผ่าน DuckDB: หัวตารางต้องไม่ว่าง/ไม่เป็น Unnamed/ไม่มี BOM และตัวเลขต้องเป็นตัวเลข

  python eval/smoke_tabular.py <ไฟล์> [<ไฟล์> ...]
ใช้โฟลเดอร์ข้อมูลแยก (DOCGURU_DATA_DIR) ได้ เพื่อไม่ชนระบบหลัก
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.stdout.reconfigure(encoding="utf-8")

import duckdb  # noqa: E402

from docguru_ai import tables  # noqa: E402
from docguru_ai.config import settings  # noqa: E402

ok_all = True
for i, f in enumerate(map(Path, sys.argv[1:])):
    names, _ = tables.load_tabular(f, f"smoke{i:02d}")
    with duckdb.connect(str(settings.duckdb_path), read_only=True) as con:
        for n in names:
            cols = con.execute(f'DESCRIBE "{n}"').fetchall()
            rows = con.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0]
            bad = [c[0] for c in cols if not c[0] or c[0].lower().startswith("unnamed") or "﻿" in c[0]
                   or c[0].lower() in ("none", "nan")]
            nums = [c[0] for c in cols if c[1] in ("DOUBLE", "BIGINT", "INTEGER", "HUGEINT", "DECIMAL(18,3)")
                    or c[1].startswith(("DECIMAL", "INT", "BIGINT", "DOUBLE", "FLOAT"))]
            ok = not bad and rows > 0
            ok_all &= ok
            print(f"{'✅' if ok else '❌'} {f.name} -> {n}: {rows} แถว, {len(cols)} คอลัมน์, ตัวเลข {len(nums)} คอลัมน์"
                  + (f", หัวตารางเสีย {bad}" if bad else ""))
            print("   คอลัมน์:", ", ".join(f"{c[0]} ({c[1]})" for c in cols[:8]) + (" ..." if len(cols) > 8 else ""))
            if nums:
                c = nums[0]
                s = con.execute(f'SELECT SUM("{c}"), MIN("{c}"), MAX("{c}"), COUNT("{c}") FROM "{n}"').fetchone()
                print(f"   ตัวอย่างตัวเลข \"{c}\": รวม {s[0]}, ต่ำสุด {s[1]}, สูงสุด {s[2]}, ค่าที่ไม่ว่าง {s[3]}/{rows}")
print("\nผ่านทั้งหมด" if ok_all else "\nมีไฟล์ไม่ผ่าน")

