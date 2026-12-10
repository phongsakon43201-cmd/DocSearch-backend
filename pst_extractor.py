#!/usr/bin/env python3
"""
DocGuru — Engineer 2: Outlook .pst Extractor (pypff / libpff LGPL-Compliant)
============================================================================
Extracts Outlook .pst emails and attachments using `pypff` as an unmodified
external LGPL library, converting each email into Markdown + metadata JSON
ready for the DocGuru ingestion pipeline (Docling / MarkItDown / Qdrant).

Usage:
  # Dry-run mock test (no pypff required)
  python3 pst_extractor.py --mock --out-dir ./pst_out

  # Live extraction (requires `pip install libpff-python`)
  python3 pst_extractor.py --pst-file ./corpus_thai/doc_045.pst --allowed-roles hr_only --out-dir ./pst_out
"""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, List


@dataclass
class ExtractedEmail:
    email_id: str
    folder: str
    subject: str
    sender: str
    sent_at: str
    body_text: str
    attachments: List[str]
    allowed_roles: List[str]
    content_hash: str


def _walk_pypff_folder(
    folder: Any,
    folder_path: str,
    attach_dir: Path,
    allowed_roles: List[str],
    out_emails: List[ExtractedEmail],
) -> None:
    name = folder.get_name() or "root"
    curr_path = f"{folder_path}/{name}".strip("/")

    for i in range(folder.get_number_of_sub_messages()):
        msg = folder.get_sub_message(i)
        subject = msg.get_subject() or "(No Subject)"
        sender = msg.get_sender_name() or "Unknown"
        sent_at = str(msg.get_delivery_time() or "")
        body_bytes = msg.get_plain_text_body() or b""
        body_text = body_bytes.decode("utf-8", errors="replace") if isinstance(body_bytes, bytes) else str(body_bytes)

        saved_attachments: List[str] = []
        for a_idx in range(msg.get_number_of_attachments()):
            att = msg.get_attachment(a_idx)
            size = att.get_size()
            if size > 0:
                att_data = att.read_buffer(size)
                att_name = f"msg_{len(out_emails):04d}_att_{a_idx}.bin"
                att_path = attach_dir / att_name
                att_path.write_bytes(att_data)
                saved_attachments.append(str(att_path))

        digest = hashlib.sha256(f"{subject}|{sender}|{body_text}".encode("utf-8")).hexdigest()[:16]
        out_emails.append(
            ExtractedEmail(
                email_id=f"pst_{len(out_emails) + 1:05d}",
                folder=curr_path,
                subject=subject,
                sender=sender,
                sent_at=sent_at,
                body_text=body_text,
                attachments=saved_attachments,
                allowed_roles=allowed_roles,
                content_hash=digest,
            )
        )

    for j in range(folder.get_number_of_sub_folders()):
        _walk_pypff_folder(folder.get_sub_folder(j), curr_path, attach_dir, allowed_roles, out_emails)


def extract_pst_live(pst_path: Path, out_dir: Path, allowed_roles: List[str]) -> List[ExtractedEmail]:
    """Calls external unmodified `pypff` (LGPL) library to unpack .pst messages & attachments."""
    import pypff  # type: ignore

    attach_dir = out_dir / "attachments"
    attach_dir.mkdir(parents=True, exist_ok=True)

    pst = pypff.file()
    pst.open(str(pst_path))
    emails: List[ExtractedEmail] = []
    try:
        root = pst.get_root_folder()
        if root is not None:
            _walk_pypff_folder(root, "", attach_dir, allowed_roles, emails)
    finally:
        pst.close()
    return emails


def write_emails_to_markdown(emails: List[ExtractedEmail], out_dir: Path) -> None:
    md_dir = out_dir / "markdown"
    md_dir.mkdir(parents=True, exist_ok=True)
    manifest: List[Dict[str, Any]] = []

    for em in emails:
        md = (
            f"# {em.subject}\n\n"
            f"- **Folder:** {em.folder}\n"
            f"- **Sender:** {em.sender}\n"
            f"- **Date:** {em.sent_at}\n"
            f"- **Allowed Roles:** {', '.join(em.allowed_roles)}\n\n"
            f"{em.body_text}\n"
        )
        md_file = md_dir / f"{em.email_id}.md"
        md_file.write_text(md, encoding="utf-8")
        manifest.append(asdict(em))

    (out_dir / "pst_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="DocGuru Outlook .pst Extractor (pypff LGPL)")
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--pst-file", type=Path, default=None)
    parser.add_argument("--allowed-roles", nargs="+", default=["hr_only"])
    parser.add_argument("--out-dir", type=Path, default=Path("./pst_out"))
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    if args.mock:
        emails = [
            ExtractedEmail(
                email_id="pst_00001",
                folder="Inbox/HR",
                subject="ประกาศปรับโครงสร้างโบนัสประจำปี 2569 (ลับเฉพาะฝ่ายบุคคล)",
                sender="hr-director@company.co.th",
                sent_at="2026-11-15 09:30:00",
                body_text="แนบไฟล์เกณฑ์การประเมินโบนัสระดับผู้บริหาร ห้ามเผยแพร่ภายนอกฝ่าย HR",
                attachments=["attachments/bonus_policy_2026.pdf"],
                allowed_roles=args.allowed_roles,
                content_hash="a1b2c3d4e5f60718",
            )
        ]
    else:
        if not args.pst_file or not args.pst_file.exists():
            raise FileNotFoundError("Provide a valid --pst-file path.")
        emails = extract_pst_live(args.pst_file, args.out_dir, args.allowed_roles)

    write_emails_to_markdown(emails, args.out_dir)
    print(f"[OK] Extracted {len(emails)} emails -> {args.out_dir}/markdown & pst_manifest.json")


if __name__ == "__main__":
    main()
