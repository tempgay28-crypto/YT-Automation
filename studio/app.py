"""Small local page. Only this computer can reach it."""
import queue, threading, webbrowser
from flask import Flask, abort, jsonify, request, send_from_directory
from .core import *
from . import schedule, stats, upload
from .style import all_styles

PORT = 5180
app = Flask(__name__)
jobs, todo = [], queue.Queue()


def worker():
    while True:
        j = todo.get()
        j["state"] = "running"
        p = subprocess.Popen([sys.executable, "-u", "-m", "studio", *j["args"]], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, encoding="utf-8", errors="replace", creationflags=NOWIN)
        for ln in p.stdout:
            j["log"] = (j["log"] + [ln.rstrip()])[-60:]
        j["state"] = "done" if p.wait() == 0 else "failed"


def start(title, args):
    j = {"id": len(jobs) + 1, "title": title, "args": args, "state": "waiting", "log": []}
    jobs.append(j); todo.put(j)
    return jsonify(ok=True)


@app.before_request
def guard():     # stop other websites from driving this page
    if request.host.split(":")[0] not in ("127.0.0.1", "localhost") or (request.method == "POST" and request.headers.get("X-Studio") != "1"):
        abort(403)


@app.errorhandler(StudioError)
def bad(e):
    return jsonify(error=str(e)), 400


def opts(d, style=True):
    """Validated settings shared by 'make' and schedules."""
    if d.get("model") not in MODELS or d.get("effort") not in EFFORTS:
        raise StudioError("Pick a model and effort")
    if style and d.get("style") not in all_styles():
        raise StudioError("Pick a style first")
    return {k: d.get(k) for k in ("text", "style", "model", "effort", "footage", "music", "vertical")}


@app.get("/")
def page():
    return send_from_directory(Path(__file__).parent, "page.html")


@app.get("/api/state")
def state():
    vids = []
    for f in sorted(OUT.glob("*/plan.json"), reverse=True)[:30]:
        p = load(f)
        vids.append({"dir": f.parent.name, **{k: p.get(k) for k in ("topic", "style", "approved", "score", "problems", "seconds")},
                     "post": (f.parent / "post.txt").read_text(encoding="utf-8")})
    return jsonify(models=MODELS, efforts=EFFORTS, config=config(), videos=vids, jobs=[{k: j[k] for k in ("id", "title", "state", "log")} for j in jobs[-6:]][::-1],
                   styles=[{"key": k, **{x: s.get(x) for x in ("name", "description", "canvas", "duration")}} for k in all_styles() for s in [load(STYLES / f"{k}.json")]],
                   music=[p.name for p in MUSIC.iterdir() if p.suffix.lower() in (".mp3", ".m4a", ".wav", ".aac", ".ogg", ".flac")],
                   schedules=load(schedule.FILE, {}), stats=stats.table(), analysis=load(DATA / "last_analysis.json"),
                   connections=upload.status())


@app.post("/api/<what>")
def act(what):
    d = request.get_json()
    if what == "learn":
        o = opts(d, style=False)
        if not d.get("video", "").strip():
            raise StudioError("Paste a reference video link or file path")
        return start("Learn style", ["learn", "--model", o["model"], "--effort", o["effort"], *(["--name", d["name"]] if d.get("name") else []), "--", d["video"].strip()])
    if what == "make":
        o = opts(d)
        a = ["make", "--style", o["style"], "--model", o["model"], "--effort", o["effort"], "--footage", "any" if o["footage"] == "any" else "cc"]
        a += (["--music", o["music"]] if o["music"] else []) + (["--vertical"] if o["vertical"] else [])
        return start((o["text"] or "Trending topic")[:80], a + ["--", o["text"] or ""])
    if what == "schedule":
        schedule.add(d.get("time"), opts(d)); return jsonify(ok=True)
    if what == "unschedule":
        schedule.remove(str(d["id"])); return jsonify(ok=True)
    if what in ("track", "explain"):
        if not is_url(d.get("url", "")):
            raise StudioError("Paste a video link")
        if what == "track":
            return jsonify(stats.add(d["url"].strip(), d.get("style", "")))
        o = opts(d, style=False)
        return start("Explain performance", ["stats", "--explain", "--model", o["model"], "--", d["url"].strip()])
    if what == "refresh":
        return jsonify(stats.refresh())
    if what == "config":
        c = config()
        c.update({k: str(d[k])[:200] for k in ("handle", "region", "language", "niche") if k in d})
        save(ROOT / "config.json", c); return jsonify(ok=True)
    if what == "yt_secrets":
        upload.save_youtube_secrets(d.get("json", "")); return jsonify(ok=True)
    if what == "yt_connect":
        return jsonify(upload.connect_youtube())
    if what == "ig_auth":
        upload.save_instagram_auth(d.get("user_id", ""), d.get("access_token", ""), d.get("public_base_url", ""), d.get("label", ""))
        return jsonify(ok=True)
    if what == "upload_yt":
        a = ["upload", d.get("dir", ""), "--to", "youtube", "--privacy", d.get("privacy", "private")]
        if d.get("account"):
            a += ["--account", d["account"]]
        return start(f"Upload YouTube: {d.get('dir')}", a)
    if what == "upload_ig":
        a = ["upload", d.get("dir", ""), "--to", "instagram"]
        if d.get("account"):
            a += ["--account", d["account"]]
        return start(f"Upload Instagram: {d.get('dir')}", a)
    abort(404)


@app.get("/out/<path:p>")
def out(p):
    return send_from_directory(OUT, p, conditional=True)


@app.get("/styles/<path:p>")
def style_img(p):
    return send_from_directory(STYLES, p)


def serve(browser=True):
    threading.Thread(target=worker, daemon=True).start()
    url = f"http://127.0.0.1:{PORT}"
    log(f"Open {url}  (Ctrl+C to stop)")
    if browser:
        threading.Timer(1, webbrowser.open, [url]).start()
    app.run("127.0.0.1", PORT, threaded=True)
