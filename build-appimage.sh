#!/usr/bin/env bash
# Build a self-contained Linux AppImage for the Project Berry.
#
#   ./build-appimage.sh   ->  dist/ProjectBerry-<version>-x86_64.AppImage
#
# The AppDir bundles GTK 4, PyGObject, a Python 3.12 runtime, the transcription
# stack (faster-whisper / numpy / av / opencv) and static ffmpeg, so the image
# runs on any recent x86_64 desktop without installing anything. glibc itself
# is left to the host, so the image needs a distro with glibc >= 2.39
# (Ubuntu 24.04+, Fedora 40+, Debian testing).
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

VERSION="${VERSION:-1.0.0}"
APP=project-berry
APPID=xyz.strawhats.ProjectBerry
BUILD="$ROOT/build/appimage"
STAGE="$BUILD/AppDir"
TOOLS="${MMG_TOOLS:-$HOME/.cache/mmg-build}"
OUT="$ROOT/dist/ProjectBerry-${VERSION}-x86_64.AppImage"
PYVER="$(/usr/bin/python3 -c 'import sys;print("%d.%d"%sys.version_info[:2])')"
PYDIR="python$PYVER"
PYSON="${PYVER//./}"   # extension-module suffix: cpython-312 for python 3.12

say(){ echo "==> $*"; }
need(){ command -v "$1" >/dev/null 2>&1 || { echo "$1 is required" >&2; exit 1; }; }
for t in python3 curl tar mksquashfs strip; do need "$t"; done

# ---------------------------------------------------------------- tooling
mkdir -p "$TOOLS/appimagetool" "$TOOLS/ffmpeg"
APPIMAGETOOL="$TOOLS/appimagetool/appimagetool-x86_64.AppImage"
if [ ! -x "$APPIMAGETOOL" ]; then
  say "downloading appimagetool"
  curl -fL --retry 3 -o "$APPIMAGETOOL" \
    "https://github.com/AppImage/AppImageKit/releases/download/continuous/appimagetool-x86_64.AppImage"
  chmod +x "$APPIMAGETOOL"
fi

FFDIR="$TOOLS/ffmpeg/extracted"
if [ ! -x "$FFDIR/ffmpeg" ]; then
  say "downloading static ffmpeg"
  TARBALL="$TOOLS/ffmpeg/ffmpeg-static.tar.xz"
  # johnvansickle builds are the smallest; BtbN's GitHub build is the fallback.
  if ! curl -fL --retry 3 -o "$TARBALL" \
        "https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz"; then
    curl -fL --retry 3 -o "$TARBALL" \
      "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-linux64-gpl.tar.xz"
  fi
  rm -rf "$FFDIR" "$TOOLS/ffmpeg/full"; mkdir -p "$FFDIR" "$TOOLS/ffmpeg/full"
  tar -xf "$TARBALL" -C "$TOOLS/ffmpeg/full"
  mv "$(find "$TOOLS/ffmpeg/full" -type f -name ffmpeg | head -1)" "$FFDIR/ffmpeg"
  mv "$(find "$TOOLS/ffmpeg/full" -type f -name ffprobe | head -1)" "$FFDIR/ffprobe"
  rm -rf "$TOOLS/ffmpeg/full"
  [ -x "$FFDIR/ffmpeg" ] || { echo "ffmpeg extract failed" >&2; exit 1; }
fi

