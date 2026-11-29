#!/usr/bin/env python3
"""Free background music for Project Berry.

Searches openly licensed audio on Wikimedia Commons and ccMixter, downloads a
track into a local library and writes its license record next to it, so every
reel carries proof of where the music came from and the attribution line the
creator asked for.

No API key, no account, no cloud upload: the catalogs are public and the
library stays on this computer.

Licenses
    Safe    CC0 / public domain / CC BY        free to use, credit the artist
    Caution CC BY-SA                           credit + the reel must be share-alike
    Blocked CC BY-NC, CC BY-ND, CC BY-NC-ND    no monetised clipping, or no edits
    Blocked all rights reserved                not licensed for reuse

Clipping campaigns are paid work and reels are cut, looped and captioned, so
the default search hides blocked licenses instead of quietly offering them.

Usage
    python3 scripts/music.py search "lofi hip hop" --limit 8
    python3 scripts/music.py search "dark ambient" --allow-share-alike
    python3 scripts/music.py fetch "commons:File:Lofi music 001.wav" --out music
    python3 scripts/music.py fetch ccmixter:65028
    python3 scripts/music.py list --plain
    python3 scripts/music.py mix clip.mp4 music/<track>/track.mp3 --level 0.12
    python3 scripts/music.py credits

Every command prints JSON on stdout; --plain prints a readable table instead.
"""
import argparse
import hashlib
import http.client
import json
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# ccMixter echoes the whole JSON payload into a legacy X-JSON response header.
# Past ~64 KB of results Python refuses the header line before reading the body.
http.client._MAXLINE = max(http.client._MAXLINE, 1 << 22)

ROOT = Path(__file__).resolve().parent.parent
LIBRARY = ROOT / "music"
UA = "ProjectBerry/1.0 (local desktop clip tool; +https://go.strawhats-studios.xyz)"
TIMEOUT = 30
SOURCES = ("commons", "ccmixter")
MAX_BYTES = 80 * 1024 * 1024

# License tokens ranked by how freely a monetised, edited reel may use the track.
SAFE = {
    "cc0": "CC0 1.0 — public domain dedication, no credit needed",
    "public domain": "Public domain — no credit needed",
    "pd": "Public domain — no credit needed",
    "by": "CC BY — free to use, credit the artist",
    "cc by": "CC BY — free to use, credit the artist",
}
CAUTION = {
    "by-sa": "CC BY-SA — credit the artist and license your reel share-alike",
    "cc by-sa": "CC BY-SA — credit the artist and license your reel share-alike",
}
BLOCKED = {
    "by-nc": "CC BY-NC — no commercial use, so not for paid campaigns",
    "by-nd": "CC BY-ND — no edits, so not for reels",
    "by-nc-sa": "CC BY-NC-SA — no commercial use",
    "by-nc-nd": "CC BY-NC-ND — no commercial use, no edits",
    "fair use": "Fair use — not a reuse license",
}


def strip_html(value):
    """Commons returns credits as HTML fragments; keep the visible text."""
    text = re.sub(r"<[^>]+>", "", str(value or ""))
    return re.sub(r"\s+", " ", text).strip()


def classify(*names):
    """Map a license name/URL onto safe, caution or blocked."""
    blob = " ".join(str(n or "") for n in names).lower().replace("_", "-")
    blob = blob.replace("creativecommons.org/licenses/", " ").replace("creativecommons.org/publicdomain/", " ")
    if "publicdomain/zero" in blob or "public domain zero" in blob:
        return "safe", "cc0", SAFE["cc0"]
    for token, note in BLOCKED.items():
        if token in blob:
            tier = "blocked"
            return tier, token, note
    for token, note in CAUTION.items():
        if token in blob:
            return "caution", token, note
    if "publicdomain/mark" in blob or "public domain" in blob or re.search(r"\bpd\b", blob):
        return "safe", "pd", SAFE["pd"]
    for token, note in SAFE.items():
        if re.search(rf"\b{re.escape(token)}\b", blob):
            return "safe", token, note
    return "blocked", "unknown", "License unclear — verify on the source page before use"


