#!/bin/bash
# 由內往外簽一個 App：先簽清單裡的 Mach-O，最後簽 App 本身。簽的時候不用 --deep（只有驗證時用）。
# 用法：sign_app.sh <App> <身分的 SHA-1> <entitlements.plist> <Mach-O 清單檔> [鑰匙圈]
set -euo pipefail
APP="$1"; ID="$2"; ENT="$3"; LIST="$4"; KC="${5-}"
[[ "$ID" =~ ^[0-9A-F]{40}$ ]] || { echo "身分要用 40 碼 SHA-1" >&2; exit 1; }
ARGS=(--force --options runtime --timestamp --sign "$ID")
[ -z "$KC" ] || ARGS+=(--keychain "$KC")
while IFS= read -r P; do
    [ -n "$P" ] || continue
    codesign "${ARGS[@]}" "$APP/$P"
done < "$LIST"
codesign "${ARGS[@]}" --entitlements "$ENT" "$APP"
codesign --verify --strict --deep --verbose=2 "$APP"
