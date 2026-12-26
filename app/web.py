"""The website: python -m uvicorn app.web:app --port 8000"""
import json
import math
import os
import subprocess
import time
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import Depends, FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from clipper import config
from clipper.captions import cues_for, parse_srt, to_srt
from clipper.editorial import rules
from clipper.layout import bounded_parts, move_cues, validate

from . import auth, db

LOCAL_MODE = os.environ.get("LOCAL_MODE") == "1"        # no login, answers only on this computer
SECRET_KEY = os.environ.get("SECRET_KEY") or ("local" if LOCAL_MODE else "")
if not SECRET_KEY:
    raise RuntimeError("Set SECRET_KEY, or LOCAL_MODE=1 to try the app on your own computer")
MAX_UPLOAD = int(os.environ.get("MAX_UPLOAD_MB", "4000")) * 1024 * 1024
VIDEO_TYPES = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
STEPS = [("download", "Get video"), ("signals", "Motion and sound"), ("speech", "Speech to text"), ("editor", "AI editor")]

BASE = Path(__file__).parent
app = FastAPI(title="Clip Desk", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY, https_only=os.environ.get("HTTPS_ONLY") == "1",
                   max_age=60 * 60 * 24 * 30)
if LOCAL_MODE:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
tpl = Jinja2Templates(directory=BASE / "templates")
tpl.env.filters["dt"] = lambda ts: datetime.fromtimestamp(ts).strftime("%d %b %H:%M") if ts else ""
tpl.env.filters["tc"] = lambda s: f"{int(s // 3600)}:{int(s % 3600 // 60):02d}:{int(s % 60):02d}"
tpl.env.globals.update(STEPS=STEPS, LOCAL_MODE=LOCAL_MODE, MOCK_AI=config.MOCK_AI)
db.init()


@app.middleware("http")
async def same_origin(request: Request, call_next):
    """Forms may only be sent from our own pages."""
    origin = request.headers.get("origin")
    if request.method == "POST" and origin and urlsplit(origin).netloc != request.headers.get("host"):
        return Response("Cross-site request refused", status_code=403)
    return await call_next(request)


def user(request: Request) -> str:
    name = "local" if LOCAL_MODE else request.session.get("user")
    if not name or not (LOCAL_MODE or name in auth.users()):
        raise HTTPException(303, headers={"Location": "/login"})
    return name


def page(request, name, status_code=200, **ctx):
    return tpl.TemplateResponse(request, name, ctx, status_code=status_code)


def back(url):
    return RedirectResponse(url, status_code=303)


def get_clip(c, cid):
    clip = c.execute("SELECT * FROM clips WHERE id=?", (cid,)).fetchone()
    if not clip:
        raise HTTPException(404)
    return clip


# ---------- login ----------

@app.get("/login")
def login_page(request: Request):
    return page(request, "login.html")


@app.post("/login")
def login(request: Request, name: str = Form(...), password: str = Form(...)):
    if not auth.check(name.strip(), password):
        time.sleep(1)
        return page(request, "login.html", 401, error="Wrong login or password")
    request.session["user"] = name.strip()
    return back("/")


@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return back("/login")


# ---------- videos ----------

@app.get("/")
def overview(request: Request, error: str = "", me: str = Depends(user)):
    with db.conn() as c:
        videos = c.execute("""SELECT v.*, (SELECT COUNT(*) FROM clips WHERE video_id=v.id) AS clips
                              FROM videos v ORDER BY id DESC LIMIT 10""").fetchall()
        pending = c.execute("SELECT * FROM clips WHERE status='pending' ORDER BY score DESC, id LIMIT 12").fetchall()
        counts = dict(c.execute("SELECT status, COUNT(*) FROM clips GROUP BY status").fetchall())
        busy = c.execute("""SELECT (SELECT COUNT(*) FROM videos WHERE status IN ('queued','running'))
                            + (SELECT COUNT(*) FROM clips WHERE render_status IN ('queued','rendering'))""").fetchone()[0]
        minutes = c.execute("SELECT COALESCE(SUM(duration), 0) / 60 FROM videos").fetchone()[0]
    decided = counts.get("approved", 0) + counts.get("rejected", 0)
    rate = round(100 * counts.get("approved", 0) / decided) if decided else None
    return page(request, "index.html", me=me, videos=videos, pending=pending, counts=counts, busy=busy,
                minutes=minutes, rate=rate, error=error, active="overview")


