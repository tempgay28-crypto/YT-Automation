import argparse, sys
from .core import *


def main():
    p = argparse.ArgumentParser(prog="studio")
    sub = p.add_subparsers(dest="cmd")
    ai = argparse.ArgumentParser(add_help=False)
    ai.add_argument("--model", choices=list(MODELS)); ai.add_argument("--effort", choices=EFFORTS)
    a = sub.add_parser("learn", parents=[ai], help="reference video -> style"); a.add_argument("video"); a.add_argument("--name")
    a = sub.add_parser("make", parents=[ai], help="topic or video link -> finished video (no text = trending topic)")
    a.add_argument("text", nargs="?", default=""); a.add_argument("--style", required=True)
    a.add_argument("--footage", choices=["cc", "any"]); a.add_argument("--music"); a.add_argument("--vertical", action="store_true")
    a = sub.add_parser("stats", parents=[ai], help="track a posted video"); a.add_argument("url"); a.add_argument("--explain", action="store_true")
    a = sub.add_parser("scheduled"); a.add_argument("id")
    a = sub.add_parser("upload"); a.add_argument("dir"); a.add_argument("--to", choices=["youtube", "instagram"], required=True); a.add_argument("--privacy", default="private"); a.add_argument("--account", default="")
    a = sub.add_parser("ui", help="open the local page"); a.add_argument("--no-browser", action="store_true")
    o = p.parse_args()
    if o.cmd == "learn":
        from .style import learn
        learn(o.video, o.model or config()["model"], o.effort or config()["effort"], o.name)
    elif o.cmd == "make":
        from .make import make
        make(o.text, o.style, model=o.model, effort=o.effort, footage=o.footage, music=o.music, vertical=o.vertical)
    elif o.cmd == "stats":
        from . import stats
        r = stats.explain(o.url, o.model or config()["model"], o.effort or "low") if o.explain else stats.add(o.url)
        if o.explain:
            save(DATA / "last_analysis.json", r)
        print(json.dumps(r, indent=2, ensure_ascii=False))
    elif o.cmd == "scheduled":
        from .schedule import FILE
        from .make import make
        sys.stdout = sys.stderr = open(DATA / f"scheduled_{o.id}.log", "a", encoding="utf-8")   # no window at this point
        s = load(FILE, {})[o.id]
        make(s.get("text", ""), s["style"], **{k: s.get(k) for k in ("model", "effort", "footage", "music", "vertical")})
    elif o.cmd == "upload":
        from . import upload
        r = upload.upload_youtube(o.dir, o.privacy, o.account) if o.to == "youtube" else upload.upload_instagram(o.dir, o.account)
        print(json.dumps(r, indent=2))
    else:
        from .app import serve
        serve(not getattr(o, "no_browser", False))


if __name__ == "__main__":
    for s in (sys.stdout, sys.stderr):
        if s:
            s.reconfigure(encoding="utf-8", errors="replace")
    try:
        main()
    except StudioError as e:
        log(f"STOPPED: {e}")
        sys.exit(1)
    except Exception:
        import traceback
        log("ERROR:\n" + traceback.format_exc())
        sys.exit(1)
