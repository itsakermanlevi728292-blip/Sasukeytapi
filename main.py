import os
import re
import secrets
import shutil
import sys
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone

import yt_dlp
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

# ---------------- CONFIG (env variables) ----------------
ADMIN_KEY = os.getenv("ADMIN_KEY", "change-me-admin")   # admin endpoints ke liye
DB_PATH = os.getenv("DB_PATH", "api.db")                # Railway pe volume path do
COOKIES_FILE = os.getenv("COOKIES_FILE")                # optional: cookies.txt
COOKIES_CONTENT = os.getenv("COOKIES_CONTENT")          # Railway ke liye: cookies ka text seedha variable me
if COOKIES_CONTENT and not COOKIES_FILE:
    import tempfile as _tf0

    def _normalize_cookies(text):
        out = []
        for line in text.replace("\r", "").split("\n"):
            line = line.strip()
            if not line:
                continue
            if line.startswith("#") and not line.startswith("#HttpOnly_"):
                out.append(line)
                continue
            parts = line.split(None, 6)
            out.append("\t".join(parts) if len(parts) == 7 else line)
        if not out or not out[0].startswith("# Netscape"):
            out.insert(0, "# Netscape HTTP Cookie File")
        return "\n".join(out) + "\n"

    COOKIES_FILE = os.path.join(_tf0.gettempdir(), "cookies_env.txt")
    with open(COOKIES_FILE, "w") as _f:
        _f.write(_normalize_cookies(COOKIES_CONTENT))
if COOKIES_FILE:
    # Render ki secret file read-only hoti hai; yt-dlp ko writable copy chahiye
    import shutil
    import tempfile as _tf
    if os.path.exists(COOKIES_FILE):
        _copy = os.path.join(_tf.gettempdir(), "cookies.txt")
        shutil.copy(COOKIES_FILE, _copy)
        COOKIES_FILE = _copy
    else:
        print(f"[WARN] COOKIES_FILE nahi mili: {COOKIES_FILE}")
        COOKIES_FILE = None
PROXY = os.getenv("PROXY")                              # optional: http://user:pass@host:port
AUDIO_LIMIT = int(os.getenv("AUDIO_LIMIT", "500"))
VIDEO_LIMIT = int(os.getenv("VIDEO_LIMIT", "50"))
COIN_COST = 0.001
CACHE_TTL = int(os.getenv("CACHE_TTL", "600"))          # seconds
KEY_PREFIX = os.getenv("KEY_PREFIX", "Sasukebots")           # nayi keys ka shuruaati hissa
BOOT_KEY = os.getenv("BOOT_KEY")                        # optional: fixed key jo restart par bhi bani rahe
CHUNK = 8 * 1024 * 1024                                 # proxy chunk size
IST = timezone(timedelta(hours=5, minutes=30))
VID_RE = re.compile(r"^[\w-]{11}$")

app = FastAPI(title="My Music API")
_origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,          # website ke liye; env CORS_ORIGINS me apni site daalo
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition", "Content-Length", "Content-Range", "Accept-Ranges"],
)
lock = threading.Lock()
cache = {}  # (kind, video_id) -> (expires_at, data)

# ---------------- DATABASE ----------------
db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.row_factory = sqlite3.Row
db.execute("""
CREATE TABLE IF NOT EXISTS keys (
    key TEXT PRIMARY KEY,
    owner TEXT,
    audio_used INTEGER DEFAULT 0,
    video_used INTEGER DEFAULT 0,
    audio_limit INTEGER,
    video_limit INTEGER,
    coins REAL DEFAULT 0,
    use_coins INTEGER DEFAULT 0,
    coins_spent REAL DEFAULT 0,
    reset_date TEXT,
    created_at TEXT
)""")
db.commit()
try:  # purane database me bhi "banned" column jod do
    db.execute("ALTER TABLE keys ADD COLUMN banned INTEGER DEFAULT 0")
    db.commit()
except sqlite3.OperationalError:
    pass


def today_ist():
    return datetime.now(IST).strftime("%Y-%m-%d")


