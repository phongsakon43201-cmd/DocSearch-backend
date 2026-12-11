"""นำเข้า fixture pst_extractor_mock ของ E2 ผ่าน Document Router + index จริง (BGE-M3, Qdrant โหมดไฟล์) แล้วค้นตามสิทธิ์
ช้า (~1 นาทีบน CPU เพราะโหลดโมเดล) — ข้ามได้ด้วย -m "not slow\""""
import shutil
from pathlib import Path

import pytest

from docguru_ai import index
from docguru_ai.pst_import import import_export, roles_to_groups

FIXTURE = Path(__file__).resolve().parent.parent / "contracts" / "e2" / "fixtures" / "pst_extractor_mock"


def test_roles_to_groups():
    assert roles_to_groups(["public", "hr_only"]) == ["all", "hr_only"]


@pytest.mark.slow
@pytest.mark.skipif(not __import__("os").getenv("DOCGURU_E1_ENABLE_MODEL_TESTS"), reason="requires BGE-M3 model weights")
def test_pst_mock_export_ingests_with_rbac(tmp_path, monkeypatch):
    monkeypatch.setattr(index, "_client", None)  # Qdrant ของเทสต์นี้อยู่ใน tmp_path
    export = tmp_path / "pst_export"
    shutil.copytree(FIXTURE, export)
    report = import_export(export)

    assert report["emails"] == 1 and not report["errors"]
    mail = report["ingested"][0]
    assert mail["status"] == "ready" and mail["route"] == "markdown" and mail["groups"] == ["hr_only"]
    # fixture ของ E2 อ้างไฟล์แนบที่ไม่ได้ใส่มาใน fixtures/ -> ต้องรายงาน ไม่ใช่เงียบหรือพัง
    assert report["missing_attachments"] == [{"email_id": "pst_00001", "attachment": "attachments/bonus_policy_2026.pdf"}]

    q = "เกณฑ์การประเมินโบนัสผู้บริหาร"
    hits, _ = index.search(q, ["hr_only"], threshold=0.0)
    assert hits and "โบนัส" in hits[0].text and hits[0].page == 1
    blocked, _ = index.search(q, ["all"], threshold=0.0)  # ไม่มีสิทธิ์ hr_only -> ต้องไม่เห็นอีเมลนี้เลย
    assert not blocked
    index._client.close()