# ---------------------------------------------------------------- staging
say "staging app"
rm -rf "$BUILD"; mkdir -p "$STAGE/usr/lib/$APP" "$STAGE/usr/bin" "$STAGE/usr/share"
cp clip_desk.py desktop_core.py requirements.txt README.md LICENSE "$STAGE/usr/lib/$APP"/
[ -f THIRD-PARTY-NOTICES.md ] && cp THIRD-PARTY-NOTICES.md "$STAGE/usr/lib/$APP"/
cp -r scripts "$STAGE/usr/lib/$APP"/scripts
cp -r assets "$STAGE/usr/lib/$APP"/assets
mkdir -p "$STAGE/usr/lib/$APP/bin"
cp "$FFDIR/ffmpeg" "$FFDIR/ffprobe" "$STAGE/usr/lib/$APP/bin/"
cat > "$STAGE/usr/lib/$APP/bin/yt-dlp" <<'YTDLP'
#!/usr/bin/env bash
# yt-dlp runner: uses the bundled python so PATH never matters.
DIR="$(cd -- "$(dirname -- "$0")" && pwd)"
exec "$DIR/../../../bin/python3" -m yt_dlp "$@"
YTDLP
chmod +x "$STAGE/usr/lib/$APP/bin/yt-dlp"

# python runtime: same relative layout as the host (/usr/bin + /usr/lib/pythonX.Y)
say "bundling python $PYVER"
cp -L "/usr/bin/python$PYVER" "$STAGE/usr/bin/python3"
cp -L "/usr/lib/x86_64-linux-gnu/libpython${PYVER}.so.1.0" "$STAGE/usr/lib/" 2>/dev/null \
  || cp -L "/usr/lib/libpython${PYVER}.so.1.0" "$STAGE/usr/lib/" 2>/dev/null || true
mkdir -p "$STAGE/usr/lib/$PYDIR"
cp -r "/usr/lib/$PYDIR/." "$STAGE/usr/lib/$PYDIR/"
rm -rf "$STAGE/usr/lib/$PYDIR"/{test,idlelib,tkinter,turtledemo,lib2to3,pydoc_data,ensurepip,config-*} \
       "$STAGE/usr/lib/$PYDIR"/__pycache__ 2>/dev/null || true
find "$STAGE/usr/lib/$PYDIR" -name "*.pyc" -delete 2>/dev/null || true
find "$STAGE/usr/lib/$PYDIR" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

# ---------------------------------------------------- glibc (self-contained runtime)
GLIBC_DIR=/usr/lib/x86_64-linux-gnu
LIBDIR="$STAGE/usr/lib"
# Ship the runtime's own glibc so the image runs on ANY distro regardless of the
# host's glibc version. The bundled ld-linux drives the bundled python via a
# wrapper, so programs never mix the host's libc with ours.
for f in ld-linux-x86-64.so.2 libc.so.6 libm.so.6 libnss_systemd.so.2 libnss_files.so.2 libnss_dns.so.2; do
  [ -e "$GLIBC_DIR/$f" ] && cp -L "$GLIBC_DIR/$f" "$LIBDIR/$f"
done
mkdir -p "$LIBDIR/gconv"
cp -a "$GLIBC_DIR/gconv/." "$LIBDIR/gconv/" 2>/dev/null || true
mv "$STAGE/usr/bin/python3" "$STAGE/usr/bin/python3.bin"
cat > "$STAGE/usr/bin/python3" <<'PYWRAP'
#!/usr/bin/env bash
# python launcher: runs the real interpreter through the bundled glibc loader.
DIR="$(cd -- "$(dirname -- "$(readlink -f "$0")")" && pwd)"
BASE="$(cd -- "$DIR/../.." && pwd)"
exec "$BASE/usr/lib/ld-linux-x86-64.so.2" --library-path "$BASE/usr/lib" "$DIR/python3.bin" "$@"
PYWRAP
chmod +x "$STAGE/usr/bin/python3"

# PyGObject: the gi package plus pycairo live in dist-packages, which a relocated
# python finds automatically under its own prefix.
DISTPKGS="/usr/lib/python3/dist-packages"
mkdir -p "$STAGE/usr/lib/python3/dist-packages"
cp -r "$DISTPKGS/gi" "$STAGE/usr/lib/python3/dist-packages/gi"
for cairo_dir in "$DISTPKGS/cairo" "$DISTPKGS/pycairo-$PYVER.egg-info" "$DISTPKGS/cairo-$PYVER.egg-info"; do
  [ -e "$cairo_dir" ] && cp -r "$cairo_dir" "$STAGE/usr/lib/python3/dist-packages/"
