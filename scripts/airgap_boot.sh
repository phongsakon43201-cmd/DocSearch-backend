#!/usr/bin/env bash
set -euo pipefail
BUNDLE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$BUNDLE_DIR"
[[ -f .env ]] || { echo "Missing bundle .env; run scripts/dgx-airgap-install-wizard.sh first" >&2; exit 1; }
sha256sum -c SHA256SUMS
[[ -f images/images.tar ]] || { echo "Missing images/images.tar; this is not an installable offline bundle" >&2; exit 1; }
docker load -i images/images.tar
profiles=()
for profile in "$@"; do
  case "$profile" in gpu|ocr) profiles+=(--profile "$profile");;
    *) echo "Unknown Compose profile: $profile" >&2; exit 2;;
  esac
done
if [[ " ${profiles[*]} " == *" ocr "* ]]; then
  paddle_image="ccr-2vdh3abv-pub.cnc.bj.baidubce.com/paddlepaddle/paddleocr-genai-vllm-server:latest-nvidia-gpu-sm120-offline"
  paddle_arch="$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$paddle_image" 2>/dev/null || true)"
  [[ "$paddle_arch" == "linux/arm64" ]] || {
    echo "OCR profile requires a staged linux/arm64 PaddleOCR-VL image: $paddle_image" >&2
    exit 1
  }
fi
docker compose --env-file "$BUNDLE_DIR/.env" -f compose/docker-compose.yml "${profiles[@]}" up -d --pull never
