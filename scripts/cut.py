"""Cut one candidate into a finished vertical clip.

1080x1920, 30 fps, word-by-word burned captions (slurs and swears masked), hook box in the first seconds,
loudness normalised to -14 LUFS. Writes jobs/<id>/edits/clip_<n>.mp4 + .json (metadata for check.py).

usage: python cut.py jobs/<id> --pick 1 [--layout fill|blur|facecam|react] [--hook "TEXT"]
                     [--cam auto|x:y:w:h] [--title "TEXT" --title-style box|outline --title-secs 0] [--captions word|bubble|none]
                     [--logo IMAGE --logo-pos top-left|top-center|top-right|bottom-left|bottom-center|bottom-right
                      --logo-size 18 --logo-opacity 0.9]

--logo burns a still logo (PNG/JPEG/WebP/BMP/GIF) into one corner of every frame, or horizontally
centred at the top or the bottom edge, under the captions.
"""
import argparse, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from common import ffprobe, load_json, run, save_json, tool

W, H = 1080, 1920
LOGO_MARGIN = 48  # px from the frame edge, clear of the platform UI and the caption block
# x expression, y expression. (W-w)/2 centres the logo on the frame width whichever side
# it is scaled to, so a wide banner and a small square mark both sit dead centre.
LOGO_POS = {"top-left": ("{x}", "{y}"), "top-center": ("(W-w)/2", "{y}"),
            "top-right": ("W-w-{x}", "{y}"),
            "bottom-left": ("{x}", "H-h-{y}"), "bottom-center": ("(W-w)/2", "H-h-{y}"),
            "bottom-right": ("W-w-{x}", "H-h-{y}")}
LOGO_POS_ORDER = ["top-left", "top-center", "top-right",
                  "bottom-left", "bottom-center", "bottom-right"]  # UI order: two rows of three
LOGO_MAX_PCT = 100.0  # 100 = the logo spans the whole frame width