done

# pip deps for analysis + rendering
say "installing numpy / faster-whisper / av / opencv (this downloads ~300 MB)"
python3 -m pip install --quiet --target "$STAGE/usr/lib/$APP/site-packages" \
  numpy "faster-whisper>=1.1" "av<17" "opencv-python-headless>=4.9" "yt-dlp"

# ---------------------------------------------------------------- GTK stack
say "bundling GTK 4 and friends"
LIBDIR="$STAGE/usr/lib"
EXCLUDE='^(ld-linux|libc\.so|libm\.so|libpthread|libdl|librt|libresolv|libnss_|libutil|libanl|libBrokenLocale|libSegFault|libpcprofile|libmemusage|linux-vdso)'

# recursive ldd walk: copy every dependency under its SONAME, skip glibc core
declare -A SEEN
bundle_deps(){
  local seed="$1"
  [ -e "$seed" ] || { echo "    seed missing: $seed"; return; }
  while read -r soname path; do
    [ -n "$path" ] || continue
    [[ "$path" == *"/site-packages/"* ]] && continue  # wheel-internal: resolved via $ORIGIN rpath
    [[ "$soname" =~ $EXCLUDE ]] && continue
    [ -n "${SEEN[$soname]:-}" ] && continue
    SEEN[$soname]=1
    cp -L "$path" "$LIBDIR/$soname"
    bundle_deps "$path"
  done < <(ldd "$seed" 2>/dev/null | awk '$2=="=>"&&$3~/^\// {print $1" "$3}')
}
for seed in \
  /usr/lib/x86_64-linux-gnu/libgtk-4.so.1 \
  /usr/lib/x86_64-linux-gnu/libgirepository-1.0.so.1 \
  /usr/lib/x86_64-linux-gnu/libgdk_pixbuf-2.0.so.0 \
  "$STAGE/usr/bin/python3" \
  "$STAGE/usr/lib/python3/dist-packages/gi/_gi.cpython-$PYSON-x86_64-linux-gnu.so" \
  "$STAGE/usr/lib/python3/dist-packages/gi/_gi_cairo.cpython-$PYSON-x86_64-linux-gnu.so" \
  ; do bundle_deps "$seed"; done
