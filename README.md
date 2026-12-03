# My Music API

## Run (local)
pip install -r requirements.txt
ADMIN_KEY=meri-secret uvicorn main:app --reload

## Key banao
curl -X POST "http://localhost:8000/admin/create-key?owner=test" -H "X-Admin-Key: meri-secret"

## Use
curl "http://localhost:8000/api/audio/dQw4w9WgXcQ?key=music_xxx"
curl "http://localhost:8000/api/me?key=music_xxx"

## Railway deploy
1. GitHub repo push karo, Railway me "Deploy from repo".
2. Variables: ADMIN_KEY (zaroor badlo), DB_PATH=/data/api.db
3. Volume banao aur /data pe mount karo (warna redeploy pe keys ud jayengi).
4. YouTube block kare to: COOKIES_FILE ya PROXY variable set karo.
5. yt-dlp ko time-to-time update rakho: pip install -U yt-dlp