def get_row(key):
    """Key fetch karo; naya din (00:00 IST) ho to usage reset kar do."""
    row = db.execute("SELECT * FROM keys WHERE key=?", (key,)).fetchone()
    if not row:
        raise HTTPException(401, "Invalid API key")
    if row["reset_date"] != today_ist():
        db.execute(
            "UPDATE keys SET audio_used=0, video_used=0, coins_spent=0, reset_date=? WHERE key=?",
            (today_ist(), key),
        )
        db.commit()
        row = db.execute("SELECT * FROM keys WHERE key=?", (key,)).fetchone()
    return row


def consume(key, kind):
    """kind = 'audio' ya 'video'. Free limit, phir coins (agar enabled)."""
    if not key:
        raise HTTPException(401, "API key missing (?key= ya X-API-Key)")
    with lock:
        row = get_row(key)
        if row["banned"]:
            raise HTTPException(403, "This API key is banned")
        used, limit = row[f"{kind}_used"], row[f"{kind}_limit"]
        if used < limit:
            db.execute(f"UPDATE keys SET {kind}_used={kind}_used+1 WHERE key=?", (key,))
        elif row["use_coins"] and row["coins"] >= COIN_COST:
            db.execute(
                "UPDATE keys SET coins=coins-?, coins_spent=coins_spent+? WHERE key=?",
                (COIN_COST, COIN_COST, key),
            )
        else:
            raise HTTPException(429, "Daily limit reached")
        db.commit()


def refund(key, kind):
    """Extraction fail ho jaye to usage wapas."""
    with lock:
        db.execute(f"UPDATE keys SET {kind}_used=MAX({kind}_used-1,0) WHERE key=?", (key,))
        db.commit()


# ---------------- EXTRACTOR ----------------
_up_headers = {}   # (kind, video_id) -> yt-dlp ke http headers (sirf server ke andar)


def extract(video_id, kind, q="normal"):
    ck = (kind, video_id, q)
    hit = cache.get(ck)
    if hit and hit[0] > time.time():
        return {**hit[1], "cached": True}

    fmt = "best" if kind == "live" else fmt_for(kind, q)
    tries = CLIENT_TRIES
    if good_client["set"]:
        tries = [good_client["v"]] + [c for c in CLIENT_TRIES if c != good_client["v"]]
    info, last_err = None, None
    for clients, use_ck in tries:
        opts = {
            "format": fmt,
            "quiet": True,
            "noplaylist": True,
            "skip_download": True,
            "cachedir": YT_CACHE_DIR,
            **js_runtime_opts(),
        }
        if clients:
            opts["extractor_args"] = {"youtube": {"player_client": clients}}
        if COOKIES_FILE and use_ck:
            opts["cookiefile"] = COOKIES_FILE
        if PROXY:
            opts["proxy"] = PROXY
        try:
            with yt_dlp.YoutubeDL(opts) as y:
                info = y.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
            good_client["v"], good_client["set"] = (clients, use_ck), True
            break
        except Exception as e:
            last_err = e
            print(f"[EXTRACT TRY FAIL] {video_id} client={clients}: {str(e)[:150]}", flush=True)
    if info is None:
        raise HTTPException(502, f"Extraction failed: {str(last_err)[:200]}")

    if kind == "live" and not info.get("is_live"):
        raise HTTPException(400, "Ye video live nahi hai")

    url = info.get("url") or (info.get("requested_formats") or [{}])[0].get("url")
    if not url:
        raise HTTPException(502, "Stream URL nahi mila")

    fmt0 = (info.get("requested_formats") or [info])[0]
    _up_headers[(kind, video_id, q)] = fmt0.get("http_headers") or info.get("http_headers") or {}
    data = {
        "id": video_id,
        "title": info.get("title"),
        "duration": info.get("duration"),
        "thumbnail": info.get("thumbnail"),
        "is_live": bool(info.get("is_live")),
        "url": url,
    }
    cache[ck] = (time.time() + CACHE_TTL, data)
    return {**data, "cached": False}


def valid_id(video_id):
    if not VID_RE.match(video_id):
        raise HTTPException(400, "Invalid video id")


# ---------------- PUBLIC API ----------------
@app.get("/api/audio/{video_id}")
def audio(video_id: str, key: str = Query(None), x_api_key: str = Header(None)):
    k = key or x_api_key
    valid_id(video_id)
    consume(k, "audio")
    try:
        return extract(video_id, "audio")
    except HTTPException:
        refund(k, "audio")
        raise


