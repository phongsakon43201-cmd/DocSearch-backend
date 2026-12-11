#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"
step() { printf '\n[%s/6] %s\n' "$1" "$2"; }
confirm() {
  local answer
  read -r -p "$1 [y/N] " answer
  [[ "$answer" == "y" || "$answer" == "Y" ]]
}
upsert_env() {
  local key="$1" value="$2"
  touch .env
  chmod 600 .env
  local escaped="${value//\\/\\\\}"
  escaped="${escaped//\'/\\\'}"
  local replacement="${key}='${escaped}'" tmp
  tmp="$(mktemp)"
  local found=0 line
  while IFS= read -r line || [[ -n "$line" ]]; do
    if [[ "$line" == "$key="* ]]; then
      printf '%s\n' "$replacement" >> "$tmp"
      found=1
    else
      printf '%s\n' "$line" >> "$tmp"
    fi
  done < .env
  if [[ "$found" -eq 0 ]]; then printf '%s\n' "$replacement" >> "$tmp"; fi
  mv "$tmp" .env
  chmod 600 .env
}

step 1 "Review bundle version and target host"
python3 -c 'import json; print("Bundle:", json.load(open("bundle_manifest.json", encoding="utf-8"))["version"])'
confirm "Continue with this bundle?" || exit 1

step 2 "Configure PostgreSQL credentials"
read -r -p "PostgreSQL database [docguru]: " db_name
db_name="${db_name:-docguru}"
read -r -p "PostgreSQL user [docguru]: " db_user
db_user="${db_user:-docguru}"
read -r -s -p "PostgreSQL password: " db_password
printf '\n'
[[ -n "$db_password" ]] || { echo "Password cannot be empty" >&2; exit 1; }
encoded_user="$(python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$db_user")"
encoded_password="$(python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$db_password")"
encoded_database="$(python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$db_name")"
upsert_env POSTGRES_DB "$db_name"
upsert_env POSTGRES_USER "$db_user"
upsert_env POSTGRES_PASSWORD "$db_password"
upsert_env DATABASE_URL "postgresql://${encoded_user}:${encoded_password}@postgres:5432/${encoded_database}"
unset db_password
unset encoded_user
unset encoded_password
unset encoded_database
read -r -s -p "AUTH_TOKEN_SECRET (at least 32 characters): " auth_secret
printf '\n'
[[ ${#auth_secret} -ge 32 && "$auth_secret" != CHANGE_ME* ]] || {
  echo "AUTH_TOKEN_SECRET must be a non-placeholder secret of at least 32 characters" >&2; exit 1;
}
upsert_env AUTH_TOKEN_SECRET "$auth_secret"
unset auth_secret
read -r -p "Public or internal deployment domain [docguru.local]: " domain
upsert_env DOMAIN "${domain:-docguru.local}"
read -r -p "TLS mode: auto, internal, or cert [internal]: " tls_mode
tls_mode="${tls_mode:-internal}"
[[ "$tls_mode" == "auto" || "$tls_mode" == "internal" || "$tls_mode" == "cert" ]] || {
  echo "TLS mode must be auto, internal, or cert" >&2; exit 2;
}
upsert_env TLS_MODE "$tls_mode"
upsert_env DEPLOYMENT_FILES_DIR ".."
if [[ "$tls_mode" == "cert" ]]; then
  read -r -p "Enterprise certificate path inside Caddy container [/etc/caddy/certs/fullchain.pem]: " cert_file
  read -r -p "Enterprise private key path inside Caddy container [/etc/caddy/certs/privkey.pem]: " key_file
  upsert_env TLS_CERT_FILE "${cert_file:-/etc/caddy/certs/fullchain.pem}"
  upsert_env TLS_KEY_FILE "${key_file:-/etc/caddy/certs/privkey.pem}"
fi
read -r -p "Backup directory on NVMe [/mnt/nvme/docguru/backups]: " backup_path
upsert_env BACKUP_ROOT "${backup_path:-/mnt/nvme/docguru/backups}"
read -r -p "Executable ingestion quiesce hook path: " quiesce_hook
read -r -p "Executable ingestion resume hook path: " resume_hook
[[ -x "$quiesce_hook" && -x "$resume_hook" ]] || { echo "Backup hooks must exist and be executable" >&2; exit 1; }
upsert_env BACKUP_QUIESCE_HOOK "$quiesce_hook"
upsert_env BACKUP_RESUME_HOOK "$resume_hook"

step 3 "Confirm Docker data-root is on NVMe"
docker_root="$(docker info --format '{{.DockerRootDir}}')"
printf 'Docker data-root: %s\n' "$docker_root"
confirm "Has the Docker data-root above been placed on DGX NVMe?" || exit 1

step 4 "Verify bundle checksums"
sha256sum -c SHA256SUMS
confirm "Checksums passed; continue to load and start services?" || exit 1

step 5 "Choose inference profiles"
profiles=()
if confirm "Start core GPU services?"; then profiles+=(gpu); fi
if confirm "Start optional OCR services?"; then
  paddle_image="ccr-2vdh3abv-pub.cnc.bj.baidubce.com/paddlepaddle/paddleocr-genai-vllm-server:latest-nvidia-gpu-sm120-offline"
  bundle_has_paddle="$(python3 -c 'import json; d=json.load(open("bundle_manifest.json", encoding="utf-8")); print(any(i.get("service") == "paddleocr-vl-server" and i.get("included") and i.get("architecture") == "linux/arm64 required" for i in d.get("optional_images", [])))')"
  paddle_arch="$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$paddle_image" 2>/dev/null || true)"
  if [[ "$bundle_has_paddle" != "True" && "$paddle_arch" != "linux/arm64" ]]; then
    echo "OCR profile needs a linux/arm64 PaddleOCR-VL image. The default core bundle omits this AMD64 image."
    echo "On an ARM64 staging host, build or pull a compatible image with this Compose tag, then run:"
    echo "  python3 scripts/airgap_packager.py --include-paddleocr-vl --model <typhoon-dir> --model <bge-dir> --model <typhoon-ocr-dir> --model <openthai-dir>"
    echo "Install that newly packaged bundle before enabling the OCR profile."
    exit 1
  fi
  profiles+=(ocr)
fi

step 6 "Load offline images and start selected services"
confirm "Verify checksums, load images, and run Docker Compose?" || exit 1
bash scripts/airgap_boot.sh "${profiles[@]}"
echo "Installation completed. Review service health before routing production traffic."
