"""Upload finished Shorts to YouTube (Data API v3) and Instagram (Graph API)."""
import json, time, urllib.parse, urllib.request
from pathlib import Path
from .core import DATA, OUT, StudioError, load, log, save

YT_SECRETS = DATA / "youtube_client_secrets.json"
YT_ACCOUNTS = DATA / "youtube_accounts.json"
IG_ACCOUNTS = DATA / "instagram_accounts.json"
YT_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]


def status():
    yt = load(YT_ACCOUNTS, {}) or {}
    ig = load(IG_ACCOUNTS, {}) or {}
    return {
        "youtube": {
            "has_secrets": YT_SECRETS.exists(),
            "connected": bool(yt),
            "accounts": [{"id": k, "title": v.get("title", k)} for k, v in yt.items()],
        },
        "instagram": {
            "connected": bool(ig),
            "accounts": [{"id": k, "label": v.get("label") or k} for k, v in ig.items()],
        },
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
        from googleapiclient.discovery import build
    except ImportError:
        raise StudioError("Install google-api-python-client and google-auth-oauthlib first")
    flow = InstalledAppFlow.from_client_secrets_file(str(YT_SECRETS), YT_SCOPES)
    creds = flow.run_local_server(port=0, prompt="select_account consent")
    yt = build("youtube", "v3", credentials=creds)
    ch = yt.channels().list(part="snippet", mine=True).execute()
    items = ch.get("items") or []
    cid = items[0]["id"] if items else f"yt_{int(time.time())}"
    title = items[0]["snippet"]["title"] if items else "YouTube Channel"
    accounts = load(YT_ACCOUNTS, {}) or {}
    accounts[cid] = {"title": title, "token": json.loads(creds.to_json())}
    save(YT_ACCOUNTS, accounts)
    return {"connected": True, "id": cid, "title": title}


def _read_post(video_dir: Path):
    plan = load(video_dir / "plan.json", {}) or {}
    post_txt = (video_dir / "post.txt").read_text(encoding="utf-8") if (video_dir / "post.txt").exists() else ""
    lines = [l.strip() for l in post_txt.splitlines() if l.strip()]
    title = (lines[0] if lines else plan.get("topic") or video_dir.name)[:95]
    if "#Shorts" not in title:
        title = f"{title[:87]} #Shorts"
    desc = post_txt or title
    return title, desc


def upload_youtube(folder_name: str, privacy: str = "private", account_id: str = ""):
    vdir = OUT / folder_name
    video = vdir / "video.mp4"
    if not video.is_file():
        raise StudioError(f"Video not found: {video}")
    accounts = load(YT_ACCOUNTS, {}) or {}
    if not accounts:
        raise StudioError("YouTube is not connected. Connect a channel in Connections first.")
    aid = account_id if account_id in accounts else next(iter(accounts))
    entry = accounts[aid]
    try:
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import Request
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload
    except ImportError:
        raise StudioError("Install google-api-python-client and google-auth-oauthlib first")

    creds = Credentials.from_authorized_user_info(entry["token"], YT_SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        accounts[aid]["token"] = json.loads(creds.to_json())
        save(YT_ACCOUNTS, accounts)

    title, desc = _read_post(vdir)
    yt = build("youtube", "v3", credentials=creds)
    body = {
        "snippet": {"title": title, "description": desc, "categoryId": "22"},
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
    }
    log(f"Uploading {folder_name} to YouTube ({entry.get('title', aid)}, {privacy})...")
    media = MediaFileUpload(str(video), chunksize=-1, resumable=True, mimetype="video/mp4")
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    vid_id = resp.get("id")
    url = f"https://youtube.com/shorts/{vid_id}"
    log(f"Uploaded to YouTube: {url}")
    return {"id": vid_id, "url": url}


def save_instagram_auth(user_id: str, access_token: str, public_base_url: str = "", label: str = ""):
    if not user_id.strip() or not access_token.strip():
        raise StudioError("Both Instagram User ID and Access Token are required")
    uid = user_id.strip()
    accounts = load(IG_ACCOUNTS, {}) or {}
    accounts[uid] = {
        "label": label.strip() or uid,
        "user_id": uid,
        "access_token": access_token.strip(),
        "public_base_url": public_base_url.strip().rstrip("/"),
    }
    save(IG_ACCOUNTS, accounts)


def _ig_post(path: str, params: dict):
    data = urllib.parse.urlencode(params).encode("utf-8")
    req = urllib.request.Request(f"https://graph.facebook.com/v21.0/{path}", data=data, method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def _ig_get(path: str, params: dict):
    qs = urllib.parse.urlencode(params)
    with urllib.request.urlopen(f"https://graph.facebook.com/v21.0/{path}?{qs}", timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def upload_instagram(folder_name: str, account_id: str = ""):
    vdir = OUT / folder_name
    video = vdir / "video.mp4"
    if not video.is_file():
        raise StudioError(f"Video not found: {video}")
    accounts = load(IG_ACCOUNTS, {}) or {}
    if not accounts:
        raise StudioError("Instagram is not connected. Save an account in Connections first.")
    aid = account_id if account_id in accounts else next(iter(accounts))
    ig = accounts[aid]
    uid, token, base = ig.get("user_id"), ig.get("access_token"), ig.get("public_base_url", "")
    if not base:
        raise StudioError("Instagram Graph API requires a Public Base URL (e.g. ngrok/tunnel) to fetch video.mp4")

    _, desc = _read_post(vdir)
    video_url = f"{base}/outputs/{urllib.parse.quote(folder_name)}/video.mp4"
    log(f"Creating Instagram Reel container for {folder_name} ({ig.get('label', uid)})...")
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
