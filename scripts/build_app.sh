#!/bin/bash
# Builds PodCut.app for Apple Silicon: SwiftUI app + bundled Python engine + static ffmpeg/ffprobe.
# Runs on macOS (GitHub Actions macos-15). Output: build/PodCut.app and build/PodCut.zip
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/build"
APP="$OUT/PodCut.app"
RES="$APP/Contents/Resources"
VERSION="${VERSION:-1.0.1}"
BUILD_NUM="${BUILD_NUM:-1}"

rm -rf "$OUT"
mkdir -p "$APP/Contents/MacOS" "$RES/bin" "$RES/engine/app"

echo "== Swift app"
cd "$ROOT/app"
swift build -c release --arch arm64
cp "$(swift build -c release --arch arm64 --show-bin-path)/PodCut" "$APP/Contents/MacOS/PodCut"

echo "== Icon"
ICONSET="$OUT/PodCut.iconset"
mkdir -p "$ICONSET"
for s in 16 32 128 256 512; do
  sips -z $s $s "$ROOT/app/Resources/icon_1024.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  sips -z $((s*2)) $((s*2)) "$ROOT/app/Resources/icon_1024.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$RES/PodCut.icns"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>PodCut</string>
  <key>CFBundleDisplayName</key><string>PodCut</string>
  <key>CFBundleIdentifier</key><string>media.motionblur.podcut</string>
  <key>CFBundleExecutable</key><string>PodCut</string>
  <key>CFBundleIconFile</key><string>PodCut</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>${VERSION}</string>
  <key>CFBundleVersion</key><string>${BUILD_NUM}</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSArchitecturePriority</key><array><string>arm64</string></array>
  <key>LSApplicationCategoryType</key><string>public.app-category.video</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSHumanReadableCopyright</key><string>Motion Blur Media</string>
</dict></plist>
PLIST

echo "== Python runtime"
REL_ID="$(gh api repos/astral-sh/python-build-standalone/releases/latest --jq '.id')"
gh api --paginate "repos/astral-sh/python-build-standalone/releases/$REL_ID/assets?per_page=100" \
  --jq '.[].browser_download_url' > "$OUT/py_assets.txt"
PY_URL="$(grep -E 'cpython-3\.12\.[0-9]+(\+|%2B)[0-9]+-aarch64-apple-darwin-install_only\.tar\.gz$' "$OUT/py_assets.txt" | head -1 || true)"
if [ -z "$PY_URL" ]; then
  echo "No CPython 3.12 arm64 build found; sample of assets:"; grep aarch64-apple-darwin "$OUT/py_assets.txt" | head -20
  exit 1
fi
echo "$PY_URL"
curl -fsSL "$PY_URL" -o "$OUT/python.tar.gz"
tar -xzf "$OUT/python.tar.gz" -C "$RES/engine"   # creates engine/python
PY="$RES/engine/python/bin/python3"
"$PY" -m pip install --quiet --no-cache-dir --only-binary=:all: \
  numpy==2.5.4 psutil==7.2.2 pyobjc-core==13.0 pyobjc-framework-Cocoa==13.0 pyobjc-framework-Quartz==13.0 pyobjc-framework-Vision==13.0
# slim it down: no GUI toolkits, tests or caches
rm -rf "$RES/engine/python/lib/python3.12/test" "$RES/engine/python/lib/python3.12/idlelib" \
       "$RES/engine/python/lib/python3.12/tkinter" "$RES/engine/python/lib/python3.12/turtledemo" \
       "$RES/engine/python/lib/"tcl* "$RES/engine/python/lib/"tk* "$RES/engine/python/lib/"itcl* \
       "$RES/engine/python/share"
find "$RES/engine/python" -name "__pycache__" -type d -prune -exec rm -rf {} +
find "$RES/engine/python" -path "*site-packages/*/tests" -type d -prune -exec rm -rf {} +

echo "== Engine"
cp -R "$ROOT/engine/podcut_engine" "$RES/engine/app/"
find "$RES/engine/app" -name "__pycache__" -type d -prune -exec rm -rf {} +

echo "== ffmpeg"
# Pinned on purpose: ffmpeg 9.1 times MP3 files 529 samples differently from 9.0.2, which moved MP3 mics by up to
# 33 ms. Change the version only together with a green test run on macOS.
FFMPEG_BUILD="1789931890_9.0.2"
fetch_tool() {
  local name="$1" sha="$2" bin
  curl -fsSL --retry 3 "https://ffmpeg.martin-riedl.de/download/macos/arm64/${FFMPEG_BUILD}/${name}.zip" -o "$OUT/$name.zip"
  echo "$sha  $OUT/$name.zip" | shasum -a 256 -c -
  unzip -o -q "$OUT/$name.zip" -d "$OUT/$name-x"
  bin="$(find "$OUT/$name-x" -type f -name "$name" | head -1)"
  if [ -z "$bin" ] || ! file "$bin" | grep -q "arm64"; then echo "No arm64 $name in the download" >&2; return 1; fi
  cp "$bin" "$RES/bin/$name" && chmod +x "$RES/bin/$name"
}
fetch_tool ffmpeg c8ed4c4e6978a03c485edbfe4e0a5dc2380f8a30bba5150531b31b094492d924
fetch_tool ffprobe fcbe839537485eaee7a7a8bc5cbc0f90d53617e80943e8a5b2e31cb851197ea6
"$RES/bin/ffmpeg" -hide_banner -version | head -1
"$RES/bin/ffmpeg" -hide_banner -encoders 2>/dev/null | grep -E "h264_videotoolbox|libx264" || true

echo "== Sign (ad-hoc)"
xattr -cr "$APP"
find "$RES" -type f \( -name "*.so" -o -name "*.dylib" -o -perm -u+x \) -print0 | while IFS= read -r -d '' f; do
  if file "$f" | grep -q "Mach-O"; then codesign --force --sign - "$f" 2>/dev/null || true; fi
done
codesign --force --sign - "$APP"
codesign --verify --verbose=1 "$APP"

echo "== Zip"
cd "$OUT"
ditto -c -k --keepParent PodCut.app PodCut.zip
du -sh PodCut.app PodCut.zip
