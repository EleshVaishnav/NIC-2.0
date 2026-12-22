#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
INSTALL_APP="${1:-$HOME/Applications/Parmana.app}"

echo "▸ Building ParmanaMac (release)..."
cd "$SCRIPT_DIR"
swift build -c release

BIN_PATH="$(swift build -c release --show-bin-path)/ParmanaMac"
if [ ! -x "$BIN_PATH" ]; then
  echo "✗ Build failed: binary not found at $BIN_PATH"
  exit 1
fi

echo "▸ Packaging $INSTALL_APP..."
rm -rf "$INSTALL_APP"
mkdir -p "$INSTALL_APP/Contents/MacOS" "$INSTALL_APP/Contents/Resources"
cp "$BIN_PATH" "$INSTALL_APP/Contents/MacOS/ParmanaMac"
chmod +x "$INSTALL_APP/Contents/MacOS/ParmanaMac"

# Generate clean macOS AppIcon.icns via Python/Pillow if available
ICONSET_DIR="$(mktemp -d)/Parmana.iconset"
mkdir -p "$ICONSET_DIR"
if "$REPO_DIR/.venv/bin/python" -c "
import os
from PIL import Image, ImageDraw, ImageFont
sizes = [16, 32, 64, 128, 256, 512]
out = '$ICONSET_DIR'
for s in sizes:
    for scale in (1, 2):
        px = s * scale
        if px > 1024:
            continue
        img = Image.new('RGBA', (px, px), (12, 16, 28, 255))
        draw = ImageDraw.Draw(img)
        r = int(px * 0.22)
        draw.rounded_rectangle([0, 0, px - 1, px - 1], radius=r, fill=(15, 23, 42, 255), outline=(0, 255, 136, 255), width=max(2, px // 32))
        # Draw geometric 'P' + spark mark
        m = int(px * 0.26)
        w = max(3, px // 10)
        draw.rectangle([m, m, m + w, px - m], fill=(0, 255, 136, 255))
        draw.arc([m, m, px - m, int(px * 0.62)], start=270, end=90, fill=(0, 255, 136, 255), width=w)
        draw.rectangle([m, m, int(px * 0.56), m + w], fill=(0, 255, 136, 255))
        draw.rectangle([m, int(px * 0.52), int(px * 0.56), int(px * 0.52) + w], fill=(0, 255, 136, 255))
        suffix = f'icon_{s}x{s}@2x.png' if scale == 2 else f'icon_{s}x{s}.png'
        img.save(os.path.join(out, suffix))
" 2>/dev/null; then
  iconutil -c icns "$ICONSET_DIR" -o "$INSTALL_APP/Contents/Resources/AppIcon.icns" 2>/dev/null || true
fi
rm -rf "$(dirname "$ICONSET_DIR")"

cat > "$INSTALL_APP/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>en</string>
  <key>CFBundleExecutable</key>
  <string>ParmanaMac</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>CFBundleIdentifier</key>
  <string>com.eleshvaishnav.parmana</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>Pramāṇa</string>
  <key>CFBundleDisplayName</key>
  <string>Pramāṇa</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>2.0.0</string>
  <key>CFBundleVersion</key>
  <string>1</string>
  <key>LSMinimumSystemVersion</key>
  <string>14.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>ParmanaRepoPath</key>
  <string>$REPO_DIR</string>
</dict>
</plist>
EOF

codesign --force --deep --sign - "$INSTALL_APP" 2>/dev/null || true
echo "✓ Installed: $INSTALL_APP"
