#!/usr/bin/env bash
# Explicit main-only distinct key; PRs must not have access to this signer.
set -euo pipefail
set +x
APK="${1:?APK path}"
B64="${OMNI_CONTROL_ANDROID_KEYSTORE_B64:-}"
PW="${OMNI_CONTROL_ANDROID_KEYSTORE_PASSWORD:-}"
ALIAS="${OMNI_CONTROL_ANDROID_KEY_ALIAS:-}"
KEYPW="${OMNI_CONTROL_ANDROID_KEY_PASSWORD:-}"
PIN="${OMNI_CONTROL_ANDROID_SIGNER_SHA256:-}"
if [[ -z "$B64$PW$ALIAS$KEYPW$PIN" ]]; then echo "No permanent Control key configured; temporary pilot remains."; exit 0; fi
test -n "$B64" && test -n "$PW" && test -n "$ALIAS" && test -n "$KEYPW"
[[ "$PIN" =~ ^[a-f0-9]{64}$ ]]
umask 077
TMP="$(mktemp -d "${RUNNER_TEMP:-/tmp}/control-signing.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
printf '%s' "$B64" | base64 --decode > "$TMP/control.jks"
SIGNER="${ANDROID_HOME:?}/build-tools/36.0.0/apksigner"
"$SIGNER" sign --ks "$TMP/control.jks" --ks-key-alias "$ALIAS" --ks-pass env:OMNI_CONTROL_ANDROID_KEYSTORE_PASSWORD --key-pass env:OMNI_CONTROL_ANDROID_KEY_PASSWORD --out "$TMP/signed.apk" "$APK"
"$SIGNER" verify --verbose "$TMP/signed.apk"
ACTUAL="$("$SIGNER" verify --print-certs "$TMP/signed.apk" | awk '/Signer #1 certificate SHA-256 digest:/ {print $NF}')"
test "$ACTUAL" = "$PIN"
mv "$TMP/signed.apk" "$APK"
echo "PERMANENT CONTROL SIGNATURE: signer pin verified. Private pilot; no automatic publication." > "$(dirname "$APK")/SIGNING.txt"
