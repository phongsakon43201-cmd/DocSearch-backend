#!/bin/sh
set -eu

mode="${TLS_MODE:-auto}"
case "$mode" in
  auto)
    tls_directive=
    ;;
  internal)
    tls_directive="    tls internal"
    ;;
  cert)
    : "${TLS_CERT_FILE:?TLS_CERT_FILE is required when TLS_MODE=cert}"
    : "${TLS_KEY_FILE:?TLS_KEY_FILE is required when TLS_MODE=cert}"
    tls_directive="    tls ${TLS_CERT_FILE} ${TLS_KEY_FILE}"
    ;;
  *)
    echo "TLS_MODE must be auto, internal, or cert" >&2
    exit 2
    ;;
esac

awk -v tls_directive="$tls_directive" \
  '$0 == "    __TLS_DIRECTIVE__" { if (tls_directive != "") print tls_directive; next } { print }' \
  /etc/caddy/Caddyfile > /tmp/Caddyfile
exec caddy run --config /tmp/Caddyfile --adapter caddyfile
