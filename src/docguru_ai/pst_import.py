"""นำเข้าอีเมลที่ E2 แตกจาก .pst แล้ว (pst_extractor.py -> pst_manifest.json + markdown/<email_id>.md)
E1 ไม่เปิดไฟล์ .pst เอง (ไม่ใช้ pypff) แค่ส่งผลของ E2 เข้า Document Router + index ตามสิทธิ์ใน manifest

  - เนื้อหาอีเมล: markdown/<email_id>.md (หัวเรื่อง ผู้ส่ง วันที่ เนื้อหา) -> route "markdown"
  - ไฟล์แนบ: path ใน attachments เทียบกับโฟลเดอร์ export -> ผ่าน Router ตามชนิดไฟล์ สิทธิ์เดียวกับอีเมล
  - allowed_roles ของ E2 ("public", "hr_only") -> groups ของ E1 ("all", "hr_only")
"""
from __future__ import annotations

import json
from pathlib import Path

from . import ingest


def roles_to_groups(roles: list[str]) -> list[str]:
    return list(dict.fromkeys("all" if r == "public" else r for r in roles)) or ["all"]


def import_export(export_dir: Path) -> dict:
    export_dir = Path(export_dir)
    manifest = json.loads((export_dir / "pst_manifest.json").read_text(encoding="utf-8"))
    report = {"emails": len(manifest), "ingested": [], "missing_attachments": [], "errors": []}
    for mail in manifest:
        groups = roles_to_groups(mail.get("allowed_roles") or ["public"])
        md = export_dir / "markdown" / f"{mail['email_id']}.md"
        if not md.exists():
            report["errors"].append(f"{mail['email_id']}: ไม่มี {md.name}")
            continue
        job = ingest.ingest_now(md, groups)
        report["ingested"].append({"email_id": mail["email_id"], "file": md.name, "groups": groups,
                                   "status": job["status"], "route": job.get("route"), "doc_id": job.get("doc_id"),
                                   "detail": job.get("detail")})
        for att in mail.get("attachments", []):
            path = (export_dir / att).resolve()
            if export_dir.resolve() not in path.parents:  # กัน path แปลก ๆ ใน manifest ชี้ออกนอกโฟลเดอร์ export
                report["errors"].append(f"{mail['email_id']}: ไฟล์แนบอยู่นอกโฟลเดอร์ export ({att})")
                continue
            if not path.exists():
                report["missing_attachments"].append({"email_id": mail["email_id"], "attachment": att})
                continue
            job = ingest.ingest_now(path, groups)
            report["ingested"].append({"email_id": mail["email_id"], "file": att, "groups": groups,
                                       "status": job["status"], "route": job.get("route"), "doc_id": job.get("doc_id"),
                                       "detail": job.get("detail")})
    return report
