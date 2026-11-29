#!/usr/bin/env python3
"""Project Berry. A GTK 4 local desktop app that turns your own footage into reels.

built by Strawhats Studios (go.strawhats-studios.xyz)
"""
import json, os, re, subprocess, sys, threading, time, urllib.request, urllib.error
from pathlib import Path
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk, Gdk, Gsk, Graphene
ROOT=Path(__file__).resolve().parent
IS_WIN=sys.platform=="win32"
LOGO_VIDEO_EXT={".mp4",".mov",".m4v",".webm",".mkv",".avi",".gif",".apng"}
VIDEO_EXT={".mp4",".mov",".mkv",".webm",".avi",".m4v",".mpg",".mpeg",".ts",".flv",".wmv"}
CREATE_NO_WINDOW=0x08000000 if IS_WIN else 0
PYTHON=Path(os.environ.get("CLIP_DESK_PYTHON") or sys.executable)


OLLAMA=os.environ.get("OLLAMA_HOST","http://127.0.0.1:11434").rstrip("/")
GROQ_URL="https://api.groq.com/openai/v1/chat/completions"
UPDATE_REPO=os.environ.get("BERRY_UPDATE_REPO","abirvai001/ProjectBerry")
UPDATE_PAGE=f"https://github.com/{UPDATE_REPO}/releases/latest"
UPDATE_API=f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"

def _vparts(v):
 nums=re.findall(r"\d+",v or "")
 vals=[int(x) for x in nums[:3]]
 return (vals+[0,0,0])[:3]

def _version_newer(remote,local):
 return _vparts(remote)>_vparts(local)
GROQ_DEFAULT_MODEL="llama-3.3-70b-versatile"
CFG_FILE=Path.home()/".config"/"project-berry"/"settings.json"
STUDIO="Strawhats Studios"
STUDIO_URL="https://go.strawhats-studios.xyz"
GITHUB_URL="https://github.com/abirvai001"
GITHUB_HANDLE="@abirvai001"
APP_VERSION="1.0.0"
APP_ICON=ROOT/"assets"/"app-icon.png"       # the product mark, used in the app header
APP_ICON_72=ROOT/"assets"/"app-icon-72.png"
STUDIO_MARK=ROOT/"assets"/"strawhats-mark.png"  # the Strawhats Studios logo
WALLPAPER=ROOT/"assets"/"wallpaper.jpg"        # the picture painted under the glass
sys.path.insert(0,str(ROOT))
from desktop_core import bounded_clip_count, load_candidates, narration_prompt
sys.path.insert(0,str(ROOT/"scripts"))
import music
from common import JOBS, find_job

def is_logo_video(path):
 """True when the chosen logo is a video or an animated GIF (previewed as motion, not a still)."""
 ext=Path(path).suffix.lower()
 return ext in LOGO_VIDEO_EXT


# ---- iOS-style frosted glass toolkit ----------------------------------------
# A Wayland compositor never shows an app the pixels behind its window, so the
# glass look is built in two parts: one GlassBackdrop paints the wallpaper picture
# inside the window, and every frosted panel blurs that wallpaper with GSK's GPU
# blur (GTK 4.14) instead of a flat tint. On older GTK the blur steps fail and
# the panels fall back to their translucent CSS skin.
GLASS_RADIUS=16

def _rgba(hexstr,alpha=None):
 c=Gdk.RGBA(); c.parse(hexstr)
 if alpha is not None: c.alpha=alpha
 return c

def _pt(x,y):
 p=Graphene.Point(); p.x=x; p.y=y; return p

def _rect(x,y,w,h):
 r=Graphene.Rect(); r.init(x,y,max(0.0,w),max(0.0,h)); return r

def _rounded(x,y,w,h,radius):
 rr=Gsk.RoundedRect(); rr.init_from_rect(_rect(x,y,w,h),max(0.0,min(radius,w/2.0,h/2.0))); return rr

def _stop(offset,color):
 s=Gsk.ColorStop(); s.offset=offset; s.color=color; return s

class GlassBackdrop(Gtk.Widget):
 """The wallpaper every frosted panel samples; one per window, cached as a texture."""
 def __init__(self):
  super().__init__()
  self.set_hexpand(True); self.set_vexpand(True)
  self._tex=None; self._key=None; self._img=None; self._img_loaded=False
 def do_snapshot(self,snap):
  w,h=self.get_width(),self.get_height()
  if w<=0 or h<=0: return
  snap.push_rounded_clip(_rounded(0,0,w,h,GLASS_RADIUS+1))
  self.paint(snap)
  snap.pop()
 def wallpaper(self):
  """The backdrop picture, decoded once. None when it is missing or unreadable, so the plain gradient still shows."""
  if not self._img_loaded:
   self._img_loaded=True
   if WALLPAPER.is_file():
    try: self._img=Gdk.Texture.new_from_filename(str(WALLPAPER))
    except (GLib.Error,OSError): self._img=None
  return self._img
 def texture(self):
  """GPU snapshot of the whole backdrop, rebuilt only when the window changes size."""
  w,h,s=self.get_width(),self.get_height(),self.get_scale_factor()
  key=(round(w),round(h),s)
  if self._tex is not None and self._key==key: return self._tex
  try:
   snap=Gtk.Snapshot(); Gtk.WidgetPaintable.new(self).snapshot(snap,w,h)
   root=self.get_root()
   renderer=(root.get_renderer() if root is not None and root.get_renderer() is not None else self.get_renderer())
   if renderer is None: raise RuntimeError("no GSK renderer yet")
   self._tex=renderer.render_texture(snap.to_node(),None)
   self._key=key
  except Exception:
   self._tex=None; self._key=None
  return self._tex
 def paint(self,snap):
  W,H=max(1.0,self.get_width()),max(1.0,self.get_height())
  b=_rect(0,0,W,H)
  img=self.wallpaper()
  if img is not None:
   # cover-fit: scale the picture to fill the window and keep its aspect ratio.
   # Spare width is trimmed from the left, so the hat at the right edge stays in view.
   s=max(W/img.get_width(),H/img.get_height()); iw,ih=img.get_width()*s,img.get_height()*s
   snap.append_texture(img,_rect(W-iw,(H-ih)/2.0,iw,ih))
  else:
   # no picture available: the plain charcoal gradient keeps the glass readable
   snap.append_linear_gradient(b,_pt(0,0),_pt(0,H),[_stop(0,_rgba("#26262b")),_stop(0.55,_rgba("#1b1b20")),_stop(1,_rgba("#101014"))])

def _frost(widget,snap,radius=20,blur=20,dim=0.30):
 """Blurred wallpaper cropped to this widget, then a dimming tint: the glass layer."""
 try:
  root=widget.get_root(); bd=getattr(root,"backdrop",None)
  if bd is None: return False
  bw,bh=bd.get_width(),bd.get_height()
  if bw<=1 or bh<=1: return False
  tex=bd.texture()
  if tex is None: return False
  ok1,me=widget.compute_point(root,_pt(0,0)); ok2,org=bd.compute_point(root,_pt(0,0))
  if not(ok1 and ok2): return False
  w,h=widget.get_width(),widget.get_height()
  # clip first, blur inside it, so panel edges stay crisp instead of fading dark
  snap.push_rounded_clip(_rounded(0,0,w,h,radius))
  snap.push_blur(blur)
  snap.save(); snap.translate(_pt(-(me.x-org.x),-(me.y-org.y)))
  snap.append_texture(tex,_rect(0,0,bw,bh))
  snap.restore(); snap.pop(); snap.pop()
  snap.append_color(_rgba("#0f1013",dim),_rect(0,0,w,h))
  return True
 except Exception:
  return False

class GlassFrame(Gtk.Frame):
 """Frame with a frosted layer under its CSS card skin."""
 def do_snapshot(self,snap):
  _frost(self,snap,20,20,0.30)
  Gtk.Frame.do_snapshot(self,snap)

class GlassHeaderBar(Gtk.HeaderBar):
 def do_snapshot(self,snap):
  # solid bar: the CSS paints it, no frost here
  Gtk.HeaderBar.do_snapshot(self,snap)

class GlassBox(Gtk.Box):
 """Plain box with a frosted layer (the footer strip and similar bars)."""
 def do_snapshot(self,snap):
  _frost(self,snap,16,20,0.30)
  Gtk.Box.do_snapshot(self,snap)

class GlassSwitcher(Gtk.StackSwitcher):
 def do_snapshot(self,snap):
  h=max(1.0,self.get_height())
  _frost(self,snap,h/2.0,22,0.24)
  Gtk.StackSwitcher.do_snapshot(self,snap)

class GlassPopover(Gtk.Popover):
 def do_snapshot(self,snap):
  w,h=self.get_width(),self.get_height()
  if not _frost(self,snap,14,18,0.30):
   # no backdrop yet (an early snapshot): keep the menu readable on its own
   snap.push_rounded_clip(_rounded(0,0,w,h,14))
   snap.append_color(_rgba("#1a1d33",0.96),_rect(0,0,w,h))
   snap.pop()
  Gtk.Popover.do_snapshot(self,snap)


