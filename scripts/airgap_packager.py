#!/usr/bin/env python3
"""Create and verify a transferable DocGuru DGX Spark bundle."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PADDLEOCR_SERVICE = "paddleocr-vl-server"


def compose_image_refs(include_paddleocr_vl: bool = False) -> tuple[list[str], str | None]:
    services: dict[str, str] = {}
    current_service = None
    compose_text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    for line in compose_text.splitlines():
        service_match = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
        if service_match:
            current_service = service_match.group(1)
            continue
        image_match = re.match(r"^    image:\s*([^\s]+)", line)
        if image_match and current_service:
            services[current_service] = image_match.group(1)
    optional_image = services.get(PADDLEOCR_SERVICE)
    images = [image for service, image in services.items()
              if service != PADDLEOCR_SERVICE or include_paddleocr_vl]
    return sorted(set(images)), optional_image


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_bundle(bundle: Path) -> bool:
    sums = bundle / "SHA256SUMS"
    if not sums.is_file():
        print("SHA256SUMS is missing", file=sys.stderr)
        return False
    valid = True
    lines = sums.read_text(encoding="utf-8").splitlines()
    listed = set()
    sums_path = sums.resolve()
    for line in lines:
        try:
            expected, relative = line.split("  ", 1)
        except ValueError:
            print(f"Malformed checksum line: {line!r}", file=sys.stderr)
            return False
        if not re.fullmatch(r"[0-9a-f]{64}", expected) or relative in listed:
            print(f"Invalid or duplicate checksum entry: {relative}", file=sys.stderr)
            return False
        target = bundle / relative
        try:
            target.resolve().relative_to(bundle.resolve())
        except ValueError:
            print(f"Checksum path escapes bundle: {relative}", file=sys.stderr)
            return False
        listed.add(relative)
        if not target.is_file() or sha256(target) != expected:
            print(f"FAILED: {relative}", file=sys.stderr)
            valid = False
    if valid:
        actual = {path.relative_to(bundle).as_posix() for path in bundle.rglob("*")
                  if path.is_file() and path.resolve() != sums_path}
        extra = actual - listed
        if extra:
            print(f"UNLISTED: {', '.join(sorted(extra))}", file=sys.stderr)
            valid = False
    if valid:
        print(f"Verified {len(lines)} files")
    return valid


def create_bundle(output: Path, version: str, models: list[str], dry_run: bool,
                  include_paddleocr_vl: bool = False) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*", version):
        raise ValueError("Version may contain only letters, digits, dot, underscore, plus, or hyphen")
    if not models:
        raise ValueError("At least one offline model directory is required")
    model_directories = [Path(item).expanduser().resolve() for item in models]
    if any(not source.is_dir() for source in model_directories):
        missing = [str(source) for source in model_directories if not source.is_dir()]
        raise FileNotFoundError(f"Model directories do not exist: {', '.join(missing)}")
    if len({source.name for source in model_directories}) != len(model_directories):
        raise ValueError("Model directory basenames must be unique")
    required_models = {"typhoon2.5-qwen3-30b-a3b", "bge-m3", "typhoon-ocr",
                       "OpenThai2.2-OCR-Markdown-20261127"}
    supplied_models = {source.name for source in model_directories}
    if not dry_run and supplied_models != required_models:
        raise ValueError("Production bundles require exactly these offline model directories: " +
                         ", ".join(sorted(required_models)))
    if not dry_run and any(not any(path.is_file() for path in source.rglob("*"))
                           for source in model_directories):
        raise ValueError("Offline model directories must contain files")
    bundle = output / f"docguru-dgx-bundle-{version}"
    if bundle.exists() and any(bundle.iterdir()):
        raise FileExistsError(f"Bundle already exists; choose a new version or output path: {bundle}")
    for directory in ("images", "models", "compose", "scripts"):
        (bundle / directory).mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "docker-compose.yml", bundle / "compose/docker-compose.yml")
    shutil.copy2(ROOT / "Caddyfile", bundle / "Caddyfile")
    paddle_config = ROOT / "paddleocr_vllm.yml"
    if paddle_config.is_file():
        shutil.copy2(paddle_config, bundle / "compose/paddleocr_vllm.yml")
    for name in ("airgap_boot.sh", "run_maintenance.py", "dgx-airgap-install-wizard.sh",
                 "caddy-entrypoint.sh",
                 "maintenance.cron", "backup_restore.sh"):
        source = ROOT / "scripts" / name
        if source.is_file():
            shutil.copy2(source, bundle / "scripts" / name)
    package_dir = bundle / "scripts/docguru_backend"
    package_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "src/docguru_backend/maintenance.py", package_dir / "maintenance.py")
    shutil.copy2(ROOT / "src/docguru_backend/contracts.py", package_dir / "contracts.py")
    shutil.copy2(ROOT / "src/docguru_backend/qdrant_store.py", package_dir / "qdrant_store.py")
    (package_dir / "__init__.py").write_text('"""Bundled maintenance entry point."""\n', encoding="utf-8")
    (bundle / "scripts/README.md").write_text(
        "# Offline models and maintenance\n\n"
        "Provide offline model directories named `typhoon2.5-qwen3-30b-a3b` (weights sourced from "
        "`Qwen/Qwen3-30B-A3B`), `bge-m3`, "
        "`typhoon-ocr`, and `OpenThai2.2-OCR-Markdown-20261127` when creating the bundle. "
        "The packager copies these into `models/`; the Compose services use those local paths. "
        "The core bundle omits PaddleOCR-VL because the upstream SM120 image is AMD64-only. "
        "For Japanese OCR, build or pull the linux/arm64 image on an ARM64 staging host, "
        "tag it as the Compose image, and package with `--include-paddleocr-vl`. "
        "The maintenance runner uses "
        "the deployed Python environment's `asyncpg` and `qdrant-client` packages.\n\n"
        "Run maintenance with `python scripts/run_maintenance.py --job all --dry-run`; reviewed "
        "changes require the explicit `--apply` flag. Configure daily cleanup "
        "and weekly optimize/drift-audit jobs from `scripts/maintenance.cron`.\n",
        encoding="utf-8",
    )
    image_refs, paddleocr_image = compose_image_refs(include_paddleocr_vl)
    if not dry_run and image_refs:
        for image in image_refs:
            architecture = subprocess.run(
                ["docker", "image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", image],
                check=True, capture_output=True, text=True,
            ).stdout.strip()
            if architecture != "linux/arm64":
                raise ValueError(f"{image} is {architecture}, expected linux/arm64 for DGX Spark")
        subprocess.run(["docker", "save", "-o", str(bundle / "images/images.tar"), *image_refs], check=True)
    model_sources = []
    for source in model_directories:
        shutil.copytree(source, bundle / "models" / source.name)
        model_sources.append({"directory": source.name})
    manifest = {"version": version, "created_at": datetime.now(timezone.utc).isoformat(),
                "images": image_refs,
                "optional_images": ([{"service": PADDLEOCR_SERVICE, "image": paddleocr_image,
                                      "included": include_paddleocr_vl,
                                      "architecture": "linux/arm64 required"}]
                                    if paddleocr_image else []),
                "models": model_sources,
                "docker_save_skipped": dry_run}
    (bundle / "bundle_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    sums_path = (bundle / "SHA256SUMS").resolve()
    files = sorted(path for path in bundle.rglob("*")
                   if path.is_file() and path.resolve() != sums_path)
    (bundle / "SHA256SUMS").write_text("".join(
        f"{sha256(path)}  {path.relative_to(bundle).as_posix()}\n" for path in files
    ), encoding="utf-8")
    return bundle


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--version", default="0.1.0")
    parser.add_argument("--model", action="append", default=[], metavar="DIRECTORY",
                        help="offline model artifact directory; repeat as needed")
    parser.add_argument("--dry-run", action="store_true", help="package metadata/models but skip docker save")
    parser.add_argument("--include-paddleocr-vl", action="store_true",
                        help="include the optional PaddleOCR-VL image after verifying it is linux/arm64")
    parser.add_argument("--verify", type=Path, metavar="BUNDLE", help="verify an existing bundle")
    args = parser.parse_args()
    if args.verify:
        return 0 if verify_bundle(args.verify) else 1
    bundle = create_bundle(args.output, args.version, args.model, args.dry_run,
                           include_paddleocr_vl=args.include_paddleocr_vl)
    print(f"Created {bundle}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
