#!/bin/bash
# mac/dist/Open Pickle.app 을 만든다. 열쇠고리에 Developer ID 인증서가 있으면 그것으로, 없으면 임시로 서명한다.
# 서명이 같아야 새 판으로 바꿔도 열쇠고리가 토큰을 다시 묻지 않는다. 공증은 하지 않는다.
set -euo pipefail
cd "$(dirname "$0")"

swift build -c release --product OpenPickle
app="dist/Open Pickle.app"
rm -rf "$app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
cp "$(swift build -c release --show-bin-path)/OpenPickle" "$app/Contents/MacOS/OpenPickle"
strip -rSTx "$app/Contents/MacOS/OpenPickle"
icons=$(mktemp -d)
swift icon.swift "$icons/AppIcon.iconset"
iconutil -c icns -o "$app/Contents/Resources/AppIcon.icns" "$icons/AppIcon.iconset"
rm -rf "$icons"
cp Info.plist "$app/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleVersion $(git rev-list --count HEAD 2>/dev/null || echo 1)" "$app/Contents/Info.plist"

identity=$(security find-identity -v -p codesigning | awk '/Developer ID Application/ { print $2; exit }')
if [ -n "$identity" ]; then
  codesign --force --options runtime --timestamp=none --sign "$identity" "$app"
else
  codesign --force --sign - "$app"
fi
codesign --verify --strict "$app"
echo "$app"