@app.get("/api/video/{video_id}")
def video(video_id: str, key: str = Query(None), x_api_key: str = Header(None)):
    k = key or x_api_key
    valid_id(video_id)
    consume(k, "video")
    try:
        return extract(video_id, "video")
    except HTTPException:
        refund(k, "video")
        raise


@app.get("/api/live/{live_video_id}")
def live(live_video_id: str, key: str = Query(None), x_api_key: str = Header(None)):
    k = key or x_api_key
    valid_id(live_video_id)
    consume(k, "video")  # live video quota se count hota hai
    try:
        return extract(live_video_id, "live")
    except HTTPException:
        refund(k, "video")
        raise


@app.get("/api/me")
def me(key: str = Query(None), x_api_key: str = Header(None)):
    with lock:
        r = get_row(key or x_api_key)
    return {
        "audio": {"used": r["audio_used"], "limit": r["audio_limit"]},
        "video": {"used": r["video_used"], "limit": r["video_limit"]},
        "coins": round(r["coins"], 4),
        "use_coins": bool(r["use_coins"]),
        "coins_spent_today": round(r["coins_spent"], 4),
        "resets_at": "00:00 IST",
    }


@app.post("/api/coins/toggle")
def toggle_coins(enabled: bool, key: str = Query(None), x_api_key: str = Header(None)):
    k = key or x_api_key
    with lock:
        get_row(k)
        db.execute("UPDATE keys SET use_coins=? WHERE key=?", (int(enabled), k))
        db.commit()
    return {"use_coins": enabled}


@app.post("/api/reset-key")
def reset_key(key: str = Query(None), x_api_key: str = Header(None)):
    """Purani key ki jagah nayi key (usage/coins carry ho jaate hain)."""
    old = key or x_api_key
    new = KEY_PREFIX + secrets.token_hex(16)
    with lock:
        get_row(old)
        db.execute("UPDATE keys SET key=? WHERE key=?", (new, old))
        db.commit()
    return {"key": new}


# ---------------- ADMIN ----------------
def admin(x_admin_key):
    if x_admin_key != ADMIN_KEY:
        raise HTTPException(403, "Forbidden")


@app.post("/admin/create-key")
def create_key(owner: str = "user", x_admin_key: str = Header(None)):
    admin(x_admin_key)
    k = KEY_PREFIX + secrets.token_hex(16)
    with lock:
        db.execute(
            "INSERT INTO keys (key, owner, audio_limit, video_limit, reset_date, created_at) VALUES (?,?,?,?,?,?)",
            (k, owner, AUDIO_LIMIT, VIDEO_LIMIT, today_ist(), datetime.now(IST).isoformat()),
        )
        db.commit()
    return {"key": k, "owner": owner}


@app.post("/admin/add-coins")
def add_coins(key: str, amount: float, x_admin_key: str = Header(None)):
    admin(x_admin_key)
    with lock:
        get_row(key)
        db.execute("UPDATE keys SET coins=coins+? WHERE key=?", (amount, key))
        db.commit()
    return {"ok": True}


@app.get("/")
def root():
    return {"status": "ok", "docs": "/docs"}


# ---------------- BOOT KEY (restart par key na ude) ----------------
if BOOT_KEY:
    db.execute(
        "INSERT OR IGNORE INTO keys (key, owner, audio_limit, video_limit, reset_date, created_at) VALUES (?,?,?,?,?,?)",
        (BOOT_KEY, "boot", AUDIO_LIMIT, VIDEO_LIMIT, today_ist(), datetime.now(IST).isoformat()),
    )
    db.commit()


# ---------------- /download : file bhejna (bot ke liye) ----------------
import glob
import tempfile
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

DL_DIR = os.getenv("CACHE_DIR") or os.path.join(tempfile.gettempdir(), "mdl")
os.makedirs(DL_DIR, exist_ok=True)

