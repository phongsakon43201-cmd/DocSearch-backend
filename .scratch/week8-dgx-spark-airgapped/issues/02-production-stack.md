# 02: Define the production DGX Spark stack

Type: task
Status: resolved
Blocked by: None

**What to build:** Operators can start the pinned production services and selectively enable the OCR profile while local Windows settings remain intact.

- [x] Base, GPU, and OCR profiles validate with Docker Compose.
- [x] Qdrant retains its 16G cap and NVMe-backed storage configuration.
- [x] OCR model allocations fit within the stated 128 GB unified-memory budget.

## Answer

Pinned the DGX Spark services and profiles, retained the Qdrant 16G cap, configured NVMe storage, and reserved GPU use for Docling. Default, GPU, and OCR Compose configurations validate; OCR utilization totals 0.66 of the 128 GB unified-memory budget.

The optional OCR profile keeps PaddleOCR-VL in Compose, while the core air-gap bundle omits its upstream AMD64 image. When Japanese OCR is needed, the ARM64 image must be built or pulled on a staging ARM64 host and included before the wizard allows the OCR profile to start.
