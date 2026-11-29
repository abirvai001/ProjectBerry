"""Shared helpers: paths, tool lookup, yt-dlp and ffmpeg wrappers."""
import hashlib, json, os, re, shutil, subprocess, sys
from pathlib import Path

ROOT = Path(os.environ.get("CLIP_DESK_HOME", Path.cwd()))

if sys.platform == "win32":
    # Windows consoles default to a legacy code page; keep output UTF-8 safe.
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def _default_jobs():
    """Rendered reels live in the home directory, not inside the app folder.

    CLIP_DESK_OUTPUT overrides the folder, and CLIP_DESK_JOBS wins outright for a custom
    layout. Keeping the default in $HOME means clips survive a reinstall or a moved repo.
    """
    explicit = os.environ.get("CLIP_DESK_JOBS")
    if explicit:
        return Path(explicit).expanduser()
    home = os.environ.get("CLIP_DESK_OUTPUT")
    base = Path(home).expanduser() if home else Path.home() / "Project Berry"
    return base / "jobs"


JOBS = _default_jobs()
LEGACY_JOBS = ROOT / "jobs"  # older builds kept jobs inside the project folder


def tool(name):
    """Resolve a media binary: a bundled copy in <root>/bin wins, then PATH.

    Bundling keeps the Windows build self-contained; on Linux the system ffmpeg
    is used exactly as before.
    """
    exe = f"{name}.exe" if sys.platform == "win32" else name
    local = ROOT / "bin" / exe
    if local.exists():
        return str(local)
    p = shutil.which(exe) or shutil.which(name)
    if not p:
        sys.exit(f"{name} not found. Install ffmpeg (and yt-dlp) or place it in {ROOT / 'bin'}.")
    return p


def run(cmd, check=True, capture=False):
    flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW: no flashing console
    r = subprocess.run(cmd, check=False, text=True, encoding="utf-8", errors="replace", creationflags=flags,
                       stdout=subprocess.PIPE if capture else None, stderr=subprocess.PIPE if capture else None)
    if check and r.returncode != 0:
        msg = (r.stderr or "")[-1500:] if capture else ""
        sys.exit(f"command failed ({r.returncode}): {' '.join(map(str, cmd))[:200]}\n{msg}")
    return r


def ytdlp_base():
    import importlib.util
    exe = [sys.executable, "-m", "yt_dlp"] if importlib.util.find_spec("yt_dlp") else [tool("yt-dlp")]
    base = exe + ["--no-warnings", "--no-progress"]
    if sys.platform == "win32":
        base += ["--compat-options", "no-certifi"]  # use the Windows certificate store
    return base


def ytdlp_json(url, extra=()):
    r = run(ytdlp_base() + ["-J", *extra, url], capture=True)
    return json.loads(r.stdout)


def is_url(s):
    return bool(re.match(r"https?://", s))


def job_dir(src):
    key = hashlib.sha1(src.encode()).hexdigest()[:8]
    stem = re.sub(r"[^a-z0-9]+", "-", Path(src).stem.lower() if not is_url(src) else src.split("v=")[-1].split("/")[-1].lower())[:24].strip("-")
    d = JOBS / f"{stem or 'job'}-{key}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def job_roots():
    """Every folder that may hold a job: the new home location first, then the old one."""
    roots = [JOBS]
    if LEGACY_JOBS != JOBS:
        roots.append(LEGACY_JOBS)
    return roots


def find_job(source_path):
    """Newest job folder that was built from this exact source file.

    Jobs written before the output moved to $HOME still open here, so an existing
    analysis does not have to be redone after the change.
    """
    try:
        target = Path(source_path).resolve()
    except OSError:
        return None
    best = None
    for root in job_roots():
        if not root.is_dir():
            continue
        for folder in root.glob("*-*"):
            cand = folder / "candidates.json"
            if not cand.is_file():
                continue
            try:
                data = json.loads(cand.read_text(encoding="utf-8"))
                if Path(data.get("source", "")).resolve() != target:
                    continue
            except (OSError, json.JSONDecodeError, TypeError, ValueError):
                continue
            mtime = folder.stat().st_mtime
            if best is None or mtime > best[0]:
                best = (mtime, cand)
    return best[1] if best else None


def ffprobe(path):
    r = run([tool("ffprobe"), "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height,r_frame_rate",
             "-of", "json", str(path)], capture=True)
    return json.loads(r.stdout)


def save_json(path, obj):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))
