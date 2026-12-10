# 01: Package and verify the air-gapped deployment bundle

Type: task
Status: resolved
Blocked by: None

**What to build:** Operators can export a versioned deployment bundle with images and offline model artifacts, then verify its integrity before install.

- [x] Bundle contains images, models, compose, scripts, SHA256SUMS, and bundle_manifest.json.
- [x] Dry-run exports without invoking Docker image export.
- [x] Verification detects missing or modified files.

## Answer

Implemented image export with architecture validation, required offline model directories, versioned bundle layout, manifest and checksums, and tamper verification. Dry-run and tamper cases pass in `tests/test_week8_airgap_maintenance.py`.

The core bundle excludes the upstream AMD64 PaddleOCR-VL image. An optional `--include-paddleocr-vl` switch includes it only after checking that the local image is `linux/arm64`; the manifest records optional inclusion state.