def logo_margin(limit, frame, mark):
    """Edge margin that shrinks as the logo grows, so a full-width logo sits flush.

    A fixed 48 px margin would push a 100%-wide logo 48 px past the frame on one side and
    clip it on the other. Collapsing the margin keeps the mark inside the frame at every
    size and turns exactly-100% into a true edge-to-edge banner.
    """
    return int(max(0, min(limit, (frame - mark) // 2)))


def ts(t):
    t = max(0, t); h = int(t // 3600); m = int(t % 3600 // 60); s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


import re as _re
_SLURS = _re.compile(r"\b(nigg\w*|n[i1]gg?a\w*|f[a@]gg?\w*|retard\w*|tranny\w*|chink\w*|spic\w*|kike\w*)\b", _re.I)


_SWEARS = _re.compile(r"\b(fuck\w*|motherfuck\w*|shit\w*|bitch\w*|cunt\w*|dick\w*|pussy\w*|asshole\w*|bastard\w*|whore\w*|slut\w*)\b", _re.I)


def _mask(m):
    w = m.group(0)
    return w[0] + '*' * (len(w) - 1)


def clean(s, profanity=False):
    """Slurs are always masked (n-word -> n****); hard swears too unless profanity=True."""
    s = _SLURS.sub(_mask, s)
    return s if profanity else _SWEARS.sub(_mask, s)


def esc(s):
    return s.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def wrap(text, width):
    lines, cur = [], ''
    for wd in text.split():
        if cur and len(cur) + 1 + len(wd) > width:
            lines.append(cur); cur = wd
        else:
            cur = (cur + ' ' + wd).strip()
    return lines + ([cur] if cur else [])


def build_ass(words, s0, e0, hook, cap_y, title=None, caps='word', profanity=False):
    hdr = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,Arial Black,92,&H00FFFFFF,&H0000E5FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,3,5,60,60,0,1
Style: Hook,Arial Black,68,&H00000000,&H00000000,&H00FFFFFF,&H00FFFFFF,-1,0,0,0,100,100,0,0,3,18,0,8,70,70,170,1
Style: TitleBox,Arial Black,66,&H00000000,&H00000000,&H00FFFFFF,&H00FFFFFF,-1,0,0,0,100,100,0,0,1,0,0,5,40,40,0,1
Style: TitleOut,Arial Black,80,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,9,2,8,50,50,0,1
Style: Bubble,Arial,58,&H00000000,&H00000000,&H00FFFFFF,&H00FFFFFF,-1,0,0,0,100,100,0,0,3,16,0,5,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    ws = [dict(w, w=clean(w["w"], profanity)) for w in words if s0 <= w["s"] < e0 and w["w"]]
    # groups of up to 3 words, break on punctuation or pauses
    groups, cur = [], []
    for w in ws:
        if cur and (len(cur) == 3 or w["s"] - cur[-1]["e"] > 0.6 or cur[-1]["w"][-1:] in ".?!,"):
            groups.append(cur); cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    hook_end = 2.6 if hook else 0
    for gi, g in enumerate(groups):
        g_end = groups[gi + 1][0]["s"] if gi + 1 < len(groups) else g[-1]["e"] + 0.4
        g_end = min(g_end, g[-1]["e"] + 0.8)
        for k, w in enumerate(g):
            a = w["s"] - s0; b = (g[k + 1]["s"] - s0) if k + 1 < len(g) else g_end - s0
            if b <= a:
                continue
            parts = []
            for j, x in enumerate(g):
                t = esc(x["w"].upper())
                parts.append("{\\c&H0000E5FF&}" + t + "{\\c&H00FFFFFF&}" if j == k else t)
            pop = "{\\fscx112\\fscy112\\t(0,90,\\fscx100\\fscy100)}" if k == 0 else ""
            if caps == 'bubble':
                if k == 0:
                    txt = esc(' '.join(x['w'] for x in g)).strip()
                    txt = txt[:1].upper() + txt[1:]
                    ev.append(f"Dialogue: 0,{ts(a)},{ts(g_end - s0)},Bubble,,0,0,0,,{{\\pos({W // 2},{cap_y})}}{pop}{txt}")
                continue
            ev.append(f"Dialogue: 0,{ts(a)},{ts(b)},Cap,,0,0,0,,{{\\pos({W // 2},{cap_y})}}{pop}{' '.join(parts)}")
    if title:  # reaction title: (style, text, y, seconds)
        st, text, ty, secs = title
        end = (e0 - s0) if secs <= 0 else secs
        lines = wrap(esc(text), 26 if st == 'box' else 24)
        body = '\\N'.join(lines)
        if st == 'box':
            ev.append(f"Dialogue: 2,{ts(0)},{ts(end)},TitleBox,,0,0,0,,{{\\pos({W // 2},{ty})}}{body}")
        else:
            ev.append(f"Dialogue: 2,{ts(0)},{ts(end)},TitleOut,,0,0,0,,{{\\pos({W // 2},{ty})\\an8}}{body}")
        hook = ''
    if hook:
        ev.append(f"Dialogue: 1,{ts(0)},{ts(hook_end)},Hook,,0,0,0,,{{\\fad(0,180)\\fscx92\\fscy92\\t(0,120,\\fscx100\\fscy100)}}{esc(hook)}")
    return hdr + "\n".join(ev) + "\n"


CAP_Y = {"fill": 1380, "blur": 1460, "facecam": 1120, "react": 1560}
TOP = 730  # react layout: face panel height = seam y (even)
GAME_H = H - TOP  # 1190


def even(n):
    return int(n) // 2 * 2


LOGO_VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi", ".gif", ".apng"}
CHROMA_COLORS = {"green": "0x00FF00", "blue": "0x0000FF", "magenta": "0xFF00FF", "auto": None}


def logo_is_video(path):
    """True for an animated logo: a video file, or an animated GIF/APNG."""
    src = Path(path).expanduser()
    ext = src.suffix.lower()
    if ext in {".gif", ".apng"}:
        # A GIF is animated only when it holds more than one frame.
        try:
            info = ffprobe(src)
        except SystemExit:
            return False
        for s in info.get("streams", []):
            if s.get("nb_frames") not in (None, "", "N/A"):
                try:
                    return int(s["nb_frames"]) > 1
                except (TypeError, ValueError):
                    return True
        return (info.get("format", {}).get("duration") or "") not in ("", "N/A", None)
    return ext in LOGO_VIDEO_EXT


def detect_chroma(sample):
    """Guess the screen colour of a green/blue-screen logo from its border pixels.

    Only borders are sampled: a logo sits in the middle, the key colour fills the edges.
    Returns 'green', 'blue', or None when the border is not a saturated screen colour, so a
    normal opaque logo is never keyed by accident.
    """
    try:
        import cv2, numpy as np
    except ImportError:
        return None
    cap = cv2.VideoCapture(str(sample))
    ok, frame = cap.read()
    cap.release()
    if not ok or frame is None:
        return None
    h, w = frame.shape[:2]
    if h < 8 or w < 8:
        return None
    band = max(1, min(h, w) // 20)
    edges = np.concatenate([
        frame[:band].reshape(-1, 3), frame[-band:].reshape(-1, 3),
        frame[:, :band].reshape(-1, 3), frame[:, -band:].reshape(-1, 3)])
    b, g, r = edges[:, 0].astype(int), edges[:, 1].astype(int), edges[:, 2].astype(int)
    green = (g > 90) & (g > r + 45) & (g > b + 45)
    blue = (b > 90) & (b > r + 60) & (b > g + 40)
    pg, pb = green.mean(), blue.mean()
    # Most border pixels must be the screen colour, not a few stray ones.
    if pg >= 0.55 and pg >= pb:
        return "green"
    if pb >= 0.55:
        return "blue"
    return None


def prepare_video_logo(job, path, max_side=720, fps=30, chroma="off"):
    """Normalise an animated logo into jobs/<id>/logo.mov: alpha-preserving and looped later.

    QuickTime RLE (qtrle) is used because this ffmpeg build writes but does not decode the VP9
    alpha plane, so a WebM logo would composite as an opaque rectangle. qtrle keeps full alpha.

    chroma='green'/'blue'/'magenta' keys that screen colour out first, so a logo filmed on a
    green screen lands on the clip with no box behind it. chroma='auto' samples the border and
    only keys when it looks like a real screen; 'off' keeps the logo as-is.
    """
    src = Path(path).expanduser()
    if not src.is_file():
        sys.exit(f"logo not found: {src}")
    key = chroma
    if key == "auto":
        key = detect_chroma(src) or "off"
    pre = ""
    if key in ("green", "blue", "magenta"):
        color = CHROMA_COLORS[key]
        spill = "type=green" if key == "green" else ("type=blue" if key == "blue" else "type=green")
        # similarity catches the whole screen, blend softens the edge, despill removes the
        # green fringe that survives on hair-thin edges of the artwork.
        pre = f"chromakey={color}:0.25:0.08,despill={spill},"
    dest = Path(job) / "logo.mov"
    r = run([tool("ffmpeg"), "-y", "-v", "error", "-stream_loop", "-1", "-i", str(src),
             "-an", "-sn", "-dn", "-t", "60",
             "-vf", (f"{pre}fps={fps},scale=w='min(iw,{max_side})':h='min(ih,{max_side})':"
                     f"force_original_aspect_ratio=decrease:flags=lanczos,format=rgba,setsar=1"),
             "-c:v", "qtrle", "-pix_fmt", "argb", "-movflags", "+faststart", str(dest)],
            check=False, capture=True)
    info = {}
    if r.returncode == 0 and dest.is_file():
        try:
            info = ffprobe(dest)
        except SystemExit:
            info = {}
    streams = [s for s in info.get("streams", []) if s.get("width")]
    if not streams:
        sys.exit(f"logo video is not readable: {src}. Use MP4, MOV, WebM, MKV or an animated GIF.")
    s = streams[0]
    return dest, int(s["width"]), int(s["height"]), float(info.get("format", {}).get("duration") or 0.0), key


def prepare_logo(job, path, max_side=1600):
    """Copy any local image into jobs/<id>/logo.png as straight RGBA.

    One normalised file keeps the filter graph simple whatever the user picked (EXIF-rotated
    JPEG, WebP, a huge PNG), and a file ffmpeg cannot read is rejected here with a clear
    message instead of a half-rendered clip. ffmpeg autorotates EXIF-rotated photos and the
    scale fits inside max_side x max_side without upscaling, so a phone photo of a logo comes
    out upright and at a sane resolution.
    """
    src = Path(path).expanduser()
    if not src.is_file():
        sys.exit(f"logo not found: {src}")
    dest = Path(job) / "logo.png"
    # Never upscale: a small mark stays sharp, a 6000 px screenshot is capped, and both keep their
    # aspect ratio. ffmpeg autorotates EXIF-rotated photos before this filter sees iw/ih.
    r = run([tool("ffmpeg"), "-y", "-v", "error", "-i", str(src), "-frames:v", "1",
             "-vf", f"scale=w='min(iw,{max_side})':h='min(ih,{max_side})':force_original_aspect_ratio=decrease:flags=lanczos,format=rgba",
             "-pix_fmt", "rgba", str(dest)], check=False, capture=True)
    info = {}
    if r.returncode == 0 and dest.is_file():
        try:
            info = ffprobe(dest)
        except SystemExit:
            info = {}
    streams = [s for s in info.get("streams", []) if s.get("width")]
    if not streams:
        sys.exit(f"logo is not a readable image: {src}. Use PNG, JPEG, WebP, BMP or GIF.")
    return dest, int(streams[0]["width"]), int(streams[0]["height"])


def logo_chain(index, pos, pct, opacity, animated=False, dims=None):
    """Filter pair that sizes a logo and composites it into one corner of [v].

    animated=True keeps the overlay running for the whole clip: the prepared .mov is looped on
    the command line with -stream_loop -1, so the logo plays as long as the clip does. A still
    logo uses shortest=1 so its single frame never pads the output.

    dims is the logo's (width, height) when known. It lets the margins collapse exactly for a
    full-width mark, and it caps a very tall mark at the frame height so 100% cannot push most
    of the artwork off the bottom edge. Without dims the vertical margin falls back to the fixed
    edge inset.
    """
    key = pos if pos in LOGO_POS else "top-left"
    px = max(8, even(W * max(1.0, min(LOGO_MAX_PCT, pct)) / 100.0))
    if dims and dims[0] > 0 and dims[1] > 0:
        # A tall logo at full width would be taller than the frame; keep the whole mark visible.
        px = max(8, min(px, even(H * dims[0] / dims[1])))
    # scale=-2 keeps the true aspect ratio, so this height is at most a pixel off the real one.
    py = max(2, even(px * dims[1] / dims[0])) if dims and dims[0] > 0 and dims[1] > 0 else None
    op = round(max(0.05, min(1.0, opacity)), 3)
    mx = logo_margin(LOGO_MARGIN, W, px)
    my = logo_margin(LOGO_MARGIN, H, py) if py else LOGO_MARGIN
    x, y = (e.format(x=mx, y=my) for e in LOGO_POS[key])
    end = "shortest=0" if animated else "shortest=1"
    return (f"[{index}:v]scale={px}:-2:flags=lanczos,format=rgba,colorchannelmixer=aa={op}[lg];"
            f"[v][lg]overlay={x}:{y}:format=auto:{end}[vl]")


def video_filter(layout, cam, ass, band=None, cam_side='right', src=None, game_x=None, face_expr=None,
                 logo=False, logo_pos='top-left', logo_size=18.0, logo_opacity=0.9, logo_index=1,
                 logo_animated=False, logo_dims=None):
    """Layout + optional corner logo + burned-caption filter graph ending in [vo]. Reused by translate.py.

    logo=True expects the prepared logo as input logo_index: a still PNG, or an animated .mov
    when logo_animated is set (looped on the command line). Captions stay on top of the logo.
    logo_dims is the prepared logo's (width, height), used to place a full-width mark flush.
    """
    if layout == "fill":
        v = f"[0:v]scale=-2:{H},crop={W}:{H}[v]"
    elif layout == "blur":
        v = (f"[0:v]split[a][b];[a]scale=-2:{H},crop={W}:{H},boxblur=24:2,eq=brightness=-0.08[bg];"
             f"[b]scale={W}:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2-80[v]")
    elif layout == 'react':
        sw, sh = src
        if face_expr:  # tracked face crop (no cam frame)
            cw, chh, ex, ey = face_expr
            top = f"crop={cw}:{chh}:{ex}:{ey}"
        else:
            x, y, w, h = map(float, cam.split(':'))
            cw, chh = even(sw * w), even(sh * h)
            top = f"crop={cw}:{chh}:{even(sw * x)}:{even(sh * y)}"
        gw = even(sw * GAME_H / sh) if sw * GAME_H / sh >= W else W
        gx = game_x if game_x is not None else ((gw - W) if cam_side == 'left' else 0)
        v = (f"[0:v]split[a][b];[a]{top},scale={W}:{TOP}:force_original_aspect_ratio=increase,crop={W}:{TOP},setsar=1[cam];"
             f"[b]scale={gw}:{GAME_H},crop={W}:{GAME_H}:{even(gx)}:0,setsar=1[game];[cam][game]vstack[v]")
        if band:
            y0, bh, secs = band
            en = f":enable='lte(t,{secs})'" if secs > 0 else ''
            v = v[:-3] + f"[v0];[v0]drawbox=x=0:y={y0}:w=iw:h={bh}:color=white@1:t=fill{en}[v]"
    else:
        x, y, w, h = map(float, cam.split(":"))
        v = (f"[0:v]split[a][b];[a]crop=iw*{w}:ih*{h}:iw*{x}:ih*{y},scale={W}:{int(H * 0.38)}:force_original_aspect_ratio=increase,"
             f"crop={W}:{int(H * 0.38)}[cam];[b]scale=-2:{H - int(H * 0.38)},crop={W}:{H - int(H * 0.38)}[game];[cam][game]vstack[v]")
    sub = str(ass).replace("\\", "/").replace(":", "\\:")
    tail = (f"[v]fps=30,subtitles='{sub}'[vo]" if not logo else
            logo_chain(logo_index, logo_pos, logo_size, logo_opacity, animated=logo_animated,
                       dims=logo_dims) + f";[vl]fps=30,subtitles='{sub}'[vo]")
    return v + ";" + tail


def game_offset(video, s0, e0, src, cam_box):
    """Pick the x offset of the 1080-wide game crop that avoids static overlays (viewer counters,
    alerts, chat boxes) and the webcam. Static = pixels that barely change across sampled frames
    but carry edges (text/graphics)."""
    try:
        import cv2, numpy as np
    except ImportError:
        return None
    sw, sh = src
    gw = even(sw * GAME_H / sh)
    if gw <= W:
        return 0
    cap = cv2.VideoCapture(str(video)); frames = []
    for k in range(12):
        cap.set(cv2.CAP_PROP_POS_MSEC, (s0 + (e0 - s0) * (k + 0.5) / 12) * 1000)
        ok, f = cap.read()
        if ok:
            frames.append(cv2.resize(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), (gw, GAME_H)).astype(np.float32))
    cap.release()
    if len(frames) < 4:
        return None
    st = np.stack(frames)
    std = st.std(0); med = np.median(st, 0)
    edges = cv2.Canny(med.astype(np.uint8), 60, 160) > 0
    bad = (std < 6) & cv2.dilate(edges.astype(np.uint8), np.ones((9, 9), np.uint8)).astype(bool)
    x, y, w, h = cam_box  # the cam itself also counts as overlay
    bad[int(y * GAME_H):int((y + h) * GAME_H), int(x * gw):int((x + w) * gw)] = True
    col = bad.sum(0).astype(np.float64); cs = np.concatenate([[0], np.cumsum(col)])
    best, bx = None, 0
    camcols = np.zeros(gw); camcols[int(x * gw):int((x + w) * gw)] = 1; cc = np.concatenate([[0], np.cumsum(camcols)])
    for ox in range(0, gw - W + 1, 8):
        # never show the cam twice; otherwise stay near the centre (game subtitles and action sit there),
        # moving off-centre only when that clearly removes a static overlay (counters, alerts, chat)
        if cc[ox + W] - cc[ox] > 0 and (cc[-1] < gw - W):
            continue
        cost = (cs[ox + W] - cs[ox]) * 0.2 + abs(ox - (gw - W) / 2) * GAME_H * 0.05
        if best is None or cost < best:
            best, bx = cost, ox
    return bx


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("job"); ap.add_argument("--pick", type=int, default=1)
    ap.add_argument("--layout", choices=["fill", "blur", "facecam", "react"], default="blur")
    ap.add_argument("--title", default="", help="reaction title, e.g. 'Speed REALIZED why GTA 6 took 13 YEARS'")
    ap.add_argument("--title-style", choices=["box", "outline"], default="box")
    ap.add_argument("--title-secs", type=float, default=0, help="0 = whole clip")
    ap.add_argument("--captions", choices=["word", "bubble", "none"], default="word")
    ap.add_argument("--hook", default="")
    ap.add_argument("--allow-profanity", action="store_true", help="keep swear words in captions (slurs are always masked)")
    ap.add_argument("--cam", default="auto", help="auto (find the webcam) or x:y:w:h fractions")
    ap.add_argument("--start", type=float); ap.add_argument("--end", type=float)
    ap.add_argument("--logo", default="", help="logo image burned into a corner of every frame (PNG/JPEG, or a video/animated GIF for a moving logo)")
    ap.add_argument("--logo-pos", choices=LOGO_POS_ORDER, default="top-left",
                    help="corner, or horizontally centred on the top/bottom edge")
    ap.add_argument("--logo-size", type=float, default=18.0,
                    help="logo width as %% of the 1080 frame (1-100; 100 = full width)")
    ap.add_argument("--logo-opacity", type=float, default=0.9, help="0.05-1.0")
    ap.add_argument("--logo-chroma", choices=["off", "auto", "green", "blue", "magenta"], default="auto",
                    help="key a green/blue screen out of a video logo; auto samples the border")
    a = ap.parse_args()
    d = Path(a.job); c = load_json(d / "candidates.json")
    pick = next(x for x in c["candidates"] if x["n"] == a.pick)
    s0 = a.start if a.start is not None else pick["start"]; e0 = a.end if a.end is not None else pick["end"]
    # A clip with no speech has no transcript, or an empty one. Either way the captions
    # are simply blank: a missing file must not abort an otherwise renderable clip.
    tpath = d / "transcript.json"
    words = load_json(tpath) if tpath.is_file() else []
    out = d / "edits"; out.mkdir(exist_ok=True)
    layout, cam, side = a.layout, a.cam, 'right'
    face_expr = None
    if layout in ('react', 'facecam') and cam == 'auto':
        from facecam import find_cam
        r = find_cam(c['source'], s0, e0)
        if layout == 'react' and r.get('mode') not in ('cam', 'face'):
            sys.exit(f"skipped: no streamer face over gameplay in this moment ({r.get('mode')}: {r.get('reason', '')}). "
                     "React clips need the game on screen with the cam as a separate box. Pick another moment or stream.")
        if layout == 'react':
            from facecam import has_gameplay, face_crop_expr
            if not has_gameplay(c['source'], s0, e0, r['box']):
                sys.exit("skipped: the area outside the webcam is not gameplay (same scene or no game on screen). "
                         "Pick a moment where GTA 6 is on screen.")
            if r.get('mode') == 'face' and r.get('face_track'):
                from common import ffprobe as _fp
                _vs = [x for x in _fp(c['source'])['streams'] if x.get('codec_type') == 'video'][0]
                from facecam import inner_edges
                sw_, sh_ = int(_vs['width']), int(_vs['height'])
                bnd = inner_edges(c['source'], s0, e0, r['face'], sw_, sh_)
                print(f'facecam: cam borders L{bnd[0]} T{bnd[1]} R{bnd[2]} B{bnd[3]} px')
                fe = face_crop_expr(r['face_track'], sw_, sh_, W, TOP, bounds=bnd)
                face_expr = (fe['w'], fe['h'], fe['x'], fe['y'])
                print(f"facecam: no clean cam frame, tracking the face ({r.get('summary', '')})")
        if r.get('mode') in ('cam', 'face'):
            bx = list(r['box'])
            if r['mode'] == 'face':  # no webcam frame: widen the face crop so it is not a blurry close-up
                cx, cy = bx[0] + bx[2] / 2, bx[1] + bx[3] / 2
                bw, bh = min(1.0, bx[2] * 2.6), min(1.0, bx[3] * 2.2)
                bx = [min(max(0.0, cx - bw / 2), 1 - bw), min(max(0.0, cy - bh / 2), 1 - bh), bw, bh]
            cam = ':'.join(f'{v:.4f}' for v in bx)
            side = 'left' if r['box'][0] + r['box'][2] / 2 < 0.5 else 'right'
            print(f"facecam: {r.get('mode')} box {cam} ({r.get('summary', '')})")
        else:
            print(f"facecam: no stable face found ({r.get('reason', '')}), using the blur layout")
            layout = 'blur'
    elif layout in ('react', 'facecam') and cam != 'auto':
        side = 'left' if float(cam.split(':')[0]) + float(cam.split(':')[2]) / 2 < 0.5 else 'right'
    cap_y = CAP_Y[layout]
    title, band = None, None
    if a.title and layout == 'react':
        n = len(wrap(a.title, 26 if a.title_style == 'box' else 24))
        if a.title_style == 'box':
            bh = n * 78 + 44
            band = (TOP - bh // 2, bh, a.title_secs)
            title = ('box', a.title, TOP, a.title_secs)
        else:
            title = ('outline', a.title, TOP + 40, a.title_secs)
    ass = out / f"clip_{a.pick}.ass"
    caps = a.captions
    cap_words = words if caps != 'none' else []
    ass.write_text(build_ass(cap_words, s0, e0, a.hook, cap_y, title=title, caps=caps, profanity=a.allow_profanity), encoding="utf-8")
    src = None; gx = None
    if layout == 'react':
        from common import ffprobe
        vs = [x for x in ffprobe(c['source'])['streams'] if x.get('codec_type') == 'video'][0]
        src = (int(vs['width']), int(vs['height']))
        gx = game_offset(c['source'], s0, e0, src, [float(t) for t in cam.split(':')])
    logo, logo_meta = None, None
    logo_animated = False
    logo_dims = None
    if a.logo:
        if logo_is_video(a.logo):
            logo, lw, lh, ldur, used_key = prepare_video_logo(d, a.logo, chroma=a.logo_chroma)
            logo_animated = True
            logo_meta = {"file": str(logo), "w": lw, "h": lh, "pos": a.logo_pos,
                         "size": a.logo_size, "opacity": a.logo_opacity, "animated": True,
                         "duration": round(ldur, 3), "chroma": used_key}
            ktxt = f" chroma={used_key}" if used_key != "off" else ""
            print(f"logo: {Path(a.logo).name} animated {lw}x{lh} {ldur:.2f}s{ktxt} -> {a.logo_pos} at {a.logo_size:.0f}% width")
        else:
            logo, lw, lh = prepare_logo(d, a.logo)
            logo_meta = {"file": str(logo), "w": lw, "h": lh, "pos": a.logo_pos,
                         "size": a.logo_size, "opacity": a.logo_opacity}
            print(f"logo: {Path(a.logo).name} {lw}x{lh} -> {a.logo_pos} at {a.logo_size:.0f}% width")
        logo_dims = (lw, lh)
    v = video_filter(layout, cam, ass, band=band, cam_side=side, src=src, game_x=gx, face_expr=face_expr,
                     logo=bool(logo), logo_pos=a.logo_pos, logo_size=a.logo_size, logo_opacity=a.logo_opacity,
                     logo_animated=logo_animated, logo_dims=logo_dims)
    mp4 = out / f"clip_{a.pick}.mp4"
    cmd = [tool("ffmpeg"), "-y", "-v", "error", "-ss", f"{s0:.2f}", "-to", f"{e0:.2f}", "-i", c["source"]]
    if logo_animated:
        cmd += ["-stream_loop", "-1", "-i", str(logo)]
    elif logo:
        cmd += ["-loop", "1", "-i", str(logo)]
    cmd += ["-filter_complex", v, "-map", "[vo]", "-map", "0:a?", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11"]
    if logo_animated:
        # -ss/-to trim only the footage input; the looped logo would otherwise never end the encode.
        cmd += ["-t", f"{max(0.1, e0 - s0):.2f}"]
    cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
            "-ar", "48000", "-movflags", "+faststart", str(mp4)]
    run(cmd)
    info = c.get("info", {})
    save_json(out / f"clip_{a.pick}.json", {"file": str(mp4), "start": s0, "end": e0, "layout": layout, "hook": a.hook or a.title, "title": a.title, "cam": cam,
                                            "logo": logo_meta,
                                            "source_url": info.get("webpage_url"), "source_title": info.get("title"),
                                            "source_channel": info.get("channel") or info.get("uploader")})
    print(mp4)


if __name__ == "__main__":
    main()
