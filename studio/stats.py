"""Track how posted videos perform. YouTube gives views; Instagram only shows likes and comments without a login."""
import datetime, statistics
from .core import *

FILE = DATA / "stats.json"


def _pull(url):
    d = json.loads(ytdlp("--skip-download", "--no-playlist", "-J", "--", url).stdout)
    up = datetime.datetime.fromtimestamp(d["timestamp"]) if d.get("timestamp") else \
        datetime.datetime.strptime(d["upload_date"], "%Y%m%d") if d.get("upload_date") else None
    return {"title": (d.get("title") or "")[:120], "text": (d.get("description") or "")[:200], "channel": d.get("channel") or d.get("uploader"),
            "platform": d.get("extractor_key"), "posted": up.isoformat() if up else None, "seconds": d.get("duration"),
            "views": d.get("view_count"), "likes": d.get("like_count"), "comments": d.get("comment_count"),
            "followers": d.get("channel_follower_count")}


def analyse(row):
    s = row["history"][-1]
    age = max(.5, (datetime.datetime.fromisoformat(s["at"]) - datetime.datetime.fromisoformat(row["posted"])).total_seconds() / 86400) if row.get("posted") else None
    v, l, c = s.get("views"), s.get("likes"), s.get("comments")
    out = {"url": row["url"], "title": row["title"], "channel": row["channel"], "platform": row["platform"], "style": row.get("style", ""),
           "views": v, "likes": l, "comments": c, "age_days": round(age, 1) if age else None,
           "per_day": round((v if v is not None else l or 0) / age) if age else None,
           "engagement": round(100 * ((l or 0) + (c or 0)) / v, 2) if v else None,
           "comments_per_100_likes": round(100 * c / l, 2) if l and c is not None else None}
    return out


def add(url, style=""):
    rows = load(FILE, {})
    d = _pull(url)
    old = rows.get(url, {"history": []})
    snap = {"at": datetime.datetime.now().isoformat(timespec="minutes"), **{k: d.pop(k) for k in ("views", "likes", "comments")}}
    rows[url] = {**old, **d, "url": url, "style": style or old.get("style", ""), "history": (old["history"] + [snap])[-200:]}
    save(FILE, rows)
    return analyse(rows[url])


def refresh():
    for u in list(load(FILE, {})):
        try:
            add(u)
        except StudioError as e:
            log(f"Could not update {u}: {str(e)[-150:]}")
    return table()


def table():
    """Every tracked video, compared with the median of its own platform."""
    rows = [analyse(r) for r in load(FILE, {}).values()]
    for p in {r["platform"] for r in rows}:
        g = [r for r in rows if r["platform"] == p]
        med = statistics.median([r["per_day"] or 0 for r in g])
        for r in g:
            r["vs_median"] = round((r["per_day"] or 0) / med, 1) if med else None
    return sorted(rows, key=lambda r: -(r.get("vs_median") or 0))


def lessons():
    """Short summary fed to the research step so new videos lean towards what performs."""
    t = [r for r in table() if r.get("vs_median") is not None]
    if len(t) < 4:
        return "not enough data yet"
    f = lambda rs: "; ".join(f"{r['title'][:80]} [{r['style'] or 'no style'}] {r['vs_median']}x median" for r in rs)
    return f"best: {f(t[:4])}. weakest: {f(t[-3:])}"


def explain(url, model, effort="low"):
    """Watch one video and say why it performed the way it did."""
    import tempfile
    row = add(url)
    with tempfile.TemporaryDirectory(dir=DATA, prefix="explain_") as t:
        t = Path(t)
        path, _ = fetch(url, t, "v")
        i = probe(path)
        tl = sheet(path, t / "sheet.jpg", 0, i["duration"])
        first = sheet(path, t / "hook.jpg", 0, min(3, i["duration"]), 4, 2)
        words = transcribe(path)["words"] if i["audio"] else []
        r = ask(f"""Explain this short video's performance to its maker. Read ./hook.jpg (first 3 seconds, tiles at {first}) and ./sheet.jpg (whole video, tiles at {tl}).
Public numbers: {json.dumps(row, ensure_ascii=False)}. A null means the platform does not publish it; do not guess it.
Transcript: {lines(words)[:5000]}
Separate what you can see from what you are inferring; retention and shares are not visible to you. Be specific to this video.""",
                obj({"verdict": S, "hook": S, "working": arr(S), "hurting": arr(S), "try_next": arr(S)}), model, effort, cwd=t)
    return {**row, "analysis": r}