# ctranslate2 / av / opencv / onnxruntime ship most of their libs inside the wheel
# ($ORIGIN rpath) but still link system libstdc++ and friends: walk them too.
for so in "$STAGE/usr/lib/$APP/site-packages"/ctranslate2.libs/*.so \
          "$STAGE/usr/lib/$APP/site-packages"/av.libs/*.so \
          "$STAGE/usr/lib/$APP/site-packages"/cv2/*.so \
          "$STAGE/usr/lib/$APP/site-packages"/onnxruntime/capi/*.so; do
  [ -e "$so" ] && bundle_deps "$so"
done

# gdk-pixbuf loaders (image decoding for logos, icons and thumbnails)
if [ -d /usr/lib/x86_64-linux-gnu/gdk-pixbuf-2.0/2.10.0/loaders ]; then
  mkdir -p "$LIBDIR/gdk-pixbuf/loaders"
  cp /usr/lib/x86_64-linux-gnu/gdk-pixbuf-2.0/2.10.0/loaders/*.so "$LIBDIR/gdk-pixbuf/loaders/"
  for so in "$LIBDIR/gdk-pixbuf/loaders/"*.so; do bundle_deps "$so"; done
  QUERY=$(command -v gdk-pixbuf-query-loaders || echo /usr/lib/x86_64-linux-gnu/gdk-pixbuf-2.0/gdk-pixbuf-query-loaders)
  if [ -x "$(echo $QUERY | head -1)" ]; then
    "$QUERY" "$LIBDIR/gdk-pixbuf/loaders/"*.so \
      | sed "s|$LIBDIR/gdk-pixbuf/loaders/|@APPDIR@/usr/lib/gdk-pixbuf/loaders/|g" \
      > "$LIBDIR/gdk-pixbuf/loaders.cache"
  fi
fi

# input-method modules so foreign keyboards keep working
if [ -d /usr/lib/x86_64-linux-gnu/gtk-4.0/4.0.0/immodules ]; then
  mkdir -p "$LIBDIR/gtk-4.0/4.0.0/immodules"
  cp /usr/lib/x86_64-linux-gnu/gtk-4.0/4.0.0/immodules/*.so "$LIBDIR/gtk-4.0/4.0.0/immodules/" 2>/dev/null || true
  for so in "$LIBDIR/gtk-4.0/4.0.0/immodules/"*.so; do bundle_deps "$so"; done
fi

# GObject introspection typelibs: the union Gtk-4 pulls in
TYPOUT="$LIBDIR/girepository-1.0"; mkdir -p "$TYPOUT"
for tl in Gtk-4.0 Gdk-4.0 Gsk-4.0 Graphene-1.0 Gio-2.0 GioUnix-2.0 GLib-2.0 GModule-2.0 \
          GObject-2.0 Pango-1.0 PangoCairo-1.0 PangoFT2-1.0 HarfBuzz-0.0 cairo-1.0 \
          GdkPixbuf-2.0 fontconfig-2.0 freetype2-2.0; do
  src="/usr/lib/x86_64-linux-gnu/girepository-1.0/$tl.typelib"
  [ -e "$src" ] && cp "$src" "$TYPOUT/"
done

# glib settings schemas (GTK reads its settings through GSettings)
mkdir -p "$STAGE/usr/share/glib-2.0/schemas"
cp -r /usr/share/glib-2.0/schemas/. "$STAGE/usr/share/glib-2.0/schemas/" 2>/dev/null || true
[ -x /usr/bin/glib-compile-schemas ] && glib-compile-schemas --strict "$STAGE/usr/share/glib-2.0/schemas" >/dev/null 2>&1 || true

# ---------------------------------------------------------------- metadata
say "adding launcher, desktop entry, icons"
cat > "$STAGE/usr/bin/$APP" <<LAUNCH
#!/usr/bin/env bash
# Hand off to the AppRun environment when installed outside an AppImage.
APP_DIR="\$(cd -- "\$(dirname -- "\$(readlink -f "\$0")")/.." && pwd)/lib/$APP"
export CLIP_DESK_HOME="\$APP_DIR" CLIP_DESK_PYTHON="\${CLIP_DESK_PYTHON:-/usr/bin/python3}"
exec "\$CLIP_DESK_PYTHON" "\$APP_DIR/clip_desk.py" "\$@"
LAUNCH
chmod +x "$STAGE/usr/bin/$APP"

cp assets/project-berry.desktop "$STAGE/$APP.desktop"
mkdir -p "$STAGE/usr/share/applications" "$STAGE/usr/share/metainfo"
cp "$STAGE/$APP.desktop" "$STAGE/usr/share/applications/$APP.desktop"
for d in assets/icons/*/apps; do
  size="$(basename "$(dirname "$d")")"
  mkdir -p "$STAGE/usr/share/icons/hicolor/$size/apps"
  cp "$d/$APP.png" "$STAGE/usr/share/icons/hicolor/$size/apps/"
done
cat > "$STAGE/usr/share/metainfo/$APPID.appdata.xml" <<XML
<?xml version="1.0" encoding="UTF-8"?>
<component type="desktop-application">
  <id>$APPID</id>
  <name>Project Berry</name>
  <summary>Find the moment. Make the reel.</summary>
  <metadata_license>MIT</metadata_license>
  <project_license>MIT</project_license>
  <developer_name>Strawhats Studios</developer_name>
  <url type="homepage">https://go.strawhats-studios.xyz</url>
  <url type="bugtracker">https://github.com/abirvai001</url>
  <description>
    <p>A local desktop app that analyzes your own gameplay footage, ranks its strongest
    moments and renders vertical 1080x1920 reels with burned-in subtitles and licensed
    music. Everything runs on your computer: no account, no upload, no telemetry.</p>
  </description>
  <launchable type="desktop-id">$APP.desktop</launchable>
  <releases><release version="$VERSION" date="$(date +%F)"/></releases>
  <content_rating type="oars-1.1"/>