# yt-dlp ka apna cache volume me nahi, /tmp me rahega (volume full hone ki wajah yehi tha)
YT_CACHE_DIR = os.path.join(tempfile.gettempdir(), "ytdlp-cache")
os.makedirs(YT_CACHE_DIR, exist_ok=True)
_old_yt_cache = os.path.join(os.path.dirname(DL_DIR.rstrip("/")), "ytdlp-cache")
if os.path.abspath(_old_yt_cache) != os.path.abspath(YT_CACHE_DIR):
    shutil.rmtree(_old_yt_cache, ignore_errors=True)   # volume se purana cache saaf


def parse_id(s):
    s = (s or "").strip()
    if VID_RE.match(s):
        return s
    m = re.search(r"(?:v=|youtu\.be/|/shorts/|/live/|/embed/)([\w-]{11})", s)
    if m:
        return m.group(1)
    raise HTTPException(400, "Invalid video id/url")


HAS_FFMPEG = bool(shutil.which("ffmpeg"))
VIDEO_FMT_HTTP = "best[height<=720][ext=mp4][protocol^=http]/best[ext=mp4][protocol^=http]/best[protocol^=http]"
VIDEO_FMT = (
    "bv*[height<=720][ext=mp4]+ba[ext=m4a]/" + VIDEO_FMT_HTTP if HAS_FFMPEG else VIDEO_FMT_HTTP
)


AUDIO_FMT = {
    "low": "bestaudio[ext=m4a][abr<=64]/worstaudio[ext=m4a]/worstaudio",
    "normal": "bestaudio[ext=m4a][abr<=130]/bestaudio[ext=m4a]/bestaudio/best",
    "high": "bestaudio[ext=m4a]/bestaudio/best",
}
VIDEO_H = {"low": 240, "normal": 360, "hd": 720}


def fmt_for(kind, q):
    """Quality (q) ke hisaab se yt-dlp format. Video: sirf seedhi mp4 (audio saath), HD me ffmpeg ho to jodta hai."""
    if kind == "audio":
        return AUDIO_FMT.get(q, AUDIO_FMT["normal"])
    h = VIDEO_H.get(q, 360)
    http = (f"best[height<={h}][ext=mp4][protocol^=http]/best[height<={h}][protocol^=http]/"
            "best[ext=mp4][protocol^=http]/best[protocol^=http]")
    if q == "hd" and HAS_FFMPEG:
        return f"bv*[height<={h}][ext=mp4]+ba[ext=m4a]/" + http
    return http


def _playable(p):
    """File ke shuru ke bytes dekho: sach me mp4/m4a/webm hai ya kharab (jaise HLS .ts)?"""
    try:
        with open(p, "rb") as f:
            h = f.read(12)
        return h[4:8] == b"ftyp" or h[:4] == b"\x1a\x45\xdf\xa3"
    except Exception:
        return False


def find_file(kind, vid):
    files = [p for p in glob.glob(os.path.join(DL_DIR, f"{kind}_{vid}.*")) if not p.endswith((".part", ".ytdl"))]
    return files[0] if files else None


FAST_CLIENT = os.getenv("FAST_CLIENT", "android_vr")   # "off" likho to band
CLIENT_TRIES = (
    [([FAST_CLIENT], False)] if FAST_CLIENT and FAST_CLIENT != "off" else []
) + [(None, True), (["tv"], True), (["mweb"], True), (["ios"], True)]


def find_js_runtime():
    """deno/node/bun dhundho (pip wala nodejs-wheel-binaries bhi)."""
    for rt in ("deno", "node", "bun"):
        p = shutil.which(rt)
        if p:
            return rt, p
    cand = os.path.join(os.path.dirname(sys.executable), "node")
    if os.path.exists(cand):
        return "node", cand
    try:
        import nodejs_wheel
        base = os.path.dirname(nodejs_wheel.__file__)
        for sub in ("bin/node", "node", "bin/node.exe"):
            c = os.path.join(base, sub)
            if os.path.exists(c):
                return "node", c
    except Exception:
        pass
    return None, None


def js_runtime_opts():
    rt, path = find_js_runtime()
    opts = {"remote_components": ["ejs:github"]}
    if rt:
        opts["js_runtimes"] = {rt: {"path": path}}
    return opts