class ClipDesk(Gtk.Application):
 def __init__(self):
  super().__init__(application_id="xyz.strawhats.ProjectBerry",flags=Gio.ApplicationFlags.HANDLES_OPEN)
  self.connect("activate",self.activate)
  self.connect("open",self.on_open)
  self.busy=False; self.process=None; self.job=None; self.stopped=False
  self.checks=[]; self.candidates=[]; self.pages=[]; self.video_path=""
  self.auto_running=None; self.local_stop=False; self.yt_stop=False; self.locwatch_id=None; self.ytwatch_id=None; self.upd_running=False
 def label(self,text,css=None):
  w=Gtk.Label(label=text,xalign=0,wrap=True)
  if css: w.add_css_class(css)
  return w
 def on_open(self,app,files,n_hints,hint):
  """Open a file handed over by the desktop ('Open with', a drop on the icon, or %U).

  The icon declares Exec=... %U, so the desktop may pass a local path or a file:// URI.
  A video becomes the footage to analyze; an image or video becomes the reel logo.
  Without this handler GApplication aborts the launch with "can not open files".
  """
  self.activate(app)
  paths=[]
  for f in files or []:
   try: p=f.get_path()
   except Exception: p=None
   if p: paths.append(p)
  if not paths: return
  video_ext=VIDEO_EXT
  logo_ext=LOGO_VIDEO_EXT|{".png",".jpg",".jpeg",".webp",".bmp",".gif",".svg"}
  opened=[]
  for path in paths:
   ext=Path(path).suffix.lower()
   if ext in video_ext:
    self.exp_select(Path(path)); opened.append(f"footage: {Path(path).name}")
   elif ext in logo_ext:
    self.logo.set_text(path); opened.append(f"logo: {Path(path).name}")
   else:
    opened.append(f"skipped {Path(path).name} (not a video or image)")
  # Footage lives on Discover, the logo on Create reels; show whichever was filled.
  tab=0 if any(o.startswith("footage") for o in opened) else 1
  self.stack.set_visible_child_name("discover" if tab==0 else "editor")
  took=[o for o in opened if not o.startswith("skipped")]
  skipped=[o for o in opened if o.startswith("skipped")]
  msg=("Opened " + " · ".join(took) if took else "Nothing to open")
  if skipped:
   msg += (" · " if took else " · ") + "; ".join(s.replace("skipped ","") for s in skipped)
  self.status_set(msg)
 def card(self,title,sub="",step=None):
  f=GlassFrame(); f.add_css_class("card"); b=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=10)
  b.set_margin_top(14); b.set_margin_bottom(14); b.set_margin_start(16); b.set_margin_end(16)
  head=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=9)
  if step is not None:
   chip=Gtk.Label(label=str(step)); chip.add_css_class("step"); chip.set_valign(Gtk.Align.CENTER); head.append(chip)
  ttl=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=2)
  ttl.append(self.label(title,"section"))
  if sub: ttl.append(self.label(sub,"muted"))
  head.append(ttl); b.append(head)
  f.set_child(b); return f,b
 def page(self,content):
  """Scroll wrapper so a page never dictates the window height."""
  sc=Gtk.ScrolledWindow(); sc.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
  sc.set_propagate_natural_height(False); sc.set_vexpand(True); sc.set_child(content); sc.add_css_class("page"); return sc
 def activate(self,_app):
  s=Gtk.Settings.get_default()
  if s: s.set_property("gtk-application-prefer-dark-theme",True)
  self.win=Gtk.ApplicationWindow(application=self,title="Project Berry")
  self.win.set_default_size(1200,820); self.win.set_size_request(900,560)
  self.win.set_icon_name("project-berry"); self.css()
  bar=GlassHeaderBar(); bar.add_css_class("appbar"); bar.set_show_title_buttons(True)
  if APP_ICON.exists():
   mark=Gtk.Picture.new_for_filename(str(APP_ICON)); mark.set_size_request(26,26)
   mark.set_content_fit(Gtk.ContentFit.CONTAIN); mark.set_valign(Gtk.Align.CENTER); bar.pack_start(mark)
  brand=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=0); brand.set_valign(Gtk.Align.CENTER)
  bl=self.label("PROJECT BERRY","brand"); bl.set_wrap(False); brand.append(bl); bar.pack_start(brand)
  self.stack=Gtk.Stack(); self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE); self.stack.set_transition_duration(160)
  p1,p2,p3,p4=self.discovery(),self.editor(),self.automation(),self.about(); self.pages=[p1,p2,p3,p4]
  self.stack.add_titled(self.page(p1),"discover","Discover")
  self.stack.add_titled(p2,"editor","Create reels")
  self.stack.add_titled(self.page(p3),"automation","Automation")
  self.stack.add_titled(self.page(p4),"about","About")
  switch=GlassSwitcher(); switch.set_stack(self.stack); switch.set_valign(Gtk.Align.CENTER); switch.add_css_class("nav"); bar.set_title_widget(switch)
  self.win.set_titlebar(bar)
  root=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=0); root.add_css_class("approot")
  # The wallpaper sits under everything; the app content is an overlay above it
  # so the frosted panels can sample the wallpaper through the glass toolkit.
  bd=GlassBackdrop(); self.win.backdrop=bd
  ov=Gtk.Overlay(); ov.set_child(bd); ov.add_overlay(root); ov.set_measure_overlay(root,True)
  self.win.set_child(ov)
  self.stack.set_vexpand(True); self.stack.set_margin_top(4); self.stack.set_margin_start(22); self.stack.set_margin_end(22)
  root.append(self.stack)
  fb=GlassBox(orientation=Gtk.Orientation.HORIZONTAL,spacing=10); fb.add_css_class("glassbar")
  fb.set_margin_top(10); fb.set_margin_bottom(12); fb.set_margin_start(22); fb.set_margin_end(22)
  self.spinner=Gtk.Spinner(); fb.append(self.spinner)
  self.status=Gtk.Label(label="Ready.",xalign=0); self.status.add_css_class("statuspill")
  self.status.set_hexpand(True); self.status.set_ellipsize(3); fb.append(self.status)
  self.stoprev=Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_RIGHT,transition_duration=250,reveal_child=False)
  stopb=Gtk.Button(label="Stop"); stopb.add_css_class("stopbtn"); stopb.set_tooltip_text("Stop the running task"); stopb.connect("clicked",self.stop)
  self.stoprev.set_child(stopb); fb.append(self.stoprev)
  self.openrev=Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_LEFT,transition_duration=250,reveal_child=False)
  self.openbtn=Gtk.Button(label="Open output"); self.openbtn.add_css_class("stopbtn"); self.openbtn.set_tooltip_text("Open the most recent render in your default video player")
  self.openbtn.set_sensitive(False); self.openbtn.connect("clicked",lambda _b:self.open_last()); self.openrev.set_child(self.openbtn)
  fb.append(self.openrev)
  root.append(fb)
  GLib.timeout_add_seconds(5,self._update_auto)
  self.win.present()
 def discovery(self):
  wrap=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=16); wrap.set_margin_top(6); wrap.set_margin_bottom(12)
  col=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=16); col.set_hexpand(True); col.set_size_request(400,-1)
  col.append(self.file_explorer())
  side=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=16); side.set_hexpand(True); side.set_size_request(400,-1)
  f,box=self.card("Analyze for highlights","Transcript, audio and gameplay signals are ranked into the strongest moments.",2)
  r=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=12)
  self.count=Gtk.SpinButton.new_with_range(1,30,1); self.count.set_value(20)
  r.append(self.field("Moments",self.count))
  self.reeldur=Gtk.SpinButton.new_with_range(5,180,1); self.reeldur.set_value(30)
  self.reeldur.set_tooltip_text("Length of every rendered reel. Shift-click the arrows to jump 5 s. Clips longer than the moment keep playing; shorter clips stop early.")
  r.append(self.field("Reel length (seconds)",self.reeldur)); box.append(r)
  r=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=12)
  self.minutes=Gtk.SpinButton.new_with_range(5,480,5); self.minutes.set_value(90)
  self.minutes.set_tooltip_text("How much of the video is analyzed. A fast stream-copy trim of the first N minutes is scored; timestamps still map onto the full file.")
  r.append(self.field("Minutes to analyze",self.minutes)); box.append(r)
  self.scanall=Gtk.CheckButton(label="Analyze the whole video")
  self.scanall.set_tooltip_text("On: every minute is transcribed and scored, which is slow on long recordings. Off: only the first N minutes, much faster.")
  self.scanall.connect("toggled",lambda _c:self.minutes.set_sensitive(not self.scanall.get_active()))
  box.append(self.scanall)
  b=Gtk.Button(label="Analyze for highlights"); b.add_css_class("primary"); b.connect("clicked",lambda _b:self.analyze()); box.append(b); side.append(f)
  wrap.append(col); wrap.append(side); return wrap
 def file_explorer(self):
  """In-app folder browser for the Discover tab: navigate folders, click a video to select it."""
  f,box=self.card("Choose footage","Double-click a folder to open it; click a video to select it as footage. The file never leaves this computer.",1)
  nav=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
  self.exppath=Gtk.Entry(); self.exppath.set_placeholder_text("Folder path"); self.exppath.set_hexpand(True)
  self.exppath.set_tooltip_text("Type a folder and press Enter to jump there")
  self.exppath.connect("activate",lambda _e:self.exp_goto(self.exppath.get_text()))
  nav.append(self.exppath)
  b=Gtk.Button(label="Up"); b.set_tooltip_text("Parent folder"); b.connect("clicked",lambda _b:self.exp_up()); nav.append(b)
  b=Gtk.Button(label="Home"); b.set_tooltip_text("Your home folder"); b.connect("clicked",lambda _b:self.exp_goto(str(Path.home()))); nav.append(b)
  box.append(nav)
  sc=Gtk.ScrolledWindow(); sc.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
  sc.set_min_content_height(236); sc.set_vexpand(True)
  self.explist=Gtk.ListBox(); self.explist.set_selection_mode(Gtk.SelectionMode.SINGLE)
  self.explist.add_css_class("explorer")
  self.explist.connect("row-selected",self.exp_row_selected)
  self.explist.connect("row-activated",self.exp_row_activated)
  sc.set_child(self.explist); box.append(sc)
  self.expinfo=self.label("","muted"); box.append(self.expinfo)
  videos=str(Path.home()/"Videos")
  self.exp_goto(videos if Path(videos).is_dir() else str(Path.home()))
  return f
 def exp_goto(self,raw):
  """List one folder: directories first, then video files. Bad paths stay friendly."""
  target=Path(raw.strip().strip('"').strip("'")).expanduser()
  try:
   if not target.is_dir(): raise NotADirectoryError(str(target))
   entries=sorted(target.iterdir(),key=lambda p:(p.is_file(),p.name.lower()))
  except (OSError,PermissionError,RuntimeError):
   self.expinfo.set_text(f"Cannot open {target.name or target}: not a readable folder.")
   return
  while child:=self.explist.get_first_child(): self.explist.remove(child)
  self.exppath.set_text(str(target))
  shown=0
  for p in entries:
   if p.name.startswith("."): continue
   if p.is_dir():
    row=Gtk.ListBoxRow(); row.path=str(p); row.kind="dir"
    row.set_child(self.label("▸  "+p.name,"body")); self.explist.append(row); shown+=1
   elif p.suffix.lower() in VIDEO_EXT:
    row=Gtk.ListBoxRow(); row.path=str(p); row.kind="video"
    try: size=p.stat().st_size/1_000_000; extra=f" · {size:.0f} MB" if size>=1 else f" · {size*1000:.0f} KB"
    except OSError: extra=""
    row.set_child(self.label("▪  "+p.name+extra,"body")); self.explist.append(row); shown+=1
  self.expinfo.set_text(f"{shown} items. Double-click a folder, click a video to select it." if shown else "No videos or folders here.")
 def exp_up(self):
  cur=Path(self.exppath.get_text().strip().strip('"').strip("'")).expanduser()
  parent=cur.parent
  if parent!=cur: self.exp_goto(str(parent))
 def exp_row_selected(self,_listbox,row):
  """Single click on a video selects it as footage; folders wait for a double click."""
  if row is None or getattr(row,"kind","")!="video": return
  self.exp_select(row.path)
 def exp_select(self,p):
  """Make one video the footage: remember it, open its folder in the browser and highlight the row."""
  p=Path(p)
  self.video_path=str(p)
  if p.parent.is_dir() and self.exppath.get_text()!=str(p.parent): self.exp_goto(str(p.parent))
  row=self.explist.get_first_child()
  while row is not None:
   if getattr(row,"path",None)==str(p): self.explist.select_row(row); break
   row=row.get_next_sibling()
  self.expinfo.set_text(f"Selected {p.name}. Ready to analyze.")
  self.status_set(f"Selected {p.name}. Hit Analyze when ready.")
 def exp_row_activated(self,_listbox,row):
  if row is not None and getattr(row,"kind","")=="dir": self.exp_goto(row.path)
 def field(self,caption,widget,expand=True):
  b=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=5); b.set_hexpand(expand)
  b.append(self.label(caption,"caption")); widget.set_hexpand(expand); b.append(widget); return b
 def logo_controls(self):
  """Logo picker: a local image burned into a corner of every reel, with position/size/opacity."""
  wrap=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=12)
  self.logothumb=Gtk.Picture(); self.logothumb.set_size_request(72,72); self.logothumb.set_content_fit(Gtk.ContentFit.CONTAIN)
  self.logothumb.set_valign(Gtk.Align.CENTER); self.logothumb.add_css_class("logothumb"); wrap.append(self.logothumb)
  col=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=8); col.set_hexpand(True)
  r=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=10)
  self.logo=Gtk.Entry(); self.logo.set_placeholder_text("Optional: choose an image or video"); self.logo.set_hexpand(True)
  self.logo.connect("changed",lambda _e:self.logo_note()); r.append(self.logo)
  b=Gtk.Button(label="Browse…"); b.set_tooltip_text("PNG, JPEG, WebP, GIF, or a video logo"); b.connect("clicked",self.browse_logo); r.append(b)
  b=Gtk.Button(label="Clear"); b.add_css_class("ghost"); b.connect("clicked",lambda _b:self.logo.set_text("")); r.append(b)
  col.append(r)
  opt=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=12)
  self.logopos=Gtk.DropDown.new_from_strings(["Top left","Top center","Top right","Bottom left","Bottom center","Bottom right"])
  pf=self.field("Logo position",self.logopos,False); pf.set_size_request(160,-1); opt.append(pf)
  self.logosize=Gtk.SpinButton.new_with_range(5,100,1); self.logosize.set_value(18); self.logosize.set_hexpand(False)
  self.logosize.set_tooltip_text("Logo width as a percentage of the frame.")
  sf=self.field("Logo size (% of width)",self.logosize,False); sf.set_size_request(160,-1); opt.append(sf)
  fw=Gtk.Button(label="Full width"); fw.add_css_class("ghost"); fw.set_valign(Gtk.Align.END)
  fw.set_tooltip_text("Stretch the logo across the full frame.")
  fw.connect("clicked",lambda _b:self.logosize.set_value(100)); opt.append(fw)
  self.logofade=Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL,0.05,1.0,0.01); self.logofade.set_value(0.9)
  self.logofade.set_hexpand(True); self.logofade.set_digits(2)
  self.logofade.set_tooltip_text("1.00 = solid logo.")
  opt.append(self.field("Logo opacity",self.logofade,True)); col.append(opt)
  chroma=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=12)
  self.logochroma=Gtk.DropDown.new_from_strings(["No key (logo already has transparency)","Auto-detect green / blue screen","Green screen","Blue screen","Magenta screen"])
  self.logochroma.set_selected(1)
  self.logochroma.set_tooltip_text("Removes the screen colour from a video logo.")
  self.logochroma.connect("notify::selected",lambda *_a:self.logo_note())
  cf=self.field("Video logo background",self.logochroma); cf.set_size_request(340,-1); chroma.append(cf)
  sp=Gtk.Box(); sp.set_hexpand(True); chroma.append(sp); col.append(chroma)
  self.logoinfo=self.label("No logo selected.","muted"); col.append(self.logoinfo)
  # A wrapping label next to a fixed-size thumbnail makes GTK's height-for-width request
  # inconsistent (it warns about overlapping widgets), so this line ellipsises instead.
  self.logoinfo.set_wrap(False); self.logoinfo.set_ellipsize(3); self.logoinfo.set_xalign(0)
  self.logothumb.set_valign(Gtk.Align.CENTER); self.logothumb.set_vexpand(False)
  wrap.append(col); self.logo_note(); return wrap
 def browse_logo(self,_button):
  d=Gtk.FileDialog(title="Choose a logo image or video")
  images=Gtk.FileFilter(); images.set_name("Images")
  for mime in ("image/png","image/jpeg","image/webp","image/bmp","image/gif","image/svg+xml"): images.add_mime_type(mime)
  for pattern in ("*.png","*.jpg","*.jpeg","*.webp","*.bmp","*.gif"): images.add_pattern(pattern)
  videos=Gtk.FileFilter(); videos.set_name("Video logos")
  for mime in ("video/mp4","video/quicktime","video/webm","video/x-matroska","video/x-msvideo"): videos.add_mime_type(mime)
  for pattern in ("*.mp4","*.mov","*.m4v","*.webm","*.mkv","*.avi"): videos.add_pattern(pattern)
  allf=Gtk.FileFilter(); allf.set_name("All files"); allf.add_pattern("*")
  filters=Gio.ListStore.new(Gtk.FileFilter); filters.append(images); filters.append(videos); filters.append(allf)
  d.set_filters(filters); d.set_default_filter(images); d.open(self.win,None,self.logo_chosen)
 def logo_chosen(self,d,result):
  try: path=d.open_finish(result).get_path() or ""
  except GLib.Error: return
  if path: self.logo.set_text(path)
 def logo_note(self):
  """Preview + validation for the logo in the field. Runs on every edit, so it stays cheap."""
  self.logo_stop_preview()
  path=self.logo.get_text().strip().strip('"').strip("'")
  if not path:
   self.logothumb.set_paintable(None); self.logoinfo.set_text("No logo selected."); return
  src=Path(path).expanduser()
  if not src.is_file():
   self.logothumb.set_paintable(None); self.logoinfo.set_text("File not found."); return
  if is_logo_video(src):
   return self.logo_video_note(src)
  try:
   pic=Gtk.Picture.new_for_filename(str(src)); pic.set_size_request(72,72); pic.set_content_fit(Gtk.ContentFit.CONTAIN)
   tex=pic.get_paintable()
   if tex is None: raise ValueError("no image decoded")
   w,h=tex.get_width(),tex.get_height()
  except Exception:
   self.logothumb.set_paintable(None); self.logoinfo.set_text(f"Can't read {src.name}. Use PNG, JPEG, WebP or GIF."); return
  self.logothumb.set_paintable(tex)
  self.logoinfo.set_text(f"{src.name} · {w}×{h} px · {src.stat().st_size/1024:.0f} KB")
 def logo_stop_preview(self):
  """Drop the animated preview before drawing a new one, so streams do not pile up."""
  media=getattr(self,"logomedia",None)
  if media is not None:
   try: media.pause()
   except Exception: pass
   self.logomedia=None
 def logo_video_note(self,src):
  """Animated logo: play it muted in the thumbnail and describe what will be keyed."""
  try:
   media=Gtk.MediaFile.new_for_filename(str(src))
   media.set_muted(True); media.set_loop(True); media.set_volume(0.0)
   media.play()
   self.logomedia=media; self.logothumb.set_paintable(media)
  except Exception:
   self.logomedia=None; self.logothumb.set_paintable(None)
  size=src.stat().st_size/1e6
  key=["off","auto","green","blue","magenta"][self.logochroma.get_selected()]
  ktxt={"off":"no key applied","auto":"auto-detecting the screen colour","green":"green screen removed",
        "blue":"blue screen removed","magenta":"magenta screen removed"}[key]
  self.logoinfo.set_text(f"{src.name} · video logo · {size:.1f} MB · loops for the whole reel · {ktxt}")
 def logo_args(self):
  """Logo CLI arguments for cut.py, or an error message when the chosen file is unusable."""
  path=self.logo.get_text().strip().strip('"').strip("'")
  if not path: return [],None
  src=Path(path).expanduser()
  if not src.is_file(): return None,f"Logo file not found: {src}. Browse again or clear the logo field."
  pos=["top-left","top-center","top-right","bottom-left","bottom-center","bottom-right"][self.logopos.get_selected()]
  chroma=["off","auto","green","blue","magenta"][self.logochroma.get_selected()]
  return ["--logo",str(src),"--logo-pos",pos,"--logo-size",f"{self.logosize.get_value():.0f}",
          "--logo-opacity",f"{round(self.logofade.get_value(),2):.2f}","--logo-chroma",chroma],None
 def editor(self):
  wrap=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=16); wrap.set_margin_top(6); wrap.set_margin_bottom(12)
  left=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=0); left.set_hexpand(True); left.set_size_request(440,-1)
  stack=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=16)
  f,box=self.card("Layout","",3)
  self.layout=Gtk.DropDown.new_from_strings(["Blur background","Fill / crop","Facecam"])
  self.layout.set_tooltip_text("Blur: blurred bars fill the extra space. Fill: crop to fill the frame. Facecam: frame the in-game camera.")
  box.append(self.layout)
  self.fitmoment=Gtk.CheckButton(label="Keep whole moments, even if longer than the reel")
  self.fitmoment.set_tooltip_text("Off: reels are cut to the reel length. On: longer moments play in full.")
  box.append(self.fitmoment); f.set_valign(Gtk.Align.START); stack.append(f)
  f,box=self.card("Background music","")
  r=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
  self.music=Gtk.Entry(); self.music.set_placeholder_text("Choose a music file (optional)")
  r.append(self.music)
  b=Gtk.Button(label="Browse"); b.set_valign(Gtk.Align.END); b.connect("clicked",self.browse_music); r.append(b)
  b=Gtk.Button(label="Library"); b.add_css_class("primary"); b.set_valign(Gtk.Align.END); b.set_tooltip_text("Free CC0 / CC BY music"); b.connect("clicked",lambda _b:self.show_music_library()); r.append(b); box.append(r)
  self.musicinfo=self.label("No music selected.","muted"); box.append(self.musicinfo)
  lvl=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=12)
  self.musiclevel=Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL,0,0.5,0.01); self.musiclevel.set_value(0.12); self.musiclevel.set_hexpand(True)
  self.musiclevel.set_digits(2); self.musiclevel.set_tooltip_text("Music volume under the clip's audio.")
  lvl.append(self.field("Music level",self.musiclevel))
  self.musicduck=Gtk.CheckButton(label="Duck under speech"); self.musicduck.set_active(True); self.musicduck.set_valign(Gtk.Align.END)
  self.musicduck.set_tooltip_text("Music gets quieter when the clip has sound."); lvl.append(self.musicduck); box.append(lvl)
  f.set_valign(Gtk.Align.START); stack.append(f)
  f,box=self.card("Logo","")
  box.append(self.logo_controls()); f.set_valign(Gtk.Align.START); stack.append(f)
  f,box=self.card("AI drafts","Captions are drafted with local Ollama, or with a Groq API key.")
  self.ai=Gtk.CheckButton(label="Draft captions with AI"); self.ai.set_active(True); box.append(self.ai)
  r=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=12)
  self.aiprovider=Gtk.DropDown.new_from_strings(["Ollama (local)","Groq (cloud)"])
  self.aiprovider.set_tooltip_text("Ollama runs on this computer. Groq runs in the cloud with your API key.")
  pf=self.field("Provider",self.aiprovider,False); pf.set_size_request(180,-1); r.append(pf)
  self.aimodel=Gtk.Entry(); self.aimodel.set_text("qwen3-fast:latest"); self.aimodel.set_hexpand(True)
  self.aimodel.set_tooltip_text("Ollama: e.g. qwen3-fast:latest. Groq: e.g. llama-3.3-70b-versatile")
  r.append(self.field("Model",self.aimodel)); box.append(r)
  r=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
  self.aikey=Gtk.Entry(); self.aikey.set_placeholder_text("Groq API key (gsk_…)"); self.aikey.set_hexpand(True)
  self.aikey.set_visibility(False)
  r.append(self.field("Groq API key",self.aikey))
  show=Gtk.ToggleButton(label="Show"); show.set_valign(Gtk.Align.END)
  show.connect("toggled",lambda _b:self.aikey.set_visibility(_b.get_active())); r.append(show)
  self.airev=Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN,transition_duration=250,reveal_child=False)
  self.airev.set_child(r); box.append(self.airev)
  self.aiinfo=self.label("Ollama selected. Get it at ollama.com, then pull a model.","muted"); box.append(self.aiinfo)
  self.aiprovider.connect("notify::selected",self._ai_provider_changed)
  self.aimodel.connect("changed",self._ai_save_cfg)
  self.aikey.connect("changed",self._ai_save_cfg)
  cfg=self._ai_load_cfg(); ai=cfg.get("ai",{})
  if ai.get("provider")=="groq": self.aiprovider.set_selected(1)
  if ai.get("model"): self.aimodel.set_text(ai["model"])
  if ai.get("groq_key"): self.aikey.set_text(ai["groq_key"])
  f.set_valign(Gtk.Align.START); stack.append(f)
  lsc=Gtk.ScrolledWindow(); lsc.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC); lsc.set_vexpand(True); lsc.set_child(stack); lsc.add_css_class("column"); self.settings_scroll=lsc
  left.append(lsc); wrap.append(left)

  right=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=10); right.set_hexpand(True); right.set_size_request(400,-1)
  head=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
  head.append(self.label("Moments","section")); sp=Gtk.Box(); sp.set_hexpand(True); head.append(sp)
  b=Gtk.Button(label="Select all"); b.add_css_class("tiny"); b.connect("clicked",lambda _b:self.select_all(True)); head.append(b)
  b=Gtk.Button(label="Clear"); b.add_css_class("tiny"); b.connect("clicked",lambda _b:self.select_all(False)); head.append(b)
  right.append(head)
  self.moments=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=8)
  empty=GlassFrame(); empty.add_css_class("card"); eb=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=6)
  eb.set_margin_top(26); eb.set_margin_bottom(26); eb.set_margin_start(20); eb.set_margin_end(20)
  eb.append(self.label("No moments yet","section")); eb.append(self.label("Analyze a video on the Discover tab first.","muted"))
  empty.set_child(eb); self.moments.append(empty)
  msc=Gtk.ScrolledWindow(); msc.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC); msc.set_vexpand(True); msc.set_child(self.moments); msc.add_css_class("column"); self.moments_scroll=msc
  right.append(msc)
  r=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
  spacer=Gtk.Box(); spacer.set_hexpand(True); r.append(spacer)
  ob=Gtk.Button(label="Open folder"); ob.set_tooltip_text("Open the folder holding the rendered clips in your file manager")
  ob.connect("clicked",lambda _b:self.open_output_folder()); r.append(ob)
  b=Gtk.Button(label="Render selected reels"); b.add_css_class("primary"); b.connect("clicked",lambda _b:self.render()); r.append(b)
  right.append(r); wrap.append(right); return wrap
 def about(self):
  p=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=16); p.set_margin_top(6); p.set_margin_bottom(10)
  hero=Gtk.Frame(); hero.add_css_class("card"); hb=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=20)
  hb.set_margin_top(22); hb.set_margin_bottom(22); hb.set_margin_start(22); hb.set_margin_end(22)
  if APP_ICON_72.exists():
   mk=Gtk.Picture.new_for_filename(str(APP_ICON_72)); mk.set_size_request(84,84)
   mk.set_content_fit(Gtk.ContentFit.CONTAIN); mk.set_valign(Gtk.Align.CENTER); hb.append(mk)
  txt=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=6); txt.set_hexpand(True); txt.set_valign(Gtk.Align.CENTER)
  head=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=10); head.set_valign(Gtk.Align.CENTER)
  head.append(self.label("Project Berry","headline"))
  ver=Gtk.Label(label=f"v{APP_VERSION}"); ver.add_css_class("chip"); ver.set_valign(Gtk.Align.CENTER); head.append(ver)
  txt.append(head)
  txt.append(self.label("Find the moment. Make the reel.","intro"))
  links=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=4); links.set_valign(Gtk.Align.CENTER)
  studio=Gtk.LinkButton(uri=STUDIO_URL,label="Website"); studio.add_css_class("link"); links.append(studio)
  gh=Gtk.LinkButton(uri=GITHUB_URL,label=f"GitHub {GITHUB_HANDLE}"); gh.add_css_class("link")
  gh.set_tooltip_text("Open the GitHub profile in your browser"); links.append(gh)
  txt.append(links); hb.append(txt)
  if STUDIO_MARK.exists():
   smark=Gtk.Picture.new_for_filename(str(STUDIO_MARK)); smark.set_size_request(96,96)
   smark.set_content_fit(Gtk.ContentFit.CONTAIN); smark.set_valign(Gtk.Align.CENTER); smark.set_halign(Gtk.Align.CENTER)
   smark.set_tooltip_text(f"built by {STUDIO}"); hb.append(smark)
  hero.set_child(hb); p.append(hero)
  f,b=self.card("What it does")
  for t,d in [("Analyze","Your video is transcribed and scored to rank its strongest moments."),
              ("Create","Turn moments into vertical 1080 × 1920 reels with burned-in captions."),
              ("Polish","Add your logo, licensed music and AI-drafted hooks with Ollama or Groq."),
              ("Folders","Watch a folder and process every new video automatically, up to your daily target."),
              ("YouTube","Pull fresh GTA VI videos with yt-dlp and turn them into reels, within your daily targets.")]:
   row=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=16)
   lead=self.label(t,"section"); lead.set_size_request(100,-1); lead.set_valign(Gtk.Align.START); row.append(lead)
   row.append(self.label(d,"body")); b.append(row)
  p.append(f)
  f,b=self.card("Local first")
  b.append(self.label("Everything runs on this computer. No account, no upload, no telemetry. Your footage and your reels never leave it.","body"))
  p.append(f)
  f,b=self.card("Details")
  for k,widget in [("Version",self.label(APP_VERSION,"body")),
                   ("Saves reels to",self._link(f"file://{JOBS}",str(JOBS),"Open the reels folder")),
                   ("AI drafts",self._ai_links()),
                   ("Built by",self._link(STUDIO_URL,f"{STUDIO} · {STUDIO_URL}"))]:
   row=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=16)
   klab=self.label(k,"caption"); klab.set_size_request(150,-1); klab.set_valign(Gtk.Align.CENTER); row.append(klab)
   widget.set_valign(Gtk.Align.CENTER); row.append(widget); b.append(row)
  p.append(f)
  f,b=self.card("Updates","Berry checks GitHub for new releases. It never installs anything by itself.")
  self.updstat=self.label("Not checked yet.","muted"); b.append(self.updstat)
  r=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
  b2=Gtk.Button(label="Check now"); b2.set_tooltip_text("Look for a newer release on GitHub"); b2.connect("clicked",self.update_check); r.append(b2)
  self.updlink=self._link(UPDATE_PAGE,"Open the releases page","Download the latest AppImage from GitHub")
  self.updlink.set_sensitive(False)
  r.append(self.updlink)
  b.append(r)
  p.append(f)
  f,b=self.card("Credits")
  for k,uri,txt in [("Video downloads","https://github.com/yt-dlp/yt-dlp","yt-dlp"),
                    ("Transcription","https://github.com/SYSTRAN/faster-whisper","faster-whisper"),
                    ("Media engine","https://ffmpeg.org","ffmpeg"),
                    ("Interface","https://gtk.org","GTK 4")]:
   row=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=16)
   klab=self.label(k,"caption"); klab.set_size_request(150,-1); klab.set_valign(Gtk.Align.CENTER); row.append(klab)
   lb=self._link(uri,txt); lb.set_valign(Gtk.Align.CENTER); row.append(lb); b.append(row)
  p.append(f)
  return p
 def _link(self,uri,label,tip=None):
  lb=Gtk.LinkButton(uri=uri,label=label); lb.add_css_class("link")
  if tip: lb.set_tooltip_text(tip)
  return lb
 def _ai_links(self):
  box=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=10)
  box.append(self._link("https://ollama.com","Ollama","ollama.com"))
  box.append(self._link("https://console.groq.com","Groq","console.groq.com"))
  lab=self.label("optional","muted"); box.append(lab)
  return box
 def css(self):
  css=b"""
  window { font-family: "Manrope", "Inter", "Cantarell", "Noto Sans", "Segoe UI", sans-serif; color: #f5f5f7; background-color: rgba(15,16,19,0.55); background-image: none; border-radius: 17px; border: 1px solid rgba(255,255,255,0.20); }
  window.background, window.csd { background-color: rgba(15,16,19,0.55); background-image: none; }
  .approot { background: transparent; }
  headerbar, headerbar.appbar { background-color: #131318; background-image: none; border: none; border-bottom: 1px solid rgba(255,255,255,0.10); border-radius: 17px 17px 0 0; min-height: 0px; padding: 6px 12px 6px 14px; }
  headerbar windowcontrols button { min-height: 26px; min-width: 26px; padding: 0; border-radius: 50%; background: rgba(255,255,255,0.14); border: none; box-shadow: inset 0 1px 0 rgba(255,255,255,0.30); color: #ffffff; }
  headerbar windowcontrols button:hover { background: rgba(255,255,255,0.26); }
  headerbar windowcontrols button:active { background: rgba(255,255,255,0.36); }
  .eyebrow { color: #fb7185; font-size: 9.5px; font-weight: 800; letter-spacing: 2.0px; }
  .brand { color: #ffffff; font-size: 15.5px; font-weight: 700; }
  .headline { color: #ffffff; font-size: 23px; font-weight: 700; }
  .intro { color: rgba(235,235,245,0.72); font-size: 13px; }
  .section { color: #ffffff; font-size: 14px; font-weight: 700; }
  .body { color: rgba(242,242,247,0.92); font-size: 12.5px; }
  .muted { color: rgba(235,235,245,0.66); font-size: 11.5px; }
  .caption { color: rgba(235,235,245,0.55); font-size: 10.5px; font-weight: 700; letter-spacing: 1.1px; }
  .chip { color: rgba(235,235,245,0.80); font-size: 10.5px; font-weight: 600; background: rgba(255,255,255,0.10); border: 1px solid rgba(255,255,255,0.18); border-radius: 999px; padding: 1px 9px; }
  .logothumb { background: rgba(0,0,0,0.28); border: 1px solid rgba(255,255,255,0.16); border-radius: 12px; padding: 4px; min-width: 64px; min-height: 64px; }
  listbox.explorer { background: transparent; }
  listbox.explorer row { background: transparent; color: #eef0f4; border-radius: 10px; padding: 3px 10px; margin: 0; }
  listbox.explorer row:hover { background: rgba(255,255,255,0.10); }
  listbox.explorer row:active { background: rgba(255,255,255,0.16); }
  listbox.explorer row:selected { background: rgba(10,132,255,0.42); color: #ffffff; }
  listbox.explorer row label { color: inherit; }
  .livechip { color: #ffd7dd; background: rgba(225,29,72,0.30); border: 1px solid rgba(251,113,133,0.55); border-radius: 999px; font-size: 10px; font-weight: 800; letter-spacing: 1.1px; padding: 2px 8px; }
  .step { color: #fecdd3; background: rgba(251,113,133,0.16); border: 1px solid rgba(251,113,133,0.32); border-radius: 999px; font-size: 10.5px; font-weight: 800; min-width: 20px; min-height: 20px; }
  frame { background: transparent; border: none; }
  .card { background-color: rgba(255,255,255,0.07); background-image: linear-gradient(180deg, rgba(255,255,255,0.18) 0%, rgba(255,255,255,0.06) 50%, rgba(255,255,255,0.0) 50%, rgba(0,0,0,0.05) 100%); border: 1px solid rgba(255,255,255,0.22); border-top-color: rgba(255,255,255,0.46); border-radius: 20px; box-shadow: 0 16px 40px rgba(0,0,0,0.30), inset 0 1px 0 rgba(255,255,255,0.28); }
  .glassbar { background-color: rgba(255,255,255,0.07); background-image: linear-gradient(180deg, rgba(255,255,255,0.16) 0%, rgba(255,255,255,0.04) 100%); border: 1px solid rgba(255,255,255,0.18); border-radius: 16px; box-shadow: inset 0 1px 0 rgba(255,255,255,0.28), 0 10px 30px rgba(0,0,0,0.26); }
  .statuspill { border-radius: 999px; padding: 4px 14px; font-size: 12px; font-weight: 600; background-color: rgba(255,255,255,0.07); color: rgba(235,235,245,0.85); }
  .statuspill.st-busy { background-color: rgba(10,132,255,0.32); color: #ffffff; }
  .statuspill.st-ok { background-color: rgba(52,211,153,0.18); color: #b9f5d9; }
  .statuspill.st-err { background-color: rgba(225,29,72,0.26); color: #ffd7dd; }
  stackswitcher.nav { background-color: rgba(255,255,255,0.08); border: 1px solid rgba(255,255,255,0.20); border-radius: 999px; padding: 2px; box-shadow: inset 0 1px 2px rgba(0,0,0,0.24), inset 0 -1px 0 rgba(255,255,255,0.08); }
  stackswitcher.nav button { min-height: 27px; border-radius: 999px; padding: 0 16px; margin: 0 1px; background: transparent; border: none; box-shadow: none; color: rgba(235,235,245,0.68); font-weight: 600; font-size: 12.5px; }
  stackswitcher.nav button:hover { background: rgba(255,255,255,0.09); color: #ffffff; }
  stackswitcher.nav button:checked { background-color: rgba(255,255,255,0.22); background-image: linear-gradient(180deg, rgba(255,255,255,0.36) 0%, rgba(255,255,255,0.14) 49%, rgba(255,255,255,0.04) 50%, rgba(255,255,255,0.0) 100%); color: #ffffff; box-shadow: inset 0 0 0 1px rgba(255,255,255,0.28), 0 2px 6px rgba(0,0,0,0.30); }
  entry, spinbutton, dropdown > button { background-color: rgba(0,0,0,0.24); background-image: linear-gradient(180deg, rgba(0,0,0,0.10) 0%, rgba(0,0,0,0.0) 100%); color: #f5f5f7; border: 1px solid rgba(255,255,255,0.16); border-radius: 11px; min-height: 36px; caret-color: #0a84ff; box-shadow: inset 0 1px 3px rgba(0,0,0,0.26); }
  entry { padding: 0 12px; }
  entry:focus, spinbutton:focus-within, dropdown > button:focus { border-color: #0a84ff; box-shadow: inset 0 1px 3px rgba(0,0,0,0.18), 0 0 0 3px rgba(10,132,255,0.36); }
  entry placeholder { color: rgba(235,235,245,0.35); }
  entry > text selection, spinbutton > text selection, text selection { background-color: rgba(10,132,255,0.45); color: #ffffff; }
  spinbutton { padding: 0 2px 0 12px; }
  spinbutton > text { background: transparent; }
  spinbutton > button { background: transparent; border: none; box-shadow: none; border-radius: 8px; }
  spinbutton > button:hover { background: rgba(255,255,255,0.10); }
  dropdown > button { padding: 0 6px 0 12px; }
  button { min-height: 36px; padding: 0 14px; border-radius: 11px; background-color: rgba(255,255,255,0.10); background-image: linear-gradient(180deg, rgba(255,255,255,0.28) 0%, rgba(255,255,255,0.12) 49%, rgba(255,255,255,0.03) 50%, rgba(255,255,255,0.0) 100%); border: 1px solid rgba(255,255,255,0.22); border-top-color: rgba(255,255,255,0.44); color: #ffffff; font-weight: 600; font-size: 12.5px; box-shadow: inset 0 1px 0 rgba(255,255,255,0.24), 0 2px 8px rgba(0,0,0,0.20); }
  button:hover { background-color: rgba(255,255,255,0.18); }
  button:active { background-color: rgba(255,255,255,0.30); background-image: none; box-shadow: inset 0 2px 8px rgba(0,0,0,0.26); }
  button:focus { outline: none; box-shadow: inset 0 0 0 2px rgba(10,132,255,0.85), 0 2px 8px rgba(0,0,0,0.20); }
  button:focus:not(:checked) { background-color: rgba(255,255,255,0.10); }
  button.primary:focus:not(:checked) { background-color: #0a84ff; }
  stackswitcher.nav button:focus { box-shadow: inset 0 0 0 2px rgba(10,132,255,0.65); }
  stackswitcher.nav button:focus:not(:checked) { background: transparent; }
  button.primary { background-color: #0a84ff; background-image: linear-gradient(180deg, rgba(255,255,255,0.36) 0%, rgba(255,255,255,0.16) 49%, rgba(255,255,255,0.03) 50%, rgba(0,0,0,0.08) 100%); border: 1px solid rgba(0,62,148,0.85); border-top-color: rgba(160,210,255,0.85); color: #ffffff; font-weight: 700; box-shadow: inset 0 1px 0 rgba(255,255,255,0.40), 0 6px 18px rgba(10,132,255,0.34); }
  button.primary:hover { background-color: #2a94ff; }
  button.primary:active { background-color: #0a6fe0; background-image: none; }
  button.copied { background-color: rgba(52,211,153,0.18); border-color: rgba(52,211,153,0.50); color: #b9f5d9; }
  button.ghost { background-color: rgba(255,255,255,0.07); }
  button.tiny { min-height: 26px; padding: 0 10px; font-size: 11.5px; border-radius: 9px; }
  button.stopbtn { min-height: 26px; padding: 0 10px; font-size: 11.5px; }
  button.link { background: transparent; border: none; box-shadow: none; color: #6db2ff; min-height: 26px; padding: 0 6px; font-weight: 600; font-size: 12px; }
  button.link:hover { color: #a4ccff; background: rgba(10,132,255,0.14); border-radius: 8px; }
  button.flat { background-color: rgba(255,255,255,0.08); border: 1px solid rgba(255,255,255,0.14); border-radius: 9px; }
  checkbutton { color: #f2f2f7; font-size: 12px; }
  checkbutton check { background-color: rgba(255,255,255,0.14); border: 1px solid rgba(255,255,255,0.36); border-radius: 6px; box-shadow: inset 0 1px 2px rgba(0,0,0,0.22); }
  checkbutton check:checked { background-color: #0a84ff; background-image: linear-gradient(180deg, rgba(255,255,255,0.30) 0%, rgba(255,255,255,0.10) 49%, rgba(0,0,0,0.0) 50%, rgba(0,0,0,0.10) 100%); border-color: rgba(255,255,255,0.42); color: #ffffff; box-shadow: 0 2px 8px rgba(10,132,255,0.40); }
  spinner { color: rgba(255,255,255,0.85); }
  popover { background-color: rgba(31,32,37,0.92); border-radius: 14px; border: 1px solid rgba(255,255,255,0.16); box-shadow: 0 18px 44px rgba(0,0,0,0.42); color: #f5f5f7; }
  popover > contents, popover > arrow { background: transparent; }
  popover listview, popover list, popover viewport, popover scrolledwindow { background: transparent; }
  popover row { border-radius: 10px; padding: 6px 10px; color: #f5f5f7; }
  popover row:hover { background: rgba(255,255,255,0.10); }
  popover row:selected, popover row.activatable:selected { background: rgba(10,132,255,0.38); }
  popover.glasspop, popover.glasspop > contents, popover.glasspop > arrow { background: transparent; border: none; box-shadow: none; }
  scrolledwindow, viewport, .page, .column { background: transparent; }
  scrolledwindow undershoot.top, scrolledwindow undershoot.bottom { background-image: none; background-color: transparent; border: none; box-shadow: none; }
  scrollbar { background: transparent; border: none; }
  scrollbar slider { background: rgba(255,255,255,0.18); border-radius: 999px; min-width: 6px; min-height: 28px; }
  scrollbar slider:hover { background: rgba(255,255,255,0.30); }
  scale trough { background-color: rgba(255,255,255,0.26); background-image: none; border-radius: 999px; min-height: 4px; border: none; box-shadow: inset 0 1px 1px rgba(0,0,0,0.18); }
  scale highlight { background-color: rgba(255,255,255,0.95); border-radius: 999px; }
  scale slider { background-color: #ffffff; background-image: linear-gradient(180deg, #ffffff 0%, #ececf1 100%); border: none; border-radius: 999px; margin: -10px; box-shadow: 0 2px 7px rgba(0,0,0,0.32), 0 0 0 0.5px rgba(0,0,0,0.12); }
  switch { min-width: 50px; min-height: 30px; border-radius: 999px; padding: 2px; background-color: rgba(120,120,128,0.42); background-image: none; border: none; box-shadow: inset 0 0 0 1px rgba(0,0,0,0.14), inset 0 1px 3px rgba(0,0,0,0.22); }
  switch:checked { background-color: #30d158; background-image: linear-gradient(180deg, rgba(255,255,255,0.22) 0%, rgba(255,255,255,0.0) 100%); box-shadow: 0 2px 10px rgba(48,209,88,0.38); }
  switch > slider { min-width: 26px; min-height: 26px; border-radius: 50%; margin: 0; background-color: #ffffff; background-image: linear-gradient(180deg, #ffffff 0%, #ececf1 100%); border: none; box-shadow: 0 3px 7px rgba(0,0,0,0.30), 0 1px 1px rgba(0,0,0,0.16); }
  switch > image { opacity: 0; }
  """
  provider=Gtk.CssProvider(); provider.load_from_data(css); Gtk.StyleContext.add_provider_for_display(Gtk.Widget.get_display(self.win),provider,Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
 def status_set(self,text,busy=None):
  if busy is not None: self.busy=busy; self.spinner.set_spinning(busy)
  self.status.set_text(text)
  self._fade_in(self.status)
  low=text.lower()
  cls="st-err" if ("failed" in low or low.startswith("stopped") or "error" in low) else ("st-ok" if (text=="Done." or low.startswith(("automation finished","rendered","ranked"))) else "")
  if self.busy: cls="st-busy"
  for c in ("st-busy","st-ok","st-err"): self.status.remove_css_class(c)
  if cls: self.status.add_css_class(cls)
  self.stoprev.set_reveal_child(bool(self.busy))
 def _fade_in(self,widget,ms=150):
  """Quick opacity fade for status text changes, so the bar feels alive."""
  widget.set_opacity(0.2); steps=4
  def tick(n=[0]):
   n[0]+=1; widget.set_opacity(0.2+0.8*n[0]/steps)
   return n[0]<steps
  GLib.timeout_add(max(1,ms//steps),tick)
 def _open_ready(self,on):
  self.openbtn.set_sensitive(on); self.openrev.set_reveal_child(on); return GLib.SOURCE_REMOVE
 def open_path(self,path,log=True):
  """Open a file or folder with the desktop's default handler. True when it was handed off."""
  target=Path(path).expanduser()
  if not target.exists():
   self.status_set(f"Nothing to open yet: {target.name} was not rendered."); return False
  try:
   launcher=Gtk.FileLauncher(); launcher.set_file(Gio.File.new_for_commandline_arg(str(target)))
   launcher.launch(self.win,None,self._open_done,str(target)); return True
  except (GLib.Error,AttributeError):
   # Gtk 4.6 and earlier have no FileLauncher: fall back to the system opener.
   try:
    if IS_WIN: os.startfile(target)  # noqa: S606 (a path the user just picked)
    elif sys.platform=="darwin": subprocess.Popen(["open",str(target)])
    else: subprocess.Popen(["xdg-open",str(target)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
   except OSError as e:
    self.status_set(f"Could not open {target.name}: {e}"); return False
   if log: self.status_set(f"Opened {target.name}.")
   return True
 def _open_done(self,launcher,result,target):
  try: launcher.launch_finish(result)
  except GLib.Error as e: self.status_set(f"Could not open {Path(target).name}: {e.message}")
  else: self.status_set(f"Opened {Path(target).name}.")
  return GLib.SOURCE_REMOVE
 def open_last(self):
  """Open the most recently written clip (or folder) from the last render."""
  recent=getattr(self,"last_output",None)
  if not recent or not Path(recent).exists():
   return self.open_output_folder()
  return self.open_path(recent)
 def open_output_folder(self):
  """Open (or reveal) the job's edits folder where rendered reels are written."""
  if not self.job: return self.status_set(f"Analyze a video first; its reels will appear in {JOBS}/<job>/edits.")
  edits=self.job/"edits"
  if not edits.is_dir(): return self.status_set(f"No renders yet in {edits}. Render a reel first.")
  return self.open_path(edits)
 def reveal_path(self,path):
  """Show a file or folder in the desktop file manager (selects the file)."""
  target=Path(path).expanduser()
  if not target.exists(): return self.status_set(f"Not found: {target.name}")
  try:
   launcher=Gtk.FileLauncher(); launcher.set_file(Gio.File.new_for_commandline_arg(str(target)))
   launcher.open_containing_folder(self.win,None,self._reveal_done,str(target)); return True
  except (GLib.Error,AttributeError):
   try:
    if IS_WIN: subprocess.Popen(["explorer",f"/select,{target}"])
    elif sys.platform=="darwin": subprocess.Popen(["open","-R",str(target)])
    else: subprocess.Popen(["xdg-open",str(target if target.is_dir() else target.parent)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
   except OSError as e:
    self.status_set(f"Could not show {target.name}: {e}"); return False
   return True
 def _reveal_done(self,launcher,result,target):
  try: launcher.open_containing_folder_finish(result)
  except GLib.Error as e: self.status_set(f"Could not show {Path(target).name}: {e.message}")
  else: self.status_set(f"Showed {Path(target).name} in the file manager.")
  return GLib.SOURCE_REMOVE
 def run_bg(self,title,fn):
  if getattr(self,"auto_running",False): return self.status_set("Automation is running. Stop it first.")
  if self.busy: return self.status_set("Another task is running. Wait for it or stop it first.")
  self.status_set(title,True)
  def work():
   try: GLib.idle_add(self.done,fn(),None)
   except Exception as e: GLib.idle_add(self.done,None,str(e))
  threading.Thread(target=work,daemon=True).start()
 def done(self,result,error):
  self.status_set(error or result or "Done.",False)
  if error and not error.startswith("Stopped:"): Gtk.AlertDialog(message="Task failed",detail=error).show(self.win)
  return GLib.SOURCE_REMOVE
 def command(self,args,progress=None):
  if not PYTHON.exists(): raise RuntimeError(f"Project Python missing: {PYTHON}; set CLIP_DESK_PYTHON.")
  env=os.environ.copy(); env["CLIP_DESK_HOME"]=str(ROOT)
  env["PYTHONUTF8"]="1"; env["PYTHONIOENCODING"]="utf-8"
  flags=CREATE_NO_WINDOW
  if IS_WIN: flags |= subprocess.CREATE_NEW_PROCESS_GROUP
  self.process=subprocess.Popen(args,cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding="utf-8",errors="replace",creationflags=flags); output=[]
  for line in self.process.stdout:
   line=line.rstrip(); output.append(line); output=output[-60:]
   if progress: progress(line)
  code=self.process.wait(); self.process=None; stopped=getattr(self,"stopped",False); self.stopped=False
  if code:
   if stopped: raise RuntimeError("Stopped: task ended by you. Partial download data is kept and resumes on retry.")
   raise RuntimeError("\n".join(output[-20:]) or f"Command failed with {code}")
  return "\n".join(output[-15:])

 def browse_music(self,_button):
  d=Gtk.FileDialog(title="Choose licensed local background music"); d.open(self.win,None,self.music_chosen)
 def music_chosen(self,d,result):
  try: self.music.set_text(d.open_finish(result).get_path() or "")
  except GLib.Error: pass
  self.music_note(self.music.get_text().strip())
 def music_note(self,path):
  """Show what is known about the chosen track, from the library record if there is one."""
  if not path: return self.musicinfo.set_text("No track chosen.")
  record=Path(path).parent/"license.json"
  if record.is_file():
   try:
    data=json.loads(record.read_text(encoding="utf-8"))
    return self.musicinfo.set_text(f"{data.get('license','License unknown')} · {data.get('note','')} · credit: {data.get('artist') or 'unknown'}")
   except (OSError,json.JSONDecodeError): pass
  self.musicinfo.set_text("Local file. Make sure you're allowed to use it.")
 def show_music_library(self):
  """Free music panel: search two keyless catalogs, preview the credit, download."""
  win=Gtk.Window(transient_for=self.win,modal=True,title="Free music library"); win.set_default_size(760,620)
  outer=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=10); outer.set_margin_top(16); outer.set_margin_bottom(16); outer.set_margin_start(18); outer.set_margin_end(18)
  outer.append(self.label("Free background music","headline"))
  outer.append(self.label("CC0 / CC BY tracks from Wikimedia Commons and ccMixter. Paste the credit shown with each track.","muted"))
  row=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
  entry=Gtk.Entry(); entry.set_placeholder_text("lofi hip hop, dark ambient, synthwave…"); entry.set_hexpand(True); row.append(entry)
  srclist=Gtk.DropDown.new_from_strings(["Both catalogs","Wikimedia Commons","ccMixter"]); row.append(srclist)
  sa=Gtk.CheckButton(label="Include CC BY-SA"); sa.set_tooltip_text("Share-alike: your reel must carry the same license. Off by default."); row.append(sa)
  go=Gtk.Button(label="Search"); go.add_css_class("primary"); row.append(go); outer.append(row)
  results=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=8)
  sc=Gtk.ScrolledWindow(); sc.set_child(results); sc.set_vexpand(True); results.append(self.label("Search to see tracks.","muted")); outer.append(sc)
  status=self.label("","muted"); outer.append(status)
  credits=Gtk.Button(label="Rebuild CREDITS.txt"); outer.append(credits)
  def run_search(*_a):
   query=entry.get_text().strip()
   if not query: return status.set_text("Type a style or mood first.")
   sources=["commons","ccmixter"] if srclist.get_selected()==0 else (["commons"] if srclist.get_selected()==1 else ["ccmixter"])
   def work():
    tracks,errors=music.search(query,12,sources,sa.get_active())
    def paint():
     while child:=results.get_first_child(): results.remove(child)
     if not tracks: results.append(self.label("Nothing found. Try a broader search.","muted"))
     for t in tracks: results.append(self.track_row(t,win))
     note=f"{len(tracks)} track(s)." + (" "+" ".join(errors) if errors else "")
     status.set_text(note)
     return GLib.SOURCE_REMOVE
    GLib.idle_add(paint)
   status.set_text("Searching…"); threading.Thread(target=work,daemon=True).start()
  go.connect("clicked",run_search); entry.connect("activate",run_search)
  def rebuild(*_a):
   def work():
    text=music.merge_credits(); GLib.idle_add(status.set_text,f"Credits rebuilt: {music.LIBRARY/'CREDITS.txt'}"
    )
    return GLib.SOURCE_REMOVE
   threading.Thread(target=work,daemon=True).start()
  credits.connect("clicked",rebuild)
  # Same frosted-glass shell as the main window: wallpaper under, content overlay.
  bd=GlassBackdrop(); win.backdrop=bd
  ov=Gtk.Overlay(); ov.set_child(bd); ov.add_overlay(outer); ov.set_measure_overlay(outer,True)
  win.set_child(ov); self.libwin=win; win.present()
 def track_row(self,track,parent):
  """One search hit with license, credit and a download button."""
  f=GlassFrame(); f.add_css_class("card"); r=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=12)
  r.set_margin_top(10); r.set_margin_bottom(10); r.set_margin_start(12); r.set_margin_end(12)
  d=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=4); d.set_hexpand(True)
  head=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
  head.append(self.label(track["title"][:70],"section"))
  mins=f"{int(track['duration'])//60}:{int(track['duration'])%60:02d}" if track.get("duration") else "?:??"
  chip=Gtk.Label(label=mins); chip.add_css_class("chip"); head.append(chip)
  lic=Gtk.Label(label=f"{track['license']}"); lic.add_css_class("chip"); head.append(lic)
  d.append(head)
  d.append(self.label(track.get("note",""),"muted"))
  d.append(self.label(track.get("attribution",""),"muted"))
  r.append(d)
  use=Gtk.Button(label="Download"); use.add_css_class("primary"); use.set_valign(Gtk.Align.CENTER); r.append(use)
  def do_fetch(_b):
   use.set_sensitive(False); use.set_label("Working…")
   def work():
    try:
     entry_record=music.fetch(track)
     def finish():
      self.music.set_text(entry_record["file"]); self.music_note(entry_record["file"])
      use.set_label("In library"); parent.close(); return GLib.SOURCE_REMOVE
     GLib.idle_add(finish)
    except RuntimeError as e:
     def fail():
      use.set_label("Retry"); use.set_sensitive(True); Gtk.AlertDialog(message="Download failed",detail=str(e)).show(self.win); return GLib.SOURCE_REMOVE
     GLib.idle_add(fail)
   threading.Thread(target=work,daemon=True).start()
  use.connect("clicked",do_fetch); f.set_child(r); return f
 def analyze(self):
  source=Path(self.video_path).expanduser() if getattr(self,"video_path","") else Path("")
  if not source.is_file(): return self.status_set("Pick a video first. Click one in the Choose footage browser.")
  count=bounded_clip_count(self.count.get_value_as_int())
  minutes=0 if self.scanall.get_active() else max(5,min(480,self.minutes.get_value_as_int()))
  window="the whole video" if minutes==0 else f"the first {minutes} minutes"
  def work():
   log=self.command([str(PYTHON),str(ROOT/"scripts/moments.py"),str(source),"--top",str(count),"--max-minutes",str(minutes)])
   # find_job checks the new home output folder first, then the old in-project one.
   cf=find_job(source)
   if cf is None: raise RuntimeError("Analysis done but candidate job was not found.\n"+log)
   self.job=cf.parent; data,items=load_candidates(cf); self.candidates=items
   GLib.idle_add(self.show_candidates,data,items); GLib.idle_add(self.switch_tab,1)
   if (self.job/"edits").is_dir(): GLib.idle_add(self._open_ready,True)
   return f"Ranked {len(items)} moments from {source.name} ({window}). Review before rendering. Output: {self.job}"
  self.run_bg(f"Analyzing {window}; this may take several minutes…",work)
 def switch_tab(self,index):
  self.stack.set_visible_child_name(["discover","editor","automation","about"][index]); return GLib.SOURCE_REMOVE
 @staticmethod
 def timestamp(t): return f"{int(t)//60}:{int(t)%60:02d}"
 @staticmethod
 def trim(item,target,keep_whole=0):
  """Clip window inside a moment: honour the target length unless the whole moment is kept."""
  s0=float(item["start"]); s1=float(item["end"]); span=max(0.1,s1-s0)
  if keep_whole: return s0,s1
  if span<=target: return s0,s1
  return s0,s0+target
 def show_candidates(self,data,items):
  while child:=self.moments.get_first_child(): self.moments.remove(child)
  title=data.get("info",{}).get("title","Local video")
  self.moments.append(self.label(f"{title} ({len(items)} moments)","muted")); self.checks=[]
  for item in items:
   f=GlassFrame(); f.add_css_class("card"); r=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=12)
   r.set_margin_top(11); r.set_margin_bottom(11); r.set_margin_start(14); r.set_margin_end(14)
   check=Gtk.CheckButton(); check.set_active(True); check.set_valign(Gtk.Align.START); r.append(check); self.checks.append((check,item))
   d=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=4)
   top=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
   top.append(self.label(f"Moment {item['n']:02d}","section"))
   t=Gtk.Label(label=f"{self.timestamp(item['start'])}–{self.timestamp(item['end'])}"); t.add_css_class("chip"); top.append(t)
   sc=Gtk.Label(label=f"score {item.get('score','n/a')}"); sc.add_css_class("chip"); top.append(sc); d.append(top)
   d.append(self.label("Signals: "+", ".join(item.get("why",[])),"muted"))
   d.append(self.label(item.get("text") or "Transcript unavailable","body")); r.append(d)
   openb=Gtk.Button(label="Open"); openb.add_css_class("link"); openb.set_valign(Gtk.Align.CENTER)
   openb.set_tooltip_text("Open this rendered clip in your video player")
   openb.connect("clicked",lambda _b,n=item['n']:self.open_clip(n)); r.append(openb)
   f.set_child(r); self.clip_menu(f,item['n']); self.moments.append(f)
  return GLib.SOURCE_REMOVE
 def clip_menu(self,widget,n):
  """Right-click a moment: open the clip or show it in the file manager."""
  gesture=Gtk.GestureClick(); gesture.set_button(3)
  gesture.connect("released",lambda _g,_x,_y:self.clip_menu_pop(widget,n)); widget.add_controller(gesture)
 def clip_menu_pop(self,widget,n):
  if not self.job: return self.status_set("Analyze a video first.")
  clip=self.job/"edits"/f"clip_{n}.mp4"
  pop=GlassPopover(); pop.add_css_class("glasspop"); box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=4)
  box.set_margin_top(6); box.set_margin_bottom(6); box.set_margin_start(6); box.set_margin_end(6)
  b=Gtk.Button(label="Open clip"); b.add_css_class("flat")
  b.connect("clicked",lambda _b:(pop.popdown(),self.open_clip(n))); box.append(b)
  b=Gtk.Button(label="Show in folder"); b.add_css_class("flat")
  b.set_tooltip_text("Open the folder with this clip selected")
  b.connect("clicked",lambda _b:(pop.popdown(),self.reveal_clip(n))); box.append(b)
  pop.set_child(box); pop.set_parent(widget); pop.popup()
 def reveal_clip(self,n):
  """Show one rendered clip in the file manager, selected rather than just opened."""
  if not self.job: return self.status_set("Analyze a video first.")
  clip=self.job/"edits"/f"clip_{n}.mp4"
  if not clip.exists(): return self.status_set(f"Moment {n} has not been rendered yet, so there is nothing to show.")
  return self.reveal_path(clip)
 def open_clip(self,n):
  """Open one rendered clip by its moment number; explain what to do if it is not there yet."""
  if not self.job: return self.status_set("Analyze a video first.")
  clip=self.job/"edits"/f"clip_{n}.mp4"
  if not clip.exists(): return self.status_set(f"Moment {n} has not been rendered yet. Select it and click Render selected reels.")
  return self.open_path(clip)
 def select_all(self,state):
  for check,_item in getattr(self,"checks",[]): check.set_active(state)

 def automation(self):
  p=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=16); p.set_margin_top(6); p.set_margin_bottom(12)
  col=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=16); col.set_hexpand(True); col.set_size_request(560,-1); p.append(col)
  f,box=self.card("Local folder","Process videos from your folder, up to a daily target.",4)
  r=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
  self.autofolder=Gtk.Entry(); self.autofolder.set_placeholder_text("Folder to watch"); self.autofolder.set_hexpand(True)
  r.append(self.autofolder)
  b=Gtk.Button(label="Browse"); b.connect("clicked",self.auto_browse); r.append(b); box.append(r)
  self.autosub=Gtk.CheckButton(label="Include subfolders"); self.autosub.set_active(True); box.append(self.autosub)
  r=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=12)
  self.locreels=Gtk.SpinButton.new_with_range(0,200,1); self.locreels.set_value(20)
  self.locreels.set_tooltip_text("Stop for the day once this many reels are rendered. 0 means no limit.")
  r.append(self.field("Reels per day (0 = no limit)",self.locreels))
  self.locmom=Gtk.SpinButton.new_with_range(1,30,1); self.locmom.set_value(10)
  r.append(self.field("Moments per video",self.locmom)); box.append(r)
  r=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=12)
  self.locwait=Gtk.SpinButton.new_with_range(5,240,5); self.locwait.set_value(15)
  r.append(self.field("Check every (minutes)",self.locwait))
  sp=Gtk.Box(); sp.set_hexpand(True); r.append(sp); box.append(r)
  r=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
  b=Gtk.Button(label="Scan now"); b.add_css_class("primary"); b.set_tooltip_text("Process new videos in the folder now"); b.connect("clicked",self.auto_scan); r.append(b)
  self.locwatch=Gtk.ToggleButton(label="Watch"); self.locwatch.set_tooltip_text("Re-check the folder automatically")
  self.locwatch.connect("toggled",self.auto_watch); r.append(self.locwatch)
  box.append(r)
  self.locprog=self.label("Today: 0 reels.","muted"); box.append(self.locprog)
  col.append(f)
  f,box=self.card("Reel extras","Used by both automations.")
  r=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=24)
  self.autologo=Gtk.CheckButton(label="Add logo"); self.autologo.set_active(True)
  self.autologo.set_tooltip_text("Burns the logo from the Create reels tab into every reel.")
  r.append(self.autologo)
  self.autocap=Gtk.CheckButton(label="Add AI captions"); self.autocap.set_active(True)
  self.autocap.set_tooltip_text("Uses the AI drafts provider from the Create reels tab.")
  r.append(self.autocap)
  sp=Gtk.Box(); sp.set_hexpand(True); r.append(sp); box.append(r)
  col.append(f)
  f,box=self.card("YouTube","Download fresh videos with yt-dlp, then render them, up to daily targets.")
  r=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=12)
  self.autoquery=Gtk.Entry(); self.autoquery.set_text("GTA VI")
  self.autoquery.set_tooltip_text("YouTube search term. Videos already processed are skipped.")
  r.append(self.field("Search term",self.autoquery))
  self.ytqual=Gtk.DropDown.new_from_strings(["1080p","720p","480p"])
  self.ytqual.set_tooltip_text("Download resolution")
  qf=self.field("Quality",self.ytqual,False); qf.set_size_request(150,-1); r.append(qf); box.append(r)
  r=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=12)
  self.ytvids=Gtk.SpinButton.new_with_range(0,50,1); self.ytvids.set_value(5)
  self.ytvids.set_tooltip_text("Stop downloading for the day once this many videos are processed. 0 means no limit.")
  r.append(self.field("Videos per day (0 = no limit)",self.ytvids))
  self.ytreels=Gtk.SpinButton.new_with_range(0,200,1); self.ytreels.set_value(20)
  self.ytreels.set_tooltip_text("Stop for the day once this many reels are rendered. 0 means no limit.")
  r.append(self.field("Reels per day (0 = no limit)",self.ytreels)); box.append(r)
  r=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=12)
  self.ytmom=Gtk.SpinButton.new_with_range(1,30,1); self.ytmom.set_value(10)
  r.append(self.field("Moments per video",self.ytmom))
  self.ytwait=Gtk.SpinButton.new_with_range(5,240,5); self.ytwait.set_value(15)
  r.append(self.field("Check every (minutes)",self.ytwait)); box.append(r)
  r=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
  b=Gtk.Button(label="Start"); b.add_css_class("primary"); b.set_tooltip_text("Search YouTube now, download new videos and render them"); b.connect("clicked",self._auto_yt_start); r.append(b)
  self.ytwatch=Gtk.ToggleButton(label="Watch"); self.ytwatch.set_tooltip_text("Check YouTube automatically")
  self.ytwatch.connect("toggled",self.auto_watch); r.append(self.ytwatch)
  box.append(r)
  self.ytprog=self.label("Today: 0 videos, 0 reels.","muted"); box.append(self.ytprog)
  col.append(f)
  col.append(self.label("Downloads are handled by yt-dlp. Credit the creators you download from.","muted"))
  self._progress("local"); self._progress("yt")
  return p
 def auto_browse(self,_button):
  d=Gtk.FileDialog(title="Choose a folder to watch"); d.select_folder(self.win,None,self.auto_folder_chosen)
 def auto_folder_chosen(self,d,result):
  try: p=d.select_folder_finish(result).get_path() or ""
  except GLib.Error: return
  if p: self.autofolder.set_text(p)
 def auto_state(self):
  try: return json.loads((JOBS/"automation.json").read_text(encoding="utf-8"))
  except Exception: return {"processed":{}}
 def auto_save(self,state):
  try:
   JOBS.mkdir(parents=True,exist_ok=True)
   (JOBS/"automation.json").write_text(json.dumps(state,indent=1),encoding="utf-8")
  except OSError: pass
 def _today(self): return time.strftime("%Y-%m-%d")
 def _today_reels(self,kind):
  today=self._today()
  return sum(int(e.get("reels",0)) for e in self.auto_state()["processed"].values() if e.get("kind")==kind and e.get("date")==today)
 def _today_videos(self,kind):
  today=self._today()
  return sum(1 for e in self.auto_state()["processed"].values() if e.get("kind")==kind and e.get("date")==today)
 def _stop_flag(self,kind): return self.yt_stop if kind=="yt" else self.local_stop
 def _target(self,kind): return self.ytreels.get_value_as_int() if kind=="yt" else self.locreels.get_value_as_int()
 def _progress(self,kind):
  if kind=="local":
   t=self._target("local"); base=self._today_reels(kind)
   self.locprog.set_text(f"Today: {base}"+(f"/{t} reels." if t>0 else " reels."))
  else:
   v=self._today_videos("yt"); vt=self.ytvids.get_value_as_int()
   r=self._today_reels("yt"); rt=self._target("yt")
   self.ytprog.set_text(f"Today: {v}"+(f"/{vt} videos, " if vt>0 else " videos, ")+f"{r}"+(f"/{rt} reels." if rt>0 else " reels."))
 def _note(self,kind,text):
  self._progress(kind); self.status_set(text,busy=self.auto_running is not None)
  return GLib.SOURCE_REMOVE
 def auto_watch(self,_b):
  kind="local" if _b is getattr(self,"locwatch",None) else "yt"
  if _b.get_active():
   if kind=="local":
    folder=Path(self.autofolder.get_text().strip().strip('"').strip("'")).expanduser()
    if not folder.is_dir():
     _b.set_active(False); return self._note(kind,"Choose a folder first.")
   mins=(self.locwait if kind=="local" else self.ytwait).get_value_as_int()
   if kind=="local": self.locwatch_id=GLib.timeout_add_seconds(max(1,mins)*60,self._auto_tick,kind)
   else: self.ytwatch_id=GLib.timeout_add_seconds(max(1,mins)*60,self._auto_tick,kind)
   _b.set_label("Stop"); self._note(kind,f"Watching every {mins} min.")
  else:
   if kind=="local" and getattr(self,"locwatch_id",None):
    GLib.source_remove(self.locwatch_id); self.locwatch_id=None
   if kind=="yt" and getattr(self,"ytwatch_id",None):
    GLib.source_remove(self.ytwatch_id); self.ytwatch_id=None
   _b.set_label("Watch"); self._note(kind,"Watching off.")
 def _auto_tick(self,kind):
  if self.auto_running is None: self._start(kind)
  return True
 def auto_scan(self,*_a): return self._start("local")
 def _auto_yt_start(self,*_a): return self._start("yt")
 def _start(self,kind):
  if self.auto_running is not None: return self._note(kind,"Another automation is running.")
  if kind=="local":
   folder=Path(self.autofolder.get_text().strip().strip('"').strip("'")).expanduser()
   if not folder.is_dir(): return self._note(kind,"Choose a folder first.")
   t=self._target(kind)
   if t>0 and self._today_reels(kind)>=t:
    self._progress(kind); return self._note(kind,f"Daily target already reached ({self._today_reels(kind)}/{t} reels). Back tomorrow.")
  else:
   vt=self.ytvids.get_value_as_int()
   if vt>0 and self._today_videos("yt")>=vt:
    self._progress(kind); return self._note(kind,f"Daily video target already reached ({self._today_videos('yt')}/{vt} videos). Back tomorrow.")
   t=self._target(kind)
   if t>0 and self._today_reels(kind)>=t:
    self._progress(kind); return self._note(kind,f"Daily reel target already reached ({self._today_reels(kind)}/{t} reels). Back tomorrow.")
  if kind=="local": self.local_stop=False
  else: self.yt_stop=False
  self.auto_running=kind
  self.locwatch.set_sensitive(False); self.ytwatch.set_sensitive(False)
  def work():
   try: self._auto_run(kind)
   except Exception as e: GLib.idle_add(self._note,kind,f"Automation failed: {str(e)[:180]}")
   finally:
    self.auto_running=None
    GLib.idle_add(lambda: (self.locwatch.set_sensitive(True),self.ytwatch.set_sensitive(True),GLib.SOURCE_REMOVE)[2])
  threading.Thread(target=work,daemon=True).start()
 def _auto_run(self,kind):
  if kind=="local": return self._auto_local()
  return self._auto_yt()
 def _auto_local(self):
  folder=Path(self.autofolder.get_text().strip().strip('"').strip("'")).expanduser()
  GLib.idle_add(self._note,"local","Scanning…")
  videos=[]
  if self.autosub.get_active():
   for p in folder.rglob("*"):
    if p.is_file() and p.suffix.lower() in VIDEO_EXT: videos.append(p)
  else:
   for p in folder.iterdir():
    if p.is_file() and p.suffix.lower() in VIDEO_EXT: videos.append(p)
  videos=sorted(set(videos),key=lambda p:p.name.lower())
  state=self.auto_state(); fresh=[]
  for p in videos:
   try:
    st=p.stat(); key=f"{st.st_size}:{int(st.st_mtime)}"
   except OSError: continue
   rec=state["processed"].get(str(p.resolve()))
   if rec and rec.get("key")==key: continue
   fresh.append((p,key,None))
  count=max(1,self.locmom.get_value_as_int())
  t=self._target("local")
  if t>0:
   room=max(0,t-self._today_reels("local"))
   fresh=fresh[:max(1,-(-room//max(1,count)))] if room>0 else []
  GLib.idle_add(self._note,"local",f"{len(videos)} video(s) in folder, {len(fresh)} new." if fresh else "Nothing new to process.")
  if not fresh: return
  minutes=0 if self.scanall.get_active() else max(5,min(480,self.minutes.get_value_as_int()))
  done,failed,last=self._process_fresh("local",fresh,count,minutes)
  GLib.idle_add(self._note,"local",f"Folder automation finished: {done} done"+(f", {failed} failed" if failed else "")+".")
 def _auto_yt(self):
  vt=self.ytvids.get_value_as_int()
  today=self._today_videos("yt")
  limit=(vt-today) if vt>0 else 3
  if limit<=0:
   GLib.idle_add(self._note,"yt","Daily video target reached."); return
  items=self._auto_youtube(limit)
  if not items:
   GLib.idle_add(self._note,"yt","No new videos on YouTube."); return
  count=max(1,self.ytmom.get_value_as_int())
  minutes=0 if self.scanall.get_active() else max(5,min(480,self.minutes.get_value_as_int()))
  done,failed,last=self._process_fresh("yt",items,count,minutes)
  GLib.idle_add(self._note,"yt",f"YouTube automation finished: {done} done"+(f", {failed} failed" if failed else "")+".")
 def _auto_youtube(self,limit):
  """Search YouTube, download the videos that were not processed yet, return (path,key,ytid) items."""
  query=self.autoquery.get_text().strip() or "GTA VI"
  GLib.idle_add(self._note,"yt",f"Searching YouTube for {query}…")
  height=[1080,720,480][self.ytqual.get_selected()]
  log=self.command([str(PYTHON),"-m","yt_dlp","--flat-playlist","-J",f"ytsearch{max(6,limit*3)}:{query}"])
  try: info=json.loads(log)
  except json.JSONDecodeError: raise RuntimeError("Could not read the YouTube search results.")
  entries=[e for e in (info.get("entries") or []) if e.get("id")]
  state=self.auto_state(); picked=[]
  for e in entries:
   ytid=e["id"]
   if state["processed"].get(f"yt:{ytid}"): continue
   if e.get("live_status") in ("is_live","is_upcoming"): continue
   dur=e.get("duration") or 0
   if dur and (dur<60 or dur>7200): continue
   picked.append(e)
   if len(picked)>=limit: break
  out=[]
  for e in picked:
   if self._stop_flag("yt"): break
   GLib.idle_add(self._note,"yt",f"Downloading {e.get('title') or e['id']}…")
   url=f"https://www.youtube.com/watch?v={e['id']}"
   log=self.command([str(PYTHON),str(ROOT/"scripts/yt_download.py"),url,"--max-height",height])
   path=None
   for line in log.splitlines():
    if line.startswith("FILE: "): path=line[6:].strip()
   if not path or not Path(path).is_file(): raise RuntimeError(f"Download finished but no file was found for {e['id']}")
   p=Path(path); st=p.stat()
   out.append((p,f"{st.st_size}:{int(st.st_mtime)}",f"yt:{e['id']}"))
  return out
 def _process_fresh(self,kind,fresh,count,minutes):
  """Render every item in the queue, gated by the daily target. Returns (done,failed,last job)."""
  done=failed=0; last=None
  t=self._target(kind)
  for p,key,extra in fresh:
   if self._stop_flag(kind):
    GLib.idle_add(self._note,kind,"Stopped."); return done,failed,last
   today=self._today_reels(kind)
   if t>0 and today>=t:
    GLib.idle_add(self._note,kind,f"Daily target reached ({today}/{t} reels). Back tomorrow."); break
   GLib.idle_add(self._note,kind,f"Processing {p.name}…")
   try:
    job,reels=self._auto_video(kind,p,count,minutes)
    done+=1; last=job
    state=self.auto_state()
    state["processed"][str(p.resolve())]={"key":key,"job":str(job),"kind":kind,
        "ts":time.time(),"date":self._today(),"reels":reels}
    if extra: state["processed"][extra]={"job":str(job)}
    self.auto_save(state)
    GLib.idle_add(self._note,kind,f"{p.name}: {reels} reel(s) done.")
   except Exception as e:
    failed+=1
    GLib.idle_add(self._note,kind,f"{p.name} failed: {str(e)[-140:]}")
    if self._stop_flag(kind): break
  if done and last:
   self.job=last; GLib.idle_add(self._open_ready,True)
  return done,failed,last
 def _auto_yt_run(self,*_a): return self._start("yt")
 def _auto_video(self,kind,src,count,minutes):
  """Analyze one video and render its moments. Returns (job folder, reels rendered)."""
  self.command([str(PYTHON),str(ROOT/"scripts/moments.py"),str(src),"--top",str(count),"--max-minutes",str(minutes)])
  cf=find_job(src)
  if cf is None: raise RuntimeError("analysis produced no job")
  job=cf.parent; self.job=job
  data,items=load_candidates(cf)
  layout=["blur","fill","facecam"][self.layout.get_selected()]
  music_path=Path(self.music.get_text().strip()).expanduser() if self.music.get_text().strip() else None
  if music_path and not music_path.is_file(): music_path=None
  level=round(self.musiclevel.get_value(),2); duck=bool(self.musicduck.get_active())
  logo,err=self.logo_args(); logo=None if err else logo
  if not self.autologo.get_active(): logo=None
  reel=int(self.reeldur.get_value()); keep=int(self.fitmoment.get_active())
  use_ai=self.ai.get_active() and self.autocap.get_active(); model=self.aimodel.get_text().strip() or self._ai_default_model()
  credit=music.credit_line(music_path) if music_path else ""
  tpath=job/"transcript.json"; words=json.loads(tpath.read_text(encoding="utf-8")) if tpath.exists() else []
  transcript=" ".join(x.get("w","") for x in words)
  rendered=0
  for item in items:
   if self._stop_flag(kind): break
   draft=""; hook=""
   if use_ai:
    try:
     draft=self.generate(model,narration_prompt(item.get("info",{}).get("title","clip"),item.get("text") or transcript))
     hook=self.hook1(draft)
    except Exception: draft=""
   args=[str(PYTHON),str(ROOT/"scripts/cut.py"),str(job),"--pick",str(item["n"]),"--layout",layout]
   s0,e0=self.trim(item,reel,keep)
   args+=["--start",f"{s0:.2f}","--end",f"{e0:.2f}"]
   if logo: args+=logo
   if hook: args+=["--hook",hook]
   self.command(args)
   clip=job/"edits"/f"clip_{item['n']}.mp4"
   if not clip.exists(): raise RuntimeError(f"cut.py finished but clip_{item['n']}.mp4 is missing")
   if music_path: music.mix_file(clip,music_path,level,duck)
   if use_ai: self.draft(item,draft,credit)
   self.last_output=clip; rendered+=1
  GLib.idle_add(self._open_ready,True)
  return job,rendered

 def render(self):
  chosen=[item for check,item in getattr(self,"checks",[]) if check.get_active()]
  if not chosen: return self.status_set("Select at least one candidate moment.")
  if len(chosen)>30: return self.status_set("Select up to 30 moments per batch.")
  if not self.job: return self.status_set("Analyze a video first.")
  layout=["blur","fill","facecam"][self.layout.get_selected()]
  music_path=Path(self.music.get_text().strip()).expanduser() if self.music.get_text().strip() else None
  if music_path and not music_path.is_file(): return self.status_set("Choose a valid local music file or clear that field.")
  level=round(self.musiclevel.get_value(),2); duck=bool(self.musicduck.get_active())
  logo,err=self.logo_args()
  if err: return self.status_set(err)
  if music_path:
   # A library track already carries its license; only unrecorded files need the prompt.
   record=(music_path.parent/"license.json").is_file()
   if not record:
    d=Gtk.AlertDialog(message="Confirm music rights",detail=f"{music_path}\nConfirm that you have a license for this track."); d.set_buttons(["Cancel","I have rights, continue"]); d.set_default_button(0); d.set_cancel_button(0); d.choose(self.win,None,self.music_confirmed,(chosen,layout,music_path,level,duck,logo)); return
  self.render_batch(chosen,layout,music_path,level,duck,logo)
 def music_confirmed(self,d,result,state):
  try: choice=d.choose_finish(result)
  except GLib.Error: return
  if choice==1: self.render_batch(*state)
 def render_batch(self,chosen,layout,music_path,level=0.12,duck=True,logo=None):
  use_ai=self.ai.get_active(); model=self.aimodel.get_text().strip() or self._ai_default_model()
  reel=int(self.reeldur.get_value()); keep=int(self.fitmoment.get_active())
  credit=music.credit_line(music_path) if music_path else ""
  def work():
   tpath=self.job/"transcript.json"; words=json.loads(tpath.read_text(encoding="utf-8")) if tpath.exists() else []
   transcript=" ".join(x.get("w","") for x in words); outputs=[]
   for n,item in enumerate(chosen,1):
    draft=""; hook=""
    if use_ai:
     try: draft=self.generate(model,narration_prompt(item.get("info",{}).get("title","GTA 6 clip"),item.get("text") or transcript)); hook=self.hook1(draft)
     except Exception as e: draft=f"Local AI draft unavailable: {e}"
    args=[str(PYTHON),str(ROOT/"scripts/cut.py"),str(self.job),"--pick",str(item["n"]),"--layout",layout]
    start,end=self.trim(item,reel)
    args += ["--start",f"{start:.2f}","--end",f"{end:.2f}"]
    if logo: args += logo
    if hook: args += ["--hook",hook]
    self.command(args); clip=self.job/"edits"/f"clip_{item['n']}.mp4"
    if not clip.exists(): raise RuntimeError(f"cut.py finished but {clip.name} was not written. Check ffmpeg is on PATH.")
    self.last_output=clip; GLib.idle_add(self._open_ready,True)
    if music_path: music.mix_file(clip,music_path,level,duck)
    draftpath=self.draft(item,draft,credit); outputs.append(f"{clip} · {draftpath}"); GLib.idle_add(self.status.set_text,f"Rendered {n}/{len(chosen)}…")
   tail=(f" Rendered with music: {credit}" if credit else "")+(" with your logo." if logo else "")
   return f"Rendered {len(chosen)} reel(s) at up to {reel}s each. Review output in {self.job/'edits'}. Nothing was posted.{tail}\n"+"\n".join(outputs)
  self.run_bg("Rendering selected reels locally…",work)
 def update_check(self,*_a):
  """Look up the latest GitHub release and compare it with this build."""
  if getattr(self,"upd_running",False): return GLib.SOURCE_REMOVE
  self.upd_running=True
  def work():
   try:
    req=urllib.request.Request(UPDATE_API,headers={"User-Agent":"ProjectBerry-Update-Check","Accept":"application/vnd.github+json"})
    with urllib.request.urlopen(req,timeout=15) as r: data=json.loads(r.read().decode())
    tag=(data.get("tag_name") or "").strip()
    cfg=self._ai_load_cfg(); cfg.setdefault("update",{})["last_check"]=time.time()
    self._ai_save(cfg)
    if _version_newer(tag,APP_VERSION):
     GLib.idle_add(self._upd_note,f"Version {tag} is available. Open the releases page to get it.",True)
     if self.auto_running is None: GLib.idle_add(self.status_set,f"Project Berry {tag} is available. See the About tab.",False)
    else:
     GLib.idle_add(self._upd_note,f"You are up to date. Version {APP_VERSION} is the latest release.",False)
   except urllib.error.HTTPError as e:
    msg="No release found on GitHub yet. The update check looks at abirvai001/ProjectBerry releases." if e.code==404 else f"GitHub returned an error ({e.code})."
    GLib.idle_add(self._upd_note,f"Could not check for updates. {msg}",False)
   except Exception as e:
    GLib.idle_add(self._upd_note,f"Could not check for updates: {str(e)[:120]}",False)
   finally:
    self.upd_running=False
   return GLib.SOURCE_REMOVE
  threading.Thread(target=work,daemon=True).start()
 def _update_auto(self,*_a):
  """Silent startup check, throttled to once every 6 hours."""
  last=self._ai_load_cfg().get("update",{}).get("last_check",0)
  if time.time()-last>6*3600: self.update_check()
  return GLib.SOURCE_REMOVE
 def _upd_note(self,text,pull):
  self.updstat.set_text(text)
  self.updlink.set_uri(UPDATE_PAGE)
  self.updlink.set_label("Download the latest version" if pull else "Open the releases page")
  self.updlink.set_sensitive(True)
  return GLib.SOURCE_REMOVE
 def _ai_default_model(self):
  return GROQ_DEFAULT_MODEL if self.aiprovider.get_selected()==1 else "qwen3-fast:latest"
 def _ai_load_cfg(self):
  try: return json.loads(CFG_FILE.read_text(encoding="utf-8"))
  except Exception: return {}
 def _ai_save_cfg(self,*_a):
  try:
   CFG_FILE.parent.mkdir(parents=True,exist_ok=True)
   cfg=self._ai_load_cfg()
   cfg["ai"]={"provider":["ollama","groq"][self.aiprovider.get_selected()],
              "model":self.aimodel.get_text().strip(),"groq_key":self.aikey.get_text().strip()}
   CFG_FILE.write_text(json.dumps(cfg,indent=1),encoding="utf-8")
  except OSError: pass
 def _ai_provider_changed(self,_dd,*_a):
  groq=self.aiprovider.get_selected()==1
  self.airev.set_reveal_child(groq)
  self.aimodel.set_text(self._ai_default_model())
  self.aiinfo.set_text("Groq selected. Create a free key at console.groq.com and paste it above." if groq
                       else "Ollama selected. Get it at ollama.com, then pull a model.")
  self._ai_save_cfg()
 def _groq_generate(self,key,model,prompt):
  if not key: raise RuntimeError("Add your Groq API key in the AI drafts card.")
  req=urllib.request.Request(GROQ_URL,data=json.dumps({"model":model,"messages":[{"role":"user","content":prompt}],"temperature":0.8,"max_tokens":300}).encode(),
                             headers={"Content-Type":"application/json","Authorization":"Bearer "+key},method="POST")
  try:
   with urllib.request.urlopen(req,timeout=120) as r:
    data=json.loads(r.read().decode())
    return (data["choices"][0]["message"]["content"] or "").strip()
  except urllib.error.HTTPError as e:
   raise RuntimeError(f"Groq request failed ({e.code}). Check the API key and model name.") from e
  except urllib.error.URLError as e:
   raise RuntimeError("Groq is unreachable. Check your internet connection.") from e
 def generate(self,model,prompt):
  if self.aiprovider.get_selected()==1: return self._groq_generate(self.aikey.get_text().strip(),model,prompt)
  req=urllib.request.Request(OLLAMA+"/api/generate",data=json.dumps({"model":model,"prompt":prompt,"stream":False}).encode(),headers={"Content-Type":"application/json"},method="POST")
  try:
   with urllib.request.urlopen(req,timeout=180) as r: return json.loads(r.read().decode()).get("response","").strip()
  except urllib.error.URLError as e: raise RuntimeError("Ollama unavailable locally. Start Ollama or disable AI drafts.") from e
 @staticmethod
 def hook1(text):
  for line in text.splitlines():
   if line.strip().upper().startswith("HOOK 1:"): return line.split(":",1)[1].strip()[:100]
  return ""
 def draft(self,item,text,credit=""):
  try: info=json.loads((self.job/"info.json").read_text(encoding="utf-8"))
  except (OSError,json.JSONDecodeError): info={}
  path=self.job/"edits"/f"clip_{item['n']}.draft.txt"
  lines=[f"Source: {info.get('webpage_url','')}",f"Creator/channel: {info.get('channel') or info.get('uploader') or 'Verify before posting'}",f"Moment: {self.timestamp(item['start'])}-{self.timestamp(item['end'])}","",f"AI DRAFT. Verify claims, hooks, spoilers and credit. built by {STUDIO}.",text or "AI drafts disabled.",""]
  if credit: lines += ["Music credit (paste this into the post):",credit,""]
  lines.append("Post caption / creator credit (write and review manually):")
  path.write_text("\n".join(lines),encoding="utf-8"); return path
 def mix(self,clip,music_path):
  return music.mix_file(clip,music_path,self.musiclevel.get_value(),self.musicduck.get_active())
 def stop(self,_button):
  if self.process and self.process.poll() is None:
   self.stopped=True
   if self.auto_running is not None: self.local_stop=True; self.yt_stop=True
   if IS_WIN: subprocess.run(["taskkill","/F","/T","/PID",str(self.process.pid)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
   else: self.process.terminate()
   self.status_set("Stopping media command…")
  else: self.status_set("No active media command.")

def main(): return ClipDesk().run(sys.argv)
if __name__=="__main__": raise SystemExit(main())