</component>
XML
cp assets/icons/256x256/apps/$APP.png "$STAGE/$APP.png"
cp assets/app-icon.png "$STAGE/.DirIcon"

cat > "$STAGE/AppRun" <<'APPRUN'
#!/usr/bin/env bash
# Project Berry AppRun — wires the bundled runtime together and launches the app.
set -u
# Find the bundle root from $0 first. $APPDIR is only trusted when it actually
# contains this app (an outer AppImage host can export its own APPDIR).
SELF="$(readlink -f "$0")"
APPDIR="$(dirname "$SELF")"
if [ ! -e "$APPDIR/usr/lib/project-berry/clip_desk.py" ]; then
  if [ -n "${APPDIR:-}" ] && [ -e "$APPDIR/usr/lib/project-berry/clip_desk.py" ]; then
    : # the AppImage runtime gave us the mount point; keep it
  else
    APPDIR="$(CDPATH= cd -- "$APPDIR" && pwd)"
  fi
fi
export APPDIR
APP="$APPDIR/usr/lib/project-berry"

export LD_LIBRARY_PATH="$APPDIR/usr/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export GTK_PATH="$APPDIR/usr/lib"
export GI_TYPELIB_PATH="$APPDIR/usr/lib/girepository-1.0"
if [ -z "${XDG_DATA_DIRS:-}" ]; then
  export XDG_DATA_DIRS="$APPDIR/usr/share:/usr/local/share:/usr/share"
else
  export XDG_DATA_DIRS="$APPDIR/usr/share:$XDG_DATA_DIRS"
fi
export PYTHONPATH="$APP/site-packages${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONUTF8=1 PYTHONIOENCODING=utf-8 PYTHONPYCACHEPREFIX="${HOME:-/tmp}/.cache/project-berry/pycache"
mkdir -p "$PYTHONPYCACHEPREFIX"
# gdk-pixbuf loader cache carries an @APPDIR@ placeholder: rewrite it per mount point.
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/project-berry"
mkdir -p "$CACHE"
if [ -f "$APPDIR/usr/lib/gdk-pixbuf/loaders.cache" ]; then
  sed "s|@APPDIR@|$APPDIR|g" "$APPDIR/usr/lib/gdk-pixbuf/loaders.cache" > "$CACHE/pixbuf.loaders"
  export GDK_PIXBUF_MODULE_FILE="$CACHE/pixbuf.loaders"
fi
# Bundled Inter font: let fontconfig see the app's font dir next to the system one.
FC="$CACHE/fonts.conf"
{
  echo '<?xml version="1.0"?>'
  echo '<fontconfig>'
  echo '  <include ignore_missing="yes">/etc/fonts/fonts.conf</include>'
  echo "  <dir>$APPDIR/usr/lib/project-berry/assets/fonts</dir>"
  echo '</fontconfig>'
} > "$FC"
export FONTCONFIG_FILE="$FC"
export CLIP_DESK_HOME="$APP"
export CLIP_DESK_PYTHON="$APPDIR/usr/bin/python3"
export CLIP_DESK_OUTPUT="${CLIP_DESK_OUTPUT:-${HOME:-/tmp}/Project Berry}"
exec "$APPDIR/usr/bin/python3" "$APP/clip_desk.py" "$@"
APPRUN
chmod +x "$STAGE/AppRun"

say "smoke test from staging"
CLIP_DESK_UI_SMOKE=1 timeout 8 "$STAGE/AppRun" 2>&1 | head -20 || true

say "packing AppImage"
mkdir -p "$ROOT/dist"
rm -f "$OUT"
ARCH=x86_64 "$APPIMAGETOOL" --appimage-extract-and-run "$STAGE" "$OUT"
chmod +x "$OUT"
say "done: $OUT ($(du -h "$OUT" | cut -f1))"