def attribution(title, artist, license_name, license_url, page):
    """The line to paste into a caption or the reel description."""
    who = artist or "Unknown artist"
    lic = license_name or "See source"
    line = f'Music: "{title}" by {who} ({lic}'
    if license_url:
        line += f" — {license_url}"
    line += ")"
    if page:
        line += f" {page}"
    return line


def http_json(url, tries=3):
    """GET JSON with a browser-ish UA; both catalogs reject bare urllib."""
    last = None
    for attempt in range(tries):
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except (urllib.error.URLError, json.JSONDecodeError, TimeoutError) as exc:
            last = exc
            if attempt + 1 < tries:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"catalog request failed: {url}\n{last}")


def search_commons(query, limit, allow_caution):
    """Wikimedia Commons: clean per-file license metadata, keyless API."""
    params = {
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f"filetype:audio {query}", "gsrnamespace": "6", "gsrlimit": str(min(50, limit * 3)),
        "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata",
        "iiextmetadatafilter": "LicenseShortName|LicenseUrl|Artist|Credit|UsageTerms|Duration",
    }
    data = http_json("https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode(params))
    out = []
    for page in (data.get("query", {}).get("pages") or {}).values():
        info = (page.get("imageinfo") or [{}])[0]
        mime = info.get("mime") or ""
        if not mime.startswith("audio/") and mime != "application/ogg":
            continue
        if (info.get("size") or 0) > MAX_BYTES:
            continue
        meta = info.get("extmetadata") or {}
        pick = lambda key: strip_html((meta.get(key) or {}).get("value"))
        license_name, license_url = pick("LicenseShortName"), pick("LicenseUrl")
        tier, code, note = classify(license_name, license_url, pick("UsageTerms"))
        if tier == "blocked" or (tier == "caution" and not allow_caution):
            continue
        artist = pick("Artist") or pick("Credit")
        title = clean_title(re.sub(r"^File:", "", page["title"]), artist)
        url = (info.get("url") or "").split("?")[0]
        if not url:
            continue
        page_url = "https://commons.wikimedia.org/wiki/" + urllib.parse.quote(page["title"].replace(" ", "_"))
        out.append({
            "id": "commons:" + page["title"], "source": "commons", "title": title, "artist": artist,
            "license": license_name or code, "license_url": license_url, "tier": tier, "note": note,
            "url": url, "page": page_url, "mime": mime, "size": info.get("size") or 0,
            "duration": round(float(info.get("duration") or 0), 1),
            "attribution": attribution(title, artist, license_name, license_url, page_url),
        })
    return out


def parse_ccmixter(records, allow_caution):
    """Turn ccMixter records into track dicts; shared by search and by-id lookup."""
    out = []
    for rec in records or []:
        license_name, license_url = rec.get("license_name"), rec.get("license_url")
        tier, code, note = classify(license_name, license_url)
        if tier == "blocked" or (tier == "caution" and not allow_caution):
            continue
        # Stems and samples sit beside the full mix in the same record; the
        # biggest non-sample mp3 is the track itself.
        best = None
        for f in rec.get("files") or []:
            name = (f.get("file_name") or "").lower()
            kind = ((f.get("file_nicname") or "") + " " + ((f.get("file_format_info") or {}).get("mime_type") or "")).lower()
            if not name.endswith((".mp3", ".ogg", ".flac", ".m4a")):
                continue
            if any(word in kind for word in ("sample", "stem", "pella", "preview", "loop")):
                continue
            size = int(f.get("file_rawsize") or 0)
            if best is None or size > best[0]:
                best = (size, f)
        if not best:
            continue
        size, f = best
        if size > MAX_BYTES:
            continue
        artist = rec.get("user_real_name") or rec.get("user_name") or ""
        title = clean_title(rec.get("upload_name") or f.get("file_name", ""), artist)
        url = f.get("download_url") or ""
        if not url:
            continue
        page = rec.get("file_page_url") or ""
        out.append({
            "id": "ccmixter:%s" % rec.get("upload_id"), "source": "ccmixter", "title": strip_html(title),
            "artist": strip_html(artist), "license": license_name or code, "license_url": license_url,
            "tier": tier, "note": note, "url": url, "page": page,
            "mime": "audio/mpeg", "size": size,
            "duration": _mmss_to_seconds((f.get("file_format_info") or {}).get("ps")),
            "attribution": attribution(strip_html(title), strip_html(artist), license_name, license_url, page),
        })
    return out


def search_ccmixter(query, limit, allow_caution):
    """ccMixter: remix culture hub; lic=open asks only for openness."""
    params = {"f": "json", "limit": str(min(50, limit * 3)), "search": query, "lic": "open"}
    data = http_json("https://ccmixter.org/api/query?" + urllib.parse.urlencode(params))
    if isinstance(data, dict):
        data = [data]
    return parse_ccmixter(data, allow_caution)


def _mmss_to_seconds(value):
    """ccMixter reports length as '2:51'."""
    try:
        parts = [float(p) for p in str(value or "").split(":")]
    except ValueError:
        return 0.0
    seconds = 0.0
    for part in parts:
        seconds = seconds * 60 + part
    return round(seconds, 1)


def search(query, limit, sources, allow_caution):
    tracks, errors = [], []
    for name in sources:
        try:
            tracks += (search_commons if name == "commons" else search_ccmixter)(query, limit, allow_caution)
        except RuntimeError as exc:
            errors.append(str(exc))  # one dead catalog should not sink the search
    order = {"safe": 0, "caution": 1, "blocked": 2}
    tracks.sort(key=lambda t: (order.get(t["tier"], 3), -t["duration"], -(t["size"] or 0)))
    return tracks[:limit], errors


def clean_title(title, artist=""):
    """Trim upload litter from catalog names: extension, "by <artist>", licence noise.

    Commons and ccMixter names carry the uploader's bookkeeping
    ("Kevin MacLeod - X (cc-by) (incompetech)"); the credit lives in the
    attribution line, so the display title drops it.
    """
    title = re.sub(r"\.(mp3|ogg|oga|wav|flac|opus|m4a)$", "", str(title or ""), flags=re.I)
    title = re.sub(r"\s*[\(\[][^)\]]*(cc[- ]?by|incompetech|creative commons|no copyright|royalty[- ]free)[^)\]]*[\)\]]", "", title, flags=re.I)
    if artist:
        title = re.sub(rf"^\s*{re.escape(artist)}\s*[-—–]\s*", "", title, flags=re.I)
        title = re.sub(rf"\s+by\s+{re.escape(artist)}$", "", title, flags=re.I)
    return re.sub(r"\s{2,}", " ", title).strip(" -—–") or str(title or "Untitled")


def slugify(text):
    """Filesystem-safe folder name for one track."""
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", text.lower())).strip("-")[:40] or "track"


def find_track(track_id, tracks_hint=None):
    """Re-resolve a search hit by id so fetch needs only the id string."""
    source, _, rest = track_id.partition(":")
    if source == "commons":
        query = re.sub(r"\.\w+$", "", rest.replace("File:", ""))
        hits, _ = search(query, 30, ("commons",), True)
        for h in hits:
            if h["id"].lower() == track_id.lower():
                return h
    elif source == "ccmixter":
        rec = http_json(f"https://ccmixter.org/api/query?f=json&ids={urllib.parse.quote(rest)}")
        # A by-id record keeps every licence; fetch re-checks it before saving.
        for item in parse_ccmixter(rec if isinstance(rec, list) else [rec], True):
            if item["id"] == track_id:
                return item
    if tracks_hint:
        for h in tracks_hint:
            if h["id"] == track_id:
                return h
    raise RuntimeError(f"Track not found: {track_id}")


def _binary(name):
    """Resolve ffmpeg/ffprobe like the rest of the project: a bundled bin/ copy wins."""
    exe = f"{name}.exe" if sys.platform == "win32" else name
    local = ROOT / "bin" / exe
    if local.exists():
        return str(local)
    found = shutil.which(exe) or shutil.which(name)
    if not found:
        raise RuntimeError(f"{name} not found. Install ffmpeg or place it in {ROOT / 'bin'}.")
    return found


def probe(path):
    """Duration and audio stream check; {} when ffprobe is unavailable."""
    try:
        exe = _binary("ffprobe")
    except RuntimeError:
        return {}
    cmd = [exe, "-v", "error", "-show_entries", "format=duration,format_name:stream=codec_type",
           "-of", "json", str(path)]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        data = json.loads(done.stdout or "{}")
    except (subprocess.SubprocessError, json.JSONDecodeError):
        return {}
    has_audio = any(s.get("codec_type") == "audio" for s in data.get("streams") or [])
    try:
        duration = round(float((data.get("format") or {}).get("duration") or 0), 1)
    except (TypeError, ValueError):
        duration = 0.0
    return {"duration": duration, "has_audio": has_audio}


def download(url, dest, expect_bytes=0, referer=""):
    """Stream the track to disk, resuming a partial file on retry.

    Slow catalog servers drop connections mid-file, so the bytes already
    received are kept in a .part file and the next attempt asks for the rest
    with a Range request instead of starting over.

    ccMixter answers 403 unless the request looks like it came from its own
    file page, so the referer is passed through when we know the page.
    """
    part = dest.with_suffix(dest.suffix + ".part")
    if part.exists() and expect_bytes and part.stat().st_size == expect_bytes:
        part.replace(dest)
        return dest
    headers = {"User-Agent": UA, "Accept-Encoding": "identity"}
    if referer:
        headers["Referer"] = referer
    last_error = ""
    for attempt in range(3):
        have = part.stat().st_size if part.exists() else 0
        if expect_bytes and have and have >= expect_bytes:
            part.replace(dest)
            return dest
        attempt_headers = dict(headers)
        if have:
            attempt_headers["Range"] = f"bytes={have}-"
        req = urllib.request.Request(url, headers=attempt_headers)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as src:
                # A server that ignores Range sends 200 and the whole file.
                mode = "ab" if have and src.status == 206 else "wb"
                with open(part, mode) as out:
                    shutil.copyfileobj(src, out, 1024 * 256)
        except urllib.error.HTTPError as exc:
            if exc.code == 416 and expect_bytes and part.exists() and part.stat().st_size >= expect_bytes:
                part.replace(dest)
                return dest
            if exc.code in (403, 404):
                part.unlink(missing_ok=True)
                raise RuntimeError(
                    f"Catalog refused the download (HTTP {exc.code}). The file may have moved; "
                    f"open the source page and download it manually: {referer or url}"
                ) from exc
            last_error = f"HTTP {exc.code}"
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = str(exc)
        size = part.stat().st_size if part.exists() else 0
        if expect_bytes:
            if size == expect_bytes or (size and abs(size - expect_bytes) <= max(4096, expect_bytes * 0.02)):
                part.replace(dest)
                return dest
            last_error = f"got {size} of {expect_bytes} bytes ({last_error})"
        elif size:
            part.replace(dest)
            return dest
        if attempt < 2:
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(
        f"Download incomplete after 3 attempts: {last_error}. "
        f"Rerun the same fetch to resume, or download it from {referer or url}"
    )


def fetch(track, outdir=LIBRARY):
    """Download one track plus its license record; returns the library entry."""
    tier, code, note = classify(track.get("license"), track.get("license_url"))
    if tier == "blocked":
        raise RuntimeError(f"{track.get('license')}: {note}")
    ext = Path(urllib.parse.urlparse(track["url"]).path).suffix.lower() or ".mp3"
    if ext not in {".mp3", ".ogg", ".oga", ".wav", ".flac", ".m4a", ".opus"}:
        ext = ".mp3"
    directory = Path(outdir) / f"{slugify(track['title'])}-{hashlib.sha1(track['id'].encode()).hexdigest()[:8]}"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"track{ext}"
    if not target.exists() or target.stat().st_size == 0:
        download(track["url"], target, int(track.get("size") or 0), track.get("page") or "")
    info = probe(target)
    if info and not info.get("has_audio"):
        raise RuntimeError("Downloaded file has no audio stream — the catalog entry is broken.")
    entry = {
        "id": track["id"], "title": track["title"], "artist": track["artist"],
        "license": track["license"], "license_url": track.get("license_url") or "",
        "page": track.get("page") or "", "source": track.get("source") or "",
        "tier": tier, "note": note, "attribution": track.get("attribution")
        or attribution(track["title"], track.get("artist"), track.get("license"), track.get("license_url"), track.get("page")),
        "file": str(target), "duration": info.get("duration") or track.get("duration") or 0,
        "bytes": target.stat().st_size, "fetched": time.strftime("%Y-%m-%d"),
    }
    (directory / "license.json").write_text(json.dumps(entry, ensure_ascii=False, indent=1), encoding="utf-8")
    (directory / "CREDITS.txt").write_text(
        entry["attribution"] + "\n\n"
        f"License:  {entry['license']} {entry['license_url']}\n"
        f"Source:   {entry['page']}\n"
        f"Terms:    {entry['note']}\n"
        f"File:     {target.name} (downloaded {entry['fetched']})\n\n"
        "Keep this file with the reel. Verify the license on the source page before publishing.\n",
        encoding="utf-8")
    return entry


def library(outdir=LIBRARY):
    """Every track already downloaded, newest first."""
    entries = []
    root = Path(outdir)
    if not root.exists():
        return entries
    for folder in sorted(root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        record = folder / "license.json"
        if not record.is_file():
            continue
        try:
            entry = json.loads(record.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        entry["exists"] = Path(entry.get("file", "")).is_file()
        entries.append(entry)
    return entries


def merge_credits(outdir=LIBRARY):
    """One CREDITS.txt for the whole library, built from the per-track records."""
    root = Path(outdir)
    rows = [e["attribution"] for e in library(root) if e.get("exists") and e.get("attribution")]
    text = ("Background music credits — Project Berry\n"
            "Paste the line for the track you used into the post or reel description.\n\n")
    text += "\n".join(rows) if rows else "No tracks yet. Search the free music library first."
    root.mkdir(parents=True, exist_ok=True)
    (root / "CREDITS.txt").write_text(text + "\n", encoding="utf-8")
    return text


def credit_line(path, outdir=LIBRARY):
    """Attribution for a chosen file: its library record, else nothing.

    A file outside the library has no verified license, so the app asks the
    user to confirm rights instead of inventing a credit.
    """
    if not path:
        return ""
    try:
        folder = Path(path).resolve().parent
    except OSError:
        return ""
    roots = [Path(outdir).resolve(), LIBRARY.resolve()]
    if not any(folder == r or r in folder.parents for r in roots):
        return ""
    record = folder / "license.json"
    if not record.is_file():
        return ""
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    return data.get("attribution", "")


def has_audio(path):
    """True when the clip carries an audio stream ffmpeg can mix against."""
    try:
        exe = _binary("ffprobe")
        done = subprocess.run([exe, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                               "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=60)
    except (subprocess.SubprocessError, OSError):
        return True  # unknown: let the mix decide and report its own error
    return bool((done.stdout or "").strip())


def mix_file(clip, track, level=0.12, duck=True):
    """Lay a track under a clip's own audio, in place.

    duck=True keeps speech on top: the music drops whenever the source has
    sound, which is what makes a clip readable on a phone speaker. A silent
    clip gets the music as its only audio track instead of failing.
    """
    clip, track = Path(clip), Path(track)
    if not track.is_file():
        raise RuntimeError(f"Music file missing: {track}")
    exe = _binary("ffmpeg")
    tmp = clip.with_name(clip.stem + ".mix-tmp" + clip.suffix)
    level = max(0.0, min(1.0, float(level)))
    if not has_audio(clip):
        graph = f"[1:a]volume=1.0,alimiter=limit=0.95[a]"
    elif duck:
        # sidechaincompress needs the clip split: one copy is the key input.
        graph = (f"[0:a]asplit=2[voice][key];[1:a]volume={level}[m];"
                 f"[m][key]sidechaincompress=threshold=0.05:ratio=8:attack=8:release=350[ducked];"
                 f"[voice][ducked]amix=inputs=2:duration=first:dropout_transition=0,alimiter=limit=0.95[a]")
    else:
        graph = (f"[1:a]volume={level}[m];"
                 f"[0:a][m]amix=inputs=2:duration=first:dropout_transition=2,alimiter=limit=0.95[a]")
    cmd = [exe, "-y", "-v", "error", "-i", str(clip), "-stream_loop", "-1", "-i", str(track),
           "-filter_complex", graph, "-map", "0:v", "-map", "[a]", "-c:v", "copy",
           "-c:a", "aac", "-b:a", "160k", "-shortest", str(tmp)]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        if done.returncode:
            raise RuntimeError(f"Music mix failed: {(done.stderr or '')[-800:]}")
        tmp.replace(clip)
    finally:
        tmp.unlink(missing_ok=True)
    return clip


def plain(tracks):
    if not tracks:
        print("No openly licensed tracks matched.")
        return
    for i, t in enumerate(tracks, 1):
        mins = f"{int(t['duration']) // 60}:{int(t['duration']) % 60:02d}" if t["duration"] else "?:??"
        flag = "CAUTION" if t["tier"] == "caution" else "ok"
        print(f"{i:2}. {t['title'][:58]:58} {mins:>6}  {t['license']:<12} [{flag}] {t['artist'][:26]}")
        print(f"    {t['attribution'][:150]}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Free, openly licensed background music for reels.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_search = sub.add_parser("search", help="find openly licensed tracks")
    p_search.add_argument("query")
    p_search.add_argument("--limit", type=int, default=8)
    p_search.add_argument("--source", default="all", choices=("all", *SOURCES))
    p_search.add_argument("--allow-share-alike", action="store_true", help="also show CC BY-SA tracks")
    p_search.add_argument("--plain", action="store_true")

    p_fetch = sub.add_parser("fetch", help="download a track from a search hit")
    p_fetch.add_argument("track_id")
    p_fetch.add_argument("--out", default=str(LIBRARY))

    p_list = sub.add_parser("list", help="show the local music library")
    p_list.add_argument("--plain", action="store_true")

    p_mix = sub.add_parser("mix", help="lay a library track under a rendered clip")
    p_mix.add_argument("clip")
    p_mix.add_argument("track")
    p_mix.add_argument("--level", type=float, default=0.12, help="music volume, 0 to 1 (default 0.12)")
    p_mix.add_argument("--no-duck", action="store_true", help="keep the music flat instead of ducking under speech")

    p_credits = sub.add_parser("credits", help="rebuild the library CREDITS.txt")

    args = parser.parse_args(argv)
    try:
        if args.command == "search":
            sources = SOURCES if args.source == "all" else (args.source,)
            tracks, errors = search(args.query, args.limit, sources, args.allow_share_alike)
            if args.plain:
                plain(tracks)
                for err in errors:
                    print(f"\n! {err}", file=sys.stderr)
            else:
                print(json.dumps({"tracks": tracks, "errors": errors}, ensure_ascii=False, indent=1))
            return 0
        if args.command == "fetch":
            entry = fetch(find_track(args.track_id), args.out)
            merge_credits(args.out)
            print(json.dumps(entry, ensure_ascii=False, indent=1))
            return 0
        if args.command == "list":
            entries = library()
            if args.plain:
                plain([{**e, "tier": e.get("tier", "safe"), "duration": e.get("duration", 0),
                        "attribution": e.get("attribution", "")} for e in entries if e.get("exists")])
            else:
                print(json.dumps({"tracks": entries}, ensure_ascii=False, indent=1))
            return 0
        if args.command == "mix":
            out = mix_file(args.clip, args.track, args.level, not args.no_duck)
            print(json.dumps({"mixed": str(out), "level": args.level, "ducked": not args.no_duck}, indent=1))
            return 0
        if args.command == "credits":
            print(merge_credits())
            return 0
    except RuntimeError as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