@app.post("/videos")
def add_video(url: str = Form(""), file: UploadFile | None = None, me: str = Depends(user)):
    url = url.strip()
    if file and file.filename:
        suffix = Path(file.filename).suffix.lower()
        if suffix not in VIDEO_TYPES:
            return back("/?error=" + quote("Use an mp4, mov, mkv, webm or m4v file."))
        folder = config.DATA_DIR / "uploads"
        folder.mkdir(parents=True, exist_ok=True)
        path, size = folder / f"{uuid.uuid4().hex}{suffix}", 0
        with open(path, "wb") as out:
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD:
                    break
                out.write(chunk)
        if size > MAX_UPLOAD:
            path.unlink()
            return back("/?error=" + quote("The file is too large."))
        name, source = Path(file.filename).name, str(path)
    elif url.startswith(("http://", "https://")):
        name = source = url
    else:
        return back("/?error=" + quote("Add a link that starts with https:// or choose a file."))
    with db.conn() as c:
        c.execute("INSERT INTO videos (name, input, created_by, created_at) VALUES (?,?,?,?)", (name, source, me, time.time()))
    db.log("QUEUE", f"{me} added {name}")
    return back("/")


@app.post("/videos/{vid}/retry")
def retry_video(vid: int, me: str = Depends(user)):
    with db.conn() as c:
        c.execute("UPDATE videos SET status='queued', error=NULL, step=NULL WHERE id=? AND status='failed'", (vid,))
    return back("/")


# ---------- clips ----------

@app.get("/clips")
def clips_page(request: Request, status: str = "pending", me: str = Depends(user)):
    with db.conn() as c:
        clips = c.execute("SELECT * FROM clips WHERE status=? ORDER BY id DESC LIMIT 200", (status,)).fetchall()
    return page(request, "clips.html", me=me, clips=clips, status=status, active="clips")


@app.get("/clips/{cid}")
def clip_page(request: Request, cid: int, error: str = "", me: str = Depends(user)):
    with db.conn() as c:
        clip = get_clip(c, cid)
        video = c.execute("SELECT * FROM videos WHERE id=?", (clip["video_id"],)).fetchone()
        nxt = c.execute("SELECT id FROM clips WHERE status='pending' AND id!=? ORDER BY score DESC, id LIMIT 1",
                        (cid,)).fetchone()
    parts = json.loads(clip["parts"])
    return page(request, "clip.html", me=me, clip=clip, video=video, parts=parts, error=error, active="clips",
                layout=json.loads(clip["layout"]) if clip["layout"] else None, srt=to_srt(json.loads(clip["cues"])),
                length=sum(b - a for a, b in parts), next_id=nxt["id"] if nxt else None,
                can_edit=bool(video["source"]) and Path(video["source"]).is_file())


@app.post("/clips/{cid}/decide")
def decide(cid: int, action: str = Form(...), me: str = Depends(user)):
    if action not in ("approved", "rejected", "pending"):
        raise HTTPException(400)
    with db.conn() as c:
        get_clip(c, cid)
        c.execute("UPDATE clips SET status=?, decided_by=?, decided_at=? WHERE id=?", (action, me, time.time(), cid))
        nxt = c.execute("SELECT id FROM clips WHERE status='pending' ORDER BY score DESC, id LIMIT 1").fetchone()
    db.log("REVIEW", f"{me}: clip #{cid} is {action}")
    return back(f"/clips/{nxt['id'] if nxt and action != 'pending' else cid}")


