#!/bin/bash
# 簽章 → 公證 → 裝訂票據 → 做 DMG → DMG 也簽章、公證、裝訂。只在 GitHub 的一次性機器上跑。
# 金鑰只從環境變數來，只寫進這次的暫存資料夾與臨時鑰匙圈，離開時（成功或失敗）都刪掉。
# 用法：sign_and_notarize.sh <App> <版本> <Mach-O 清單檔> <輸出的 DMG>
set -euo pipefail
set +x
[ "${GITHUB_ACTIONS-}" = true ] || { echo "這支只給 GitHub Actions 跑" >&2; exit 1; }
APP="$1"; VERSION="$2"; LIST="$3"; DMG="$4"
HERE="$(cd "$(dirname "$0")" && pwd)"
for V in APPLE_TEAM_ID APPLE_CERT_P12_BASE64 APPLE_CERT_PASSWORD NOTARY_KEY_P8 NOTARY_KEY_ID NOTARY_ISSUER_ID; do
    [ -n "${!V-}" ] || { echo "缺少設定：$V" >&2; exit 1; }
done
[[ "$APPLE_TEAM_ID" =~ ^[A-Z0-9]{10}$ ]] || { echo "APPLE_TEAM_ID 要是 10 碼" >&2; exit 1; }

WORK="$(mktemp -d)"   # 只有自己讀得到（700）
KC="$WORK/sign.keychain-db"
cleanup() { security delete-keychain "$KC" >/dev/null 2>&1 || true; rm -rf "$WORK"; }
trap cleanup EXIT

KCPW="$(openssl rand -hex 32)"
security create-keychain -p "$KCPW" "$KC"
security set-keychain-settings -lut 14400 "$KC"
security unlock-keychain -p "$KCPW" "$KC"
printf '%s' "$APPLE_CERT_P12_BASE64" | base64 --decode > "$WORK/cert.p12"
# -x：匯入後不能再匯出；只准 codesign 使用
security import "$WORK/cert.p12" -k "$KC" -f pkcs12 -P "$APPLE_CERT_PASSWORD" -x -T /usr/bin/codesign >/dev/null
rm -f "$WORK/cert.p12"
security set-key-partition-list -S apple-tool:,apple: -s -k "$KCPW" "$KC" >/dev/null
# codesign 要在搜尋清單裡才找得到這個鑰匙圈（這台機器用完就丟）
security list-keychains -d user -s "$KC"
printf '%s\n' "$NOTARY_KEY_P8" > "$WORK/notary.p8"
unset APPLE_CERT_P12_BASE64 APPLE_CERT_PASSWORD NOTARY_KEY_P8 KCPW

# 鑰匙圈裡要剛好一個屬於這個 Team 的 Developer ID Application
FOUND="$(security find-identity -v -p codesigning "$KC" | grep -F '"Developer ID Application: ' | grep -F "($APPLE_TEAM_ID)\"" || true)"
[ "$(grep -c . <<<"$FOUND")" = 1 ] || { echo "找不到（或不只一個）$APPLE_TEAM_ID 的 Developer ID Application 憑證" >&2; exit 1; }
ID="$(grep -oE '\b[0-9A-F]{40}\b' <<<"$FOUND")"

# Apple 的時間戳記與票據服務、hdiutil 偶爾會暫時失敗；失敗就要重新核准，所以先原地重試
retry() {
    local I
    for I in 1 2 3 4 5; do
        if "$@"; then return 0; fi
        [ "$I" = 5 ] || sleep "${RETRY_DELAY:-30}"
    done
    return 1
}

submit() {  # 只送出、不等結果，先把編號拿到手；沒拿到編號才算失敗
    local OUT
    OUT="$(xcrun notarytool submit "$1" --key "$WORK/notary.p8" --key-id "$NOTARY_KEY_ID" --issuer "$NOTARY_ISSUER_ID" \
        --output-format json)" || true
    SID="$(jq -r '.id // empty' <<<"$OUT" 2>/dev/null || true)"
    [ -n "$SID" ]
}

notarize() {
    # 等待上限約 60 分鐘（50 分鐘＋最後一輪 10 分鐘），要做兩次，合計要小於 job 的 150 分鐘
    local OUT="" SID="" STATUS="" END
    retry submit "$1" || true
    END=$((SECONDS + ${NOTARY_LIMIT:-3000}))
    while [ -n "$SID" ]; do
        # 斷線或逾時就用同一個編號接著等，不必重送、也不必重新核准
        OUT="$(xcrun notarytool wait "$SID" --key "$WORK/notary.p8" --key-id "$NOTARY_KEY_ID" --issuer "$NOTARY_ISSUER_ID" \
            --timeout 10m --output-format json)" || true
        STATUS="$(jq -r '.status // empty' <<<"$OUT" 2>/dev/null || true)"
        case "$STATUS" in Accepted|Invalid|Rejected) break ;; esac
        [ "$SECONDS" -lt "$END" ] || break
        sleep "${RETRY_DELAY:-30}"
    done
    echo "公證 $(basename "$1")：${STATUS:-沒有回應}（${SID:-沒有編號}）"
    [ "$STATUS" != Accepted ] || return 0
    [ -z "$SID" ] || xcrun notarytool log "$SID" --key "$WORK/notary.p8" --key-id "$NOTARY_KEY_ID" --issuer "$NOTARY_ISSUER_ID" || true
    return 1
}

retry "$HERE/sign_app.sh" "$APP" "$ID" "$HERE/../entitlements.plist" "$LIST" "$KC"
ditto -c -k --keepParent "$APP" "$WORK/app.zip"
notarize "$WORK/app.zip"
retry xcrun stapler staple "$APP"

retry "$HERE/make_dmg.sh" "$APP" "$VERSION" "$DMG"
retry codesign --force --timestamp --sign "$ID" --keychain "$KC" "$DMG"
notarize "$DMG"
retry xcrun stapler staple "$DMG"