def fetch_file(vid, kind, q="normal"):
    """yt-dlp se file download karke path return karo (kai YouTube clients try karta hai)."""
    t0 = time.time()
    name = kind if q == "normal" else f"{kind}-{q}"   # alag quality = alag cache file
    existing = find_file(name, vid)
    if existing and not _playable(existing):
        try:
            os.remove(existing)       # purani kharab file hatao
        except Exception:
            pass
        existing = None
    if existing and os.path.getsize(existing) > 0:
        try:
            os.utime(existing, None)  # popular files cache me rahein
        except Exception:
            pass
        print(f"[TIMING] CACHE HIT {kind} {vid}", flush=True)
        return existing
    fmt = fmt_for(kind, q)
    last_err = None
    tries = CLIENT_TRIES
    if good_client["set"]:  # jo client pichli baar chala, use pehle try karo
        tries = [good_client["v"]] + [c for c in CLIENT_TRIES if c != good_client["v"]]
    cleanup_cache()
    for clients, use_ck in tries:
        marks = {}
        t_try = time.time()
        opts = {
            "format": fmt,
            "outtmpl": os.path.join(DL_DIR, f"{name}_{vid}.%(ext)s"),
            "quiet": True,
            "noplaylist": True,
            "progress_hooks": [lambda d, m=marks: m.setdefault("first", time.time())],
            **({"merge_output_format": "mp4"} if (kind == "video" and q == "hd" and HAS_FFMPEG) else {}),
            "cachedir": YT_CACHE_DIR,
            **js_runtime_opts(),
        }
        if clients:
            opts["extractor_args"] = {"youtube": {"player_client": clients}}
        if COOKIES_FILE and use_ck:
            opts["cookiefile"] = COOKIES_FILE
        if PROXY:
            opts["proxy"] = PROXY
        try:
            with yt_dlp.YoutubeDL(opts) as y:
                y.download([f"https://www.youtube.com/watch?v={vid}"])
            path = find_file(name, vid)
            if path and os.path.getsize(path) > 0 and not _playable(path):
                print(f"[DOWNLOAD] {vid} file playable nahi hai ({os.path.basename(path)}), agla client try", flush=True)
                os.remove(path)
                last_err = Exception("downloaded file is not playable")
                path = None
            if path and os.path.getsize(path) > 0:
                good_client["v"], good_client["set"] = (clients, use_ck), True
                fs = marks.get("first", time.time())
                print(f"[TIMING] {kind} {vid} client={clients} total={time.time() - t0:.1f}s "
                      f"extract={fs - t_try:.1f}s download={time.time() - fs:.1f}s "
                      f"size={os.path.getsize(path) / 1048576:.2f}MB", flush=True)
                return path
        except Exception as e:
            last_err = e
            print(f"[DOWNLOAD TRY FAIL] {vid} client={clients}: {str(e)[:200]}", flush=True)
    raise HTTPException(502, f"Download failed: {str(last_err)[:300]}")


good_client = {"v": None, "set": False}
_yc = os.getenv("YT_CLIENT")   # jaise: tv  ya  android_vr  ya  default
if _yc:
    good_client = {"v": (None if _yc == "default" else [c.strip() for c in _yc.split(",")], True), "set": True}
CACHE_TTL_FILES = int(os.getenv("FILE_CACHE_TTL", "21600"))   # seconds (6 ghante)
CACHE_MAX_MB = int(os.getenv("FILE_CACHE_MB", "250"))          # volume 500MB ka hai, isliye chhota
MIN_FREE_MB = int(os.getenv("MIN_FREE_MB", "100"))             # itni jagah hamesha khali rahe


def _rm(p):
    try:
        os.remove(p)
        return True
    except Exception:
        return False


def cleanup_cache():
    """Purani files hatao: time limit, size limit aur minimum free space ke hisaab se."""
    try:
        now = time.time()
        files = []
        for p in glob.glob(os.path.join(DL_DIR, "*")):
            if not os.path.isfile(p):
                continue
            m, sz = os.path.getmtime(p), os.path.getsize(p)
            if ".part" in p or p.endswith(".ytdl"):
                if now - m > 3600:       # atki hui adhoori downloads
                    _rm(p)
                continue
            files.append((m, sz, p))
        for item in list(files):
            if now - item[0] > CACHE_TTL_FILES and _rm(item[2]):
                files.remove(item)
        files.sort()
        total = sum(sz for _, sz, _ in files)
        while files and total > CACHE_MAX_MB * 1024 * 1024:
            m, sz, p = files.pop(0)
            _rm(p)
            total -= sz
        while files and shutil.disk_usage(DL_DIR).free < MIN_FREE_MB * 1024 * 1024:
            m, sz, p = files.pop(0)
            _rm(p)
    except Exception as e:
        print(f"[CACHE] cleanup error: {e}", flush=True)


