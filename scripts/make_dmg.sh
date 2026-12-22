#!/bin/bash
# 做 DMG：App 加一個「應用程式」捷徑。用法：make_dmg.sh <App> <版本> <輸出>
set -euo pipefail
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
chmod 755 "$STAGE"
ditto "$1" "$STAGE/$(basename "$1")"
ln -s /Applications "$STAGE/Applications"
rm -f "$3"   # 上一次做到一半的先清掉，重試才做得起來
hdiutil create -quiet -volname "codenv $2" -srcfolder "$STAGE" -format UDZO "$3"