def edited(clip, duration, title, start, end, srt, layout_mode, top, bottom) -> dict:
    """New column values for a clip, or ValueError with a message for the person."""
    title = " ".join(title.split())
    if len(title) > 100:
        raise ValueError("The title can have up to 100 characters.")
    parts, cues = json.loads(clip["parts"]), json.loads(clip["cues"])
    hand_made = clip["cues_edited"]
    srt = srt.replace("\r\n", "\n").strip()
    if srt != to_srt(cues).strip():
        cues = parse_srt(srt, sum(b - a for a, b in parts)) if srt else []
        hand_made = 1
    if not (math.isfinite(start) and math.isfinite(end)):
        raise ValueError("The edges must be numbers.")
    new_parts = [[round(a, 3), round(b, 3)] for a, b in bounded_parts(parts, start, end, duration)]
    if new_parts != parts:
        cues = move_cues(cues, parts, new_parts) if hand_made else cues_for(json.loads(clip["words"]), new_parts)
    layout = None
    if layout_mode == "split":
        layout = {"top": [float(x) for x in top.split(",")], "bottom": [float(x) for x in bottom.split(",")]}
        validate(layout)
    return {"title": title, "parts": json.dumps(new_parts), "cues": json.dumps(cues, ensure_ascii=False),
            "cues_edited": hand_made, "layout": json.dumps(layout) if layout else None}


@app.post("/clips/{cid}/edit")
def edit_clip(cid: int, title: str = Form(""), start: float = Form(...), end: float = Form(...), srt: str = Form(""),
              layout_mode: str = Form("blur"), top: str = Form(""), bottom: str = Form(""),
              make_default: str = Form(""), me: str = Depends(user)):
    """One form for every edit. A real change raises the revision and queues a new render."""
    with db.conn() as c:
        clip = get_clip(c, cid)
        video = c.execute("SELECT duration, source FROM videos WHERE id=?", (clip["video_id"],)).fetchone()
        if not video["source"]:
            raise HTTPException(400, "The source video was already removed")
        try:
            new = edited(clip, video["duration"], title, start, end, srt, layout_mode, top, bottom)
        except ValueError as e:
            return back(f"/clips/{cid}?error={quote(str(e)[:200])}")
        if any(new[k] != clip[k] for k in new):
            c.execute("""UPDATE clips SET title=:title, parts=:parts, cues=:cues, cues_edited=:cues_edited, layout=:layout,
                         revision=revision+1, render_status='queued' WHERE id=:id""", {**new, "id": cid})
    if make_default:
        db.set_setting("default_layout", json.loads(new["layout"]) if new["layout"] else None)
    db.log("EDIT", f"{me}: clip #{cid}")
    return back(f"/clips/{cid}")


@app.get("/clips/{cid}/frame.jpg")
def clip_frame(cid: int, me: str = Depends(user)):
    """A frame of the source, for drawing the two areas."""
    with db.conn() as c:
        clip = get_clip(c, cid)
        source = Path(c.execute("SELECT source FROM videos WHERE id=?", (clip["video_id"],)).fetchone()["source"] or "")
    if not source.is_file():
        raise HTTPException(404)
    jpg = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", str(json.loads(clip["parts"])[0][0] + 1),
                          "-i", str(source), "-frames:v", "1", "-vf", "scale=640:-2", "-f", "image2pipe",
                          "-c:v", "mjpeg", "pipe:1"], capture_output=True, check=True).stdout
    return Response(jpg, media_type="image/jpeg")


@app.get("/media/{cid}")
def clip_media(cid: int, download: int = 0, me: str = Depends(user)):
    with db.conn() as c:
        file = Path(get_clip(c, cid)["file"] or "")
    if not file.is_file():
        raise HTTPException(404)
    return FileResponse(file, media_type="video/mp4", filename=f"clip-{cid}.mp4" if download else None)


# ---------- settings and log ----------

@app.get("/settings")
def settings_page(request: Request, saved: int = 0, me: str = Depends(user)):
    return page(request, "settings.html", me=me, rules="\n".join(rules()), saved=saved, active="settings",
                layout=db.get_setting("default_layout"), config=config)


@app.post("/settings")
def save_settings(text: str = Form("", alias="rules"), me: str = Depends(user)):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    (config.DATA_DIR / "rules.json").write_text(json.dumps(lines, ensure_ascii=False, indent=1))
    db.log("SETTINGS", f"{me} saved {len(lines)} rules")
    return back("/settings?saved=1")


@app.get("/logs")
def logs_page(request: Request, me: str = Depends(user)):
    with db.conn() as c:
        logs = c.execute("SELECT * FROM logs ORDER BY id DESC LIMIT 300").fetchall()
    return page(request, "logs.html", me=me, logs=logs, active="logs")