@app.get("/download")
async def download(
    url: str,
    type: str = "audio",
    api_key: str = Query(None),
    key: str = Query(None),
    x_api_key: str = Header(None),
):
    k = api_key or key or x_api_key
    kind = "video" if type == "video" else "audio"
    vid = parse_id(url)
    consume(k, kind)
    try:
        path = await run_in_threadpool(fetch_file, vid, kind)
    except HTTPException:
        refund(k, kind)
        raise
    ext = os.path.splitext(path)[1].lstrip(".") or ("mp4" if kind == "video" else "m4a")
    media = "video/mp4" if kind == "video" else "audio/mp4"
    return FileResponse(
        path,
        media_type=media,
        filename=f"{vid}.{ext}",
    )


@app.get("/admin/diag")
def diag(x_admin_key: str = Header(None)):
    admin(x_admin_key)
    return {
        "yt_dlp": yt_dlp.version.__version__,
        "js_runtime": find_js_runtime(),
        "cookies_loaded": bool(COOKIES_FILE),
        "cookies_size": os.path.getsize(COOKIES_FILE) if COOKIES_FILE else 0,
        "proxy": bool(PROXY),
        "ffmpeg": HAS_FFMPEG,
    }


# ---------------- TELEGRAM KEY-BOT (optional) ----------------
@app.on_event("startup")
async def start_tg_bot():
    token = os.getenv("TG_BOT_TOKEN")
    if not token:
        return
    try:
        import tgbot
        app.state.tg = await tgbot.start_bot(token)
        print("[TG BOT] started", flush=True)
    except Exception as e:
        print(f"[TG BOT] start failed: {e}", flush=True)


@app.on_event("shutdown")
async def stop_tg_bot():
    tg = getattr(app.state, "tg", None)
    if tg:
        try:
            import tgbot
            await tgbot.stop_bot(tg)
        except Exception:
            pass


def warm_extract(vid):
    """Sirf extraction (download nahi) taaki yt-dlp/node/cache pehle se garam ho jaye."""
    opts = {
        "format": "bestaudio/best",
        "quiet": True,
        "noplaylist": True,
        "skip_download": True,
        "cachedir": YT_CACHE_DIR,
        **js_runtime_opts(),
    }
    clients, use_ck = good_client["v"] if good_client["set"] else (None, True)
    if clients:
        opts["extractor_args"] = {"youtube": {"player_client": clients}}
    if COOKIES_FILE and use_ck:
        opts["cookiefile"] = COOKIES_FILE
    if PROXY:
        opts["proxy"] = PROXY
    with yt_dlp.YoutubeDL(opts) as y:
        y.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False)


# ---------------- WARMUP (pehli request slow na ho) ----------------
@app.on_event("startup")
async def warmup():
    import threading
    cleanup_cache()   # volume full ho to start hote hi jagah banao

    def _w():
        try:
            t = time.time()
            warm_extract("dQw4w9WgXcQ")
            print(f"[WARMUP] extract ok {time.time() - t:.1f}s", flush=True)
        except Exception as e:
            print(f"[WARMUP] extract fail: {str(e)[:150]}", flush=True)
        ids = ["dQw4w9WgXcQ"] + [x.strip() for x in os.getenv("WARM_IDS", "").split(",") if x.strip()]
        for vid in ids:
            try:
                fetch_file(vid, "audio")
                print(f"[WARMUP] ok {vid}", flush=True)
            except Exception as e:
                print(f"[WARMUP] fail {vid}: {e}", flush=True)

    threading.Thread(target=_w, daemon=True).start()


# ---------------- FROSTTUNE APP: search + stream + web app ----------------
from fastapi.staticfiles import StaticFiles

_seen = {}   # (key, video_id, kind) -> time; ek gaane ki seek/range requests ek hi baar quota lein


