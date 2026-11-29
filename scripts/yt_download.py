"""Download a YouTube video locally at full (or capped) resolution for editing.

usage: python scripts/yt_download.py "https://www.youtube.com/watch?v=..." [--max-height 1080]

Uses the repository's yt-dlp (Python API) and ffmpeg for stream merging. Saves
jobs/downloads/<video id>/<id>.mp4 plus download.json (title, channel, real
resolution) so the desk app can pick the file up. Only download videos you own
or are licensed to use, and credit the creator.
"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common import JOBS, ffprobe, save_json, tool  # noqa: E402
from desktop_core import normalize_youtube_url, youtube_video_id  # noqa: E402

_last = [0.0]


def _size(n):
    if not n:
        return "?"
    n = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024:
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}PiB"


def progress_hook(d):
    """Print compact one-line progress the GTK app can show live (throttled)."""
    status = d.get("status")
    if status == "downloading":
        if time.time() - _last[0] < 0.5:
            return
        _last[0] = time.time()
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        done = d.get("downloaded_bytes")
        pct = f"{100.0 * done / total:.1f}%" if total and done else "?%"
        speed = d.get("speed")
        eta = d.get("eta")
        eta_s = f"{int(eta) // 60:02d}:{int(eta) % 60:02d}" if eta else "?"
        print(f"download:PROGRESS {pct} of {_size(total)} at "
              f"{_size(speed) + '/s' if speed else '?'} ETA {eta_s}", flush=True)
    elif status == "finished":
        _last[0] = 0.0
        print("download:PROGRESS stream downloaded, merging into MP4…", flush=True)


def main():
    ap = argparse.ArgumentParser(description="Download a YouTube video locally at full or capped resolution.")
    ap.add_argument("url", help="YouTube video URL (watch, youtu.be, shorts or live)")
    ap.add_argument("--max-height", type=int, default=None,
                    help="cap the video height in pixels, e.g. 1080 (default: best available resolution)")
    opts = ap.parse_args()
    if opts.max_height is not None and not 144 <= opts.max_height <= 4320:
        sys.exit("--max-height must be between 144 and 4320.")

    video_id = youtube_video_id(opts.url)
    url = normalize_youtube_url(opts.url)
    if not (video_id and url):
        sys.exit("Not a recognized YouTube video URL. Use a watch, youtu.be, shorts or live link.")
    tool("ffmpeg")  # merging separate video/audio streams requires it; fail early

    out_dir = JOBS / "downloads" / video_id
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{video_id}.mp4"
    meta_path = out_dir / "download.json"

    prior = None
    if meta_path.exists():
        try:
            prior = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            prior = None
    reuse = bool(prior and prior.get("file") == str(target) and target.exists()
                 and prior.get("max_height", None) == opts.max_height)

    info = {}
    if reuse:
        info = dict(prior)
        print("Already downloaded at this quality, reusing the local file.", flush=True)
    else:
        prior_file = (prior or {}).get("file")
        if prior_file and Path(prior_file).exists() and (prior or {}).get("max_height") != opts.max_height:
            for old in out_dir.glob(f"{video_id}.*"):  # quality changed: start clean
                if old.is_file() and old.suffix != ".json":
                    old.unlink()

        import yt_dlp

        ydl_opts = {
            "quiet": True, "no_warnings": True, "noplaylist": True, "noprogress": True,
            "outtmpl": str(out_dir / "%(id)s.%(ext)s"),
            "merge_output_format": "mp4",
            "progress_hooks": [progress_hook],
        }
        if opts.max_height:
            ydl_opts["format"] = f"bv*[height<={opts.max_height}]+ba/b[height<={opts.max_height}]"
        else:
            ydl_opts["format_sort"] = ["res", "vext:mp4", "aext:m4a"]  # best resolution, prefer MP4

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                meta = ydl.extract_info(url, download=False) or {}
                if meta.get("live_status") == "is_upcoming" or meta.get("is_upcoming"):
                    sys.exit("That video has not premiered yet. Try again once it is live.")
                if meta.get("is_live") or meta.get("live_status") == "is_live":
                    sys.exit("That URL is a live stream in progress. Wait for the VOD or clip a local recording instead.")
                info = {"id": video_id, "url": url, "title": meta.get("title") or "",
                        "channel": meta.get("channel") or meta.get("uploader") or "",
                        "duration": meta.get("duration"), "license": meta.get("license") or "",
                        "max_height": opts.max_height}
                save_json(meta_path, info)
                ydl.download([url])
        except yt_dlp.utils.DownloadError as e:
            sys.exit(f"yt-dlp failed: {e}")

    if not target.exists():
        candidates = [p for p in out_dir.glob(f"{video_id}*.mp4") if p.is_file()]
        if not candidates:
            sys.exit(f"Download finished but no MP4 was found in {out_dir}.")
        target = max(candidates, key=lambda p: p.stat().st_size)

    streams = (ffprobe(str(target)) or {}).get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    info.update({"file": str(target), "width": video.get("width"), "height": video.get("height"),
                 "size_bytes": target.stat().st_size})
    save_json(meta_path, info)

    cap = f" (capped at {opts.max_height}p)" if opts.max_height else ""
    print(f"Downloaded: {info.get('title') or video_id}")
    print(f"Channel: {info.get('channel') or 'unknown, verify credit before use'}")
    print(f"Resolution: {info.get('width') or '?'}x{info.get('height') or '?'}{cap}  ·  {target.stat().st_size / 1_000_000:.1f} MB")
    print(f"FILE: {target}")
    print("Rights: edit or post this footage only if you own it or are licensed to; credit the creator.")


if __name__ == "__main__":
    main()
