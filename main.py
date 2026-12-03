import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone

import httpx
import yt_dlp
from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

# ---------------- CONFIG (env variables) ----------------
ADMIN_KEY = os.getenv("ADMIN_KEY", "change-me-admin")   # admin endpoints ke liye
DB_PATH = os.getenv("DB_PATH", "api.db")                # Railway pe volume path do
COOKIES_FILE = os.getenv("COOKIES_FILE")                # optional: cookies.txt
PROXY = os.getenv("PROXY")                              # optional: http://user:pass@host:port
AUDIO_LIMIT = int(os.getenv("AUDIO_LIMIT", "500"))
VIDEO_LIMIT = int(os.getenv("VIDEO_LIMIT", "50"))
COIN_COST = 0.001
CACHE_TTL = int(os.getenv("CACHE_TTL", "600"))          # seconds
BOOT_KEY = os.getenv("BOOT_KEY")                        # optional: fixed key jo restart par bhi bani rahe
CHUNK = 8 * 1024 * 1024                                 # proxy chunk size
IST = timezone(timedelta(hours=5, minutes=30))
VID_RE = re.compile(r"^[\w-]{11}$")

app = FastAPI(title="My Music API")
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
def extract(video_id, kind):
    ck = (kind, video_id)
    hit = cache.get(ck)
    if hit and hit[0] > time.time():
        return {**hit[1], "cached": True}

    fmt = {
        "audio": "bestaudio[ext=m4a]/bestaudio/best",
        "video": "best[height<=720][ext=mp4]/best[ext=mp4]/best",
        "live": "best",
    }[kind]
    opts = {"format": fmt, "quiet": True, "noplaylist": True, "skip_download": True}
    if COOKIES_FILE:
        opts["cookiefile"] = COOKIES_FILE
    if PROXY:
        opts["proxy"] = PROXY

    try:
        with yt_dlp.YoutubeDL(opts) as y:
            info = y.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
    except Exception as e:
        raise HTTPException(502, f"Extraction failed: {str(e)[:200]}")

    if kind == "live" and not info.get("is_live"):
        raise HTTPException(400, "Ye video live nahi hai")

    url = info.get("url") or (info.get("requested_formats") or [{}])[0].get("url")
    if not url:
        raise HTTPException(502, "Stream URL nahi mila")

    data = {
        "id": video_id,
        "title": info.get("title"),
        "duration": info.get("duration"),
        "thumbnail": info.get("thumbnail"),
        "is_live": bool(info.get("is_live")),
        "url": url,
        "headers": info.get("http_headers") or {},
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
    new = "music_" + secrets.token_hex(16)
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
    k = "music_" + secrets.token_hex(16)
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


# ---------------- /download : file proxy (bot ke liye) ----------------
def parse_id(s):
    s = (s or "").strip()
    if VID_RE.match(s):
        return s
    m = re.search(r"(?:v=|youtu\.be/|/shorts/|/live/|/embed/)([\w-]{11})", s)
    if m:
        return m.group(1)
    raise HTTPException(400, "Invalid video id/url")


async def proxy_stream(url, headers):
    hdrs = {k: v for k, v in (headers or {}).items() if k.lower() in ("user-agent", "accept-language")}
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as c:
        start, total = 0, None
        while total is None or start < total:
            r = await c.get(url, headers={**hdrs, "Range": f"bytes={start}-{start + CHUNK - 1}"})
            if r.status_code == 200:      # server ne range support nahi kiya
                yield r.content
                return
            if r.status_code != 206 or not r.content:
                return
            tail = r.headers.get("content-range", "").split("/")[-1]
            total = int(tail) if tail.isdigit() else start + len(r.content)
            yield r.content
            start += len(r.content)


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
        data = await run_in_threadpool(extract, vid, kind)
    except HTTPException:
        refund(k, kind)
        raise
    media = "video/mp4" if kind == "video" else "audio/mp4"
    ext = "mp4" if kind == "video" else "m4a"
    return StreamingResponse(
        proxy_stream(data["url"], data.get("headers")),
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{vid}.{ext}"'},
    )
