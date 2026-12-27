"""Upload finished Shorts to YouTube (Data API v3) and Instagram (Graph API)."""
import json, time, urllib.parse, urllib.request
from pathlib import Path
from .core import DATA, OUT, StudioError, load, log, save

YT_SECRETS = DATA / "youtube_client_secrets.json"
YT_TOKEN = DATA / "youtube_token.json"
IG_AUTH = DATA / "instagram_auth.json"
YT_SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def status():
    ig = load(IG_AUTH, {}) or {}
    return {
        "youtube": {"has_secrets": YT_SECRETS.exists(), "connected": YT_TOKEN.exists()},
        "instagram": {"connected": bool(ig.get("user_id") and ig.get("access_token")),
                      "user_id": ig.get("user_id", "")},
    }


def save_youtube_secrets(raw_json: str):
    try:
        data = json.loads(raw_json)
    except ValueError as e:
        raise StudioError(f"Invalid client_secrets.json: {e}")
    if "installed" not in data and "web" not in data:
        raise StudioError("client_secrets.json must be an OAuth 2.0 Desktop/Web client JSON")
    YT_SECRETS.write_text(json.dumps(data, indent=2), encoding="utf-8")


def connect_youtube():
    if not YT_SECRETS.exists():
        raise StudioError("Save youtube_client_secrets.json first")
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        raise StudioError("Install google-api-python-client and google-auth-oauthlib first")
    flow = InstalledAppFlow.from_client_secrets_file(str(YT_SECRETS), YT_SCOPES)
    creds = flow.run_local_server(port=0)
    YT_TOKEN.write_text(creds.to_json(), encoding="utf-8")
    return {"connected": True}


def _read_post(video_dir: Path):
    plan = load(video_dir / "plan.json", {}) or {}
    post_txt = (video_dir / "post.txt").read_text(encoding="utf-8") if (video_dir / "post.txt").exists() else ""
    lines = [l.strip() for l in post_txt.splitlines() if l.strip()]
    title = (lines[0] if lines else plan.get("topic") or video_dir.name)[:95]
    if "#Shorts" not in title:
        title = f"{title[:87]} #Shorts"
    desc = post_txt or title
    return title, desc


def upload_youtube(folder_name: str, privacy: str = "private"):
    vdir = OUT / folder_name
    video = vdir / "video.mp4"
    if not video.is_file():
        raise StudioError(f"Video not found: {video}")
    if not YT_TOKEN.exists():
        raise StudioError("YouTube is not connected. Connect it in Page settings first.")
    try:
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import Request
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload
    except ImportError:
        raise StudioError("Install google-api-python-client and google-auth-oauthlib first")

    creds = Credentials.from_authorized_user_file(str(YT_TOKEN), YT_SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        YT_TOKEN.write_text(creds.to_json(), encoding="utf-8")

    title, desc = _read_post(vdir)
    yt = build("youtube", "v3", credentials=creds)
    body = {
        "snippet": {"title": title, "description": desc, "categoryId": "22"},
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
    }
    log(f"Uploading {folder_name} to YouTube ({privacy})...")
    media = MediaFileUpload(str(video), chunksize=-1, resumable=True, mimetype="video/mp4")
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    vid_id = resp.get("id")
    url = f"https://youtube.com/shorts/{vid_id}"
    log(f"Uploaded to YouTube: {url}")
    return {"id": vid_id, "url": url}


def save_instagram_auth(user_id: str, access_token: str, public_base_url: str = ""):
    if not user_id.strip() or not access_token.strip():
        raise StudioError("Both Instagram User ID and Access Token are required")
    save(IG_AUTH, {
        "user_id": user_id.strip(),
        "access_token": access_token.strip(),
        "public_base_url": public_base_url.strip().rstrip("/"),
    })


def _ig_post(path: str, params: dict):
    data = urllib.parse.urlencode(params).encode("utf-8")
    req = urllib.request.Request(f"https://graph.facebook.com/v21.0/{path}", data=data, method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def _ig_get(path: str, params: dict):
    qs = urllib.parse.urlencode(params)
    with urllib.request.urlopen(f"https://graph.facebook.com/v21.0/{path}?{qs}", timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def upload_instagram(folder_name: str):
    vdir = OUT / folder_name
    video = vdir / "video.mp4"
    if not video.is_file():
        raise StudioError(f"Video not found: {video}")
    ig = load(IG_AUTH, {}) or {}
    uid, token, base = ig.get("user_id"), ig.get("access_token"), ig.get("public_base_url", "")
    if not uid or not token:
        raise StudioError("Instagram is not connected. Save your User ID and Access Token first.")
    if not base:
        raise StudioError("Instagram Graph API requires a Public Base URL (e.g. ngrok/tunnel) to fetch video.mp4")

    _, desc = _read_post(vdir)
    video_url = f"{base}/outputs/{urllib.parse.quote(folder_name)}/video.mp4"
    log(f"Creating Instagram Reel container for {folder_name}...")
    c = _ig_post(f"{uid}/media", {
        "media_type": "REELS",
        "video_url": video_url,
        "caption": desc[:2200],
        "access_token": token,
    })
    cid = c.get("id")
    if not cid:
        raise StudioError(f"Instagram container failed: {c}")

    for _ in range(30):
        st = _ig_get(cid, {"fields": "status_code", "access_token": token})
        code = st.get("status_code")
        if code == "FINISHED":
            break
        if code == "ERROR":
            raise StudioError(f"Instagram processing failed: {st}")
        time.sleep(4)
    else:
        raise StudioError("Instagram processing timed out")

    pub = _ig_post(f"{uid}/media_publish", {"creation_id": cid, "access_token": token})
    log(f"Published to Instagram: {pub.get('id')}")
    return {"id": pub.get("id")}