@app.get("/search")
def search(q: str, key: str = Query(None), x_api_key: str = Header(None)):
    get_row(key or x_api_key)           # sirf key check, quota nahi katta
    q = q.strip()[:100]
    if not q:
        raise HTTPException(400, "Empty search")
    opts = {"quiet": True, "skip_download": True, "extract_flat": True, "cachedir": YT_CACHE_DIR}
    if PROXY:
        opts["proxy"] = PROXY
    if COOKIES_FILE:
        opts["cookiefile"] = COOKIES_FILE
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            info = y.extract_info(f"ytsearch20:{q}", download=False)
    except Exception as e:
        raise HTTPException(502, f"Search failed: {str(e)[:200]}")
    out = []
    for e in (info.get("entries") or []):
        if not e or len(e.get("id") or "") != 11:
            continue
        out.append({
            "id": e["id"], "title": e.get("title"),
            "channel": e.get("channel") or e.get("uploader"),
            "duration": e.get("duration"),
            "thumb": f"https://i.ytimg.com/vi/{e['id']}/mqdefault.jpg",
        })
    return {"results": out}


def _open_upstream(url, headers, rng):
    import urllib.request
    h = {k: v for k, v in (headers or {}).items() if k.lower() not in ("range", "accept-encoding", "cookie")}
    h["Range"] = rng or "bytes=0-"
    return urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=20)


@app.get("/stream/{vid}")
async def stream(request: Request, vid: str, type: str = "audio", q: str = "normal", file: int = 0, key: str = Query(None), x_api_key: str = Header(None)):
    k = key or x_api_key
    kind = "video" if type == "video" else "audio"
    valid_id(vid)
    if q not in ("low", "normal", "high", "hd"):
        q = "normal"
    get_row(k)
    now = time.time()
    for t, ts in list(_seen.items()):
        if now - ts > 3600:
            _seen.pop(t, None)
    tag = (k, vid, kind)
    fresh = tag not in _seen
    if fresh:
        consume(k, kind)
        _seen[tag] = now
    ctype = "video/mp4" if kind == "video" else "audio/mp4"

    # 1) Seedha YouTube se pipe karo: pehla chunk aate hi play shuru, seek bhi chalta hai
    up = None
    try:
        if file or (kind == "video" and q == "hd" and HAS_FFMPEG):   # HD jodna padta hai -> file tareeka
            # app ne bola: seedha pipe mat karo, file wala tareeka
            raise LookupError
        info = await run_in_threadpool(extract, vid, kind, q)
        if any(x in info["url"] for x in ("m3u8", "/manifest/")):
            raise ValueError("HLS link, direct play nahi ho sakta")
        up = await run_in_threadpool(_open_upstream, info["url"], _up_headers.get((kind, vid, q)), request.headers.get("range"))
        ct = (up.headers.get("Content-Type") or "").lower()
        if not (ct.startswith(("audio/", "video/")) or ct == "application/octet-stream"):
            up.close()
            up = None
            raise ValueError(f"bad content-type {ct}")
    except LookupError:
        pass
    except Exception as e:
        cache.pop((kind, vid, q), None)       # purana/expired link hatao
        print(f"[STREAM] direct fail {vid}: {str(e)[:150]}", flush=True)
    if up is not None:
        hdrs = {"Accept-Ranges": "bytes", "Cache-Control": "no-store"}
        for h in ("Content-Length", "Content-Range"):
            if up.headers.get(h):
                hdrs[h] = up.headers[h]

        def gen():
            try:
                while True:
                    b = up.read(256 * 1024)
                    if not b:
                        break
                    yield b
            finally:
                up.close()

        return StreamingResponse(gen(), status_code=up.status, media_type=up.headers.get("Content-Type") or ctype, headers=hdrs)

    # 2) Backup: pehle file download, phir bhejo (purana tareeka)
    try:
        path = await run_in_threadpool(fetch_file, vid, kind, q)
    except HTTPException:
        if fresh:
            _seen.pop(tag, None)
            refund(k, kind)
        raise
    if path.endswith(".webm"):
        ctype = f"{kind}/webm"
    return FileResponse(path, media_type=ctype)


WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
if os.path.isdir(WEB_DIR):
    app.mount("/app", StaticFiles(directory=WEB_DIR, html=True), name="frosttune")
