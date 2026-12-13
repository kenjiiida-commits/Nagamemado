#!/bin/bash
# ながめ窓の DEB パッケージを作る:  bash packaging/build_deb.sh
set -euo pipefail
cd "$(dirname "$0")/.."

VERSION=$(grep -E '^VERSION = ' nagamemado.py | cut -d'"' -f2)
PKG=nagamemado
BUILD=$(mktemp -d)
ROOT="$BUILD/${PKG}_${VERSION}_all"

mkdir -p "$ROOT/DEBIAN" "$ROOT/usr/bin" "$ROOT/usr/share/$PKG" \
         "$ROOT/usr/share/applications" "$ROOT/usr/share/icons/hicolor/scalable/apps" \
         "$ROOT/usr/share/doc/$PKG"

install -m 644 nagamemado.py "$ROOT/usr/share/$PKG/"
install -m 644 nagamemado.svg "$ROOT/usr/share/icons/hicolor/scalable/apps/"
install -m 644 packaging/nagamemado.desktop "$ROOT/usr/share/applications/"
install -m 644 LICENSE "$ROOT/usr/share/doc/$PKG/copyright"

cat > "$ROOT/usr/bin/$PKG" <<'SH'
#!/bin/sh
exec python3 /usr/share/nagamemado/nagamemado.py "$@"
SH
chmod 755 "$ROOT/usr/bin/$PKG"

SIZE=$(du -sk "$ROOT/usr" | cut -f1)
# アプリセンターで文字化けしないよう、説明文は英語で書く
cat > "$ROOT/DEBIAN/control" <<CTRL
Package: $PKG
Version: $VERSION
Section: graphics
Priority: optional
Architecture: all
Installed-Size: $SIZE
Depends: python3 (>= 3.10), python3-pyside6.qtcore, python3-pyside6.qtgui, python3-pyside6.qtwidgets, python3-pyside6.qtnetwork
Recommends: python3-pil, ffmpeg, python3-pyside6.qtmultimedia, python3-pyside6.qtmultimediawidgets, qt6-image-formats-plugins, libqt6svg6, kimageformat6-plugins, libheif-plugin-libde265
Suggests: tsumugi-mado
Maintainer: Kenji Iida <kenjiiida-commits@users.noreply.github.com>
Homepage: https://github.com/kenjiiida-commits/Nagamemado
Description: Photo viewer for Ubuntu with thumbnails, map and slideshow
 Nagamemado is a simple photo viewer written in Python and PySide6.
 It shows the photos and videos in a folder as thumbnails and opens them
 large with zoom and rotation (lossless for JPEG). Other features:
  - EXIF information (date, camera, exposure, location)
  - Map view: geotagged photos and videos on the GSI map of Japan,
    with the travel route drawn in the order the photos were taken
  - Slideshow, favorites, sorting by date taken with monthly headers
  - Playing videos from smartphones (MP4 and others)
  - Comparing two photos side by side with linked zoom
  - Tilt-shift (miniature) effect, saved as a new file
  - Print layouts: 2 to 12 photos on one L, 2L, postcard or A4 sheet
  - Place names for photo locations and route export as GPX
  - Remembers dates and locations so large folders open quickly
  - Finding similar or duplicate photos
  - Exporting copies without location data for sharing
  - Sending photos to TsumugiMado to make a slideshow video
  - HEIC (iPhone) support
 The user interface is in Japanese.
CTRL

cat > "$ROOT/DEBIAN/postinst" <<'SH'
#!/bin/sh
set -e
command -v update-desktop-database >/dev/null && update-desktop-database -q /usr/share/applications || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t /usr/share/icons/hicolor || true
exit 0
SH
cp "$ROOT/DEBIAN/postinst" "$ROOT/DEBIAN/postrm"
chmod 755 "$ROOT/DEBIAN/postinst" "$ROOT/DEBIAN/postrm"

mkdir -p dist
dpkg-deb --root-owner-group --build "$ROOT" "dist/${PKG}_${VERSION}_all.deb"
rm -r "$BUILD"
echo "できました: dist/${PKG}_${VERSION}_all.deb"
