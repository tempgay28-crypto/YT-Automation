"""Shared helpers: paths, config, Claude calls, ffmpeg, downloads, transcription."""
import json, os, re, shutil, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STYLES, OUT, DATA, MUSIC, FONTS = (ROOT / d for d in ("styles", "outputs", "data", "music", "fonts"))
for d in (STYLES, OUT, DATA, MUSIC):
    d.mkdir(exist_ok=True)
# keep every download inside this folder
os.environ.setdefault("HF_HOME", str(ROOT / "models"))
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")      # the xet transfer mode stalls on some connections
if (ROOT / ".bin").is_dir():
    os.environ["PATH"] = str(ROOT / ".bin") + os.pathsep + os.environ.get("PATH", "")

MODELS = {"opus": "Opus - best edits", "sonnet": "Sonnet - lighter on limits",
          "haiku": "Haiku - fastest", "fable": "Fable - needs paid usage credits",
          "antigravity": "Antigravity (default)"}
EFFORTS = ["low", "medium", "high"]
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class StudioError(Exception):
    """An expected failure, shown to the user as one line."""


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def progress_bar(pct, width=20):
    pct = max(0.0, min(100.0, float(pct)))
    filled = int(round(width * pct / 100.0))
    return f"[{'█' * filled}{'░' * (width - filled)}] {pct:5.1f}%"


def load(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def save(path, obj):
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def config():
    return load(ROOT / "config.json", {})


def slug(s, n=48):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:n].strip("-") or "item"


def run(cmd, timeout=1800, **kw):
    try:
        p = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL,
                           errors="replace", creationflags=NOWIN, timeout=timeout, **kw)
    except subprocess.TimeoutExpired:
        raise StudioError(f"{Path(str(cmd[0])).name} took longer than {timeout}s and was stopped")
    if p.returncode:
        raise StudioError(f"{Path(str(cmd[0])).name} failed: {(p.stderr or p.stdout)[-700:].strip()}")
    return p


# ---------- AI backends (Claude CLI or Antigravity CLI) ----------
def _find_agy():
    found = shutil.which("agy")
    if found:
        return found
    win_agy = Path.home() / ".gemini" / "bin" / "agy.exe"
    if win_agy.exists():
        return str(win_agy)
    raise StudioError("Antigravity CLI (agy) not found on PATH or in ~/.gemini/bin/agy.exe")


def _ask_agy(prompt, schema, model, effort="medium", cwd=None, timeout=1500):
    agy_bin = _find_agy()
    agy_model = model.split(":", 1)[1] if ":" in model else None
    work_dir = Path(cwd) if cwd else DATA
    prompt_file = work_dir / f"._agy_prompt_{os.getpid()}.txt"
    prompt_file.write_text(prompt, encoding="utf-8")
    cmd = [agy_bin, "--output-format", "json", "--json-schema", json.dumps(schema),
           "--dangerously-skip-permissions", "--disable-slash-commands",
           "--effort", effort, "--print-timeout", f"{int(timeout)}s",
           "--add-dir", str(work_dir)]
    if agy_model:
        cmd += ["--model", agy_model]
    cmd += ["-p", f"Read {prompt_file.name} in {work_dir} and follow every instruction in it."]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", cwd=work_dir, timeout=timeout, creationflags=NOWIN)
    except subprocess.TimeoutExpired:
        raise StudioError("Antigravity took too long to answer")
    finally:
        prompt_file.unlink(missing_ok=True)
    try:
        d = json.loads(p.stdout)
    except ValueError:
        raise StudioError(f"Antigravity CLI failed: {(p.stderr or p.stdout)[-400:].strip()}")
    if d.get("status") != "SUCCESS" or d.get("structured_output") is None:
        raise StudioError(f"Antigravity: {str(d.get('response') or d.get('status'))[:400]}")
    return d["structured_output"]


def ask(prompt, schema, model, effort="medium", web=False, cwd=None, timeout=1500):
    if model == "antigravity" or str(model).startswith("agy:"):
        return _ask_agy(prompt, schema, model, effort=effort, cwd=cwd, timeout=timeout)
    tools = (["WebSearch", "WebFetch"] if web else []) + (["Read"] if cwd else [])
    cmd = ["claude", "-p", "--model", model, "--effort", effort, "--output-format", "json",
           "--json-schema", json.dumps(schema), "--no-session-persistence", "--strict-mcp-config",
           "--setting-sources", "", "--permission-mode", "dontAsk", "--tools", ",".join(tools)]
    allowed = [t for t in tools if t != "Read"] + (["Read(./**)"] if cwd else [])
    if allowed:
        cmd += ["--allowedTools", ",".join(allowed)]
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    try:
        p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", cwd=cwd or DATA, env=env, timeout=timeout, creationflags=NOWIN)
    except subprocess.TimeoutExpired:
        raise StudioError("Claude took too long to answer")
    try:
        d = json.loads(p.stdout)
    except ValueError:
        raise StudioError(f"Claude CLI failed: {(p.stderr or p.stdout)[-400:].strip()}")
    if d.get("is_error") or d.get("structured_output") is None:
        raise StudioError(f"Claude: {str(d.get('result') or d.get('subtype'))[:400]}")
    return d["structured_output"]


def obj(props, optional=()):
    return {"type": "object", "properties": props, "additionalProperties": False,
            "required": [k for k in props if k not in optional]}


S, N, B = {"type": "string"}, {"type": "number"}, {"type": "boolean"}


def arr(items):
    return {"type": "array", "items": items}


# ---------- media ----------
def probe(path):
    d = json.loads(run(["ffprobe", "-v", "error", "-show_entries",
                        "stream=codec_type,width,height,r_frame_rate:format=duration", "-of", "json", path]).stdout)
    v = next((s for s in d["streams"] if s["codec_type"] == "video"), {})
    a, b = (v.get("r_frame_rate") or "30/1").split("/")
    return {"w": v.get("width"), "h": v.get("height"), "fps": round(float(a) / float(b or 1), 2) if float(b or 1) else 30,
            "duration": float(d["format"]["duration"]),
            "audio": any(s["codec_type"] == "audio" for s in d["streams"])}


def ytdlp(*args, timeout=90):
    return run([sys.executable, "-m", "yt_dlp", "--no-warnings", "--no-progress", "--socket-timeout", "20", "--retries", "4",
                "--js-runtimes", "node", *args], timeout=timeout)


def is_url(s):
    return bool(re.match(r"https?://", s.strip()))


def _ytdlp_with_progress(args, label, timeout=900):
    cmd = [sys.executable, "-u", "-m", "yt_dlp", "--no-warnings", "--newline", "--progress",
           "--progress-template", "download:%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s",
           "--socket-timeout", "20", "--retries", "4", "--js-runtimes", "node", *[str(a) for a in args]]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, creationflags=NOWIN)
    lines, last_log, last_pct = [], 0.0, -10.0
    deadline = time.monotonic() + timeout
    try:
        for line in proc.stdout:
            if time.monotonic() > deadline:
                proc.kill()
                raise StudioError(f"yt-dlp took longer than {timeout}s and was stopped")
            s = line.strip()
            if s.startswith("download:"):
                parts = [p.strip() for p in s[9:].split("|")]
                m = re.search(r"([\d.]+)", parts[0]) if parts else None
                if m:
                    pct = float(m.group(1))
                    now = time.monotonic()
                    if pct - last_pct >= 10.0 or now - last_log >= 3.0 or pct >= 100.0:
                        speed = parts[1] if len(parts) > 1 and parts[1] != "N/A" else ""
                        eta = parts[2] if len(parts) > 2 and parts[2] != "N/A" else ""
                        extra = ", ".join(x for x in (speed, f"ETA {eta}" if eta else "") if x)
                        log(f"Downloading {label}: {progress_bar(pct)}" + (f" ({extra})" if extra else ""))
                        last_log, last_pct = now, pct
            elif s:
                lines.append(s)
        rc = proc.wait(timeout=max(1, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        proc.kill()
        raise StudioError(f"yt-dlp took longer than {timeout}s and was stopped")
    if rc:
        raise StudioError(f"yt-dlp failed: {chr(10).join(lines)[-700:].strip()}")
    return lines


def fetch(src, folder, name):
    """URL or local file -> local path + metadata."""
    src = src.strip().strip('"')
    if not is_url(src):
        p = Path(src)
        if not p.is_file():
            raise StudioError(f"File not found: {src}")
        return p, {"title": p.stem, "url": str(p), "channel": "own file"}
    hls = "bv*[protocol*=m3u8]+ba[protocol*=m3u8]/b[protocol*=m3u8]/bv*+ba/b"
    for fmt in ("bv*+ba/b", hls, "bv*+ba/b"):  # YouTube sometimes refuses (403) the direct link; its streaming version still works
        try:
            lines = _ytdlp_with_progress(
                ["--no-playlist", "-f", fmt, "-S", "res:1080,vcodec:h264",
                 "--merge-output-format", "mp4", "--max-filesize", "3G", "--print-json",
                 "-o", str(Path(folder) / f"{name}.%(ext)s"), "--", src],
                label=name, timeout=900)
            break
        except StudioError as e:
            err = e
            time.sleep(2)
    else:
        raise err
    d = next(json.loads(l) for l in reversed(lines) if l.lstrip().startswith("{"))
    p = Path(folder) / f"{name}.mp4"
    if not p.exists():
        p = next((f for f in Path(folder).glob(f"{name}.*") if f.suffix.lower() in (".mp4", ".mkv", ".webm", ".mov")), None)
    if not p or not p.exists():
        raise StudioError(f"Download produced no video for {src}")
    return p, {"title": d.get("title"), "channel": d.get("channel") or d.get("uploader"),
               "url": d.get("webpage_url") or src, "description": (d.get("description") or "")[:1500],
               "upload_date": d.get("upload_date"), "language": d.get("language")}


def scene_cuts(path, thresh=0.3, start=0, dur=None):
    cut = ["-ss", str(start)] + (["-t", str(dur)] if dur else [])
    r = run(["ffmpeg", "-hide_banner", *cut, "-i", path, "-an", "-vf",
             f"scale=320:-2,select='gt(scene,{thresh})',metadata=print:file=-", "-f", "null", "-"])
    ts = [float(m) + start for m in re.findall(r"pts_time:([\d.]+)", r.stdout)]
    return [t for i, t in enumerate(ts) if i == 0 or t - ts[i - 1] > 0.25]


def sheet(path, out, start, end, cols=5, rows=5, width=320):
    """Contact sheet; returns the timestamp of every tile (left to right, top to bottom)."""
    n = cols * rows
    step = max((end - start) / n, 0.04)
    fast = ["-skip_frame", "nokey"] if step > 6 else []      # long videos: decode keyframes only
    run(["ffmpeg", "-v", "error", "-y", *fast, "-ss", start, "-t", end - start, "-i", path, "-vf",
         f"fps=1/{step},scale={width}:-2,tile={cols}x{rows}:padding=4", "-frames:v", 1, "-q:v", 4, out])
    return [round(start + step * (i + 0.5), 1) for i in range(n)]


def captions(url, folder, language):
    """YouTube's own word-timed captions: instant, good enough to choose a moment from a long video."""
    if not language or not re.search(r"youtu\.?be", url):      # without a known language we could pick up an auto-dubbed track
        return None
    try:
        ytdlp("--skip-download", "--write-auto-subs", "--sub-langs", f"{language}-orig", "--sub-format", "json3", "-o", str(Path(folder) / "cap.%(ext)s"), "--", url)
        f = next(Path(folder).glob("cap.*.json3"), None)
        if not f:
            return None
        ev, lang = load(f)["events"], f.name.split(".")[1].split("-")[0]
        f.unlink()
    except (StudioError, ValueError, KeyError):
        return None
    w = [[(e["tStartMs"] + s.get("tOffsetMs", 0)) / 1000, 0, s["utf8"].strip()] for e in ev for s in e.get("segs", []) if s["utf8"].strip()]
    for i, x in enumerate(w):
        x[1] = round(min(x[0] + .6, w[i + 1][0] if i + 1 < len(w) else 1e9), 2)
    return {"language": lang, "words": w} if len(w) > 5 else None


_whisper = None


def _model(gpu):
    from faster_whisper import WhisperModel, BatchedInferencePipeline
    return BatchedInferencePipeline(WhisperModel(
        config().get("whisper_model", "large-v3-turbo"), device="cuda" if gpu else "cpu", compute_type="float16" if gpu else "int8",
        cpu_threads=max(4, (os.cpu_count() or 8) // 2), download_root=str(ROOT / "models")))


def _gpu_ready():
    """NVIDIA's speech libraries: used if on PATH or shipped with DaVinci Resolve. Nothing is copied or installed."""
    extra = [config().get("cuda_folder") or r"C:\Program Files\Blackmagic Design\DaVinci Resolve"]
    for d in os.environ["PATH"].split(os.pathsep) + extra:
        if d and (Path(d) / "cublas64_12.dll").is_file() and (Path(d) / "cudnn64_9.dll").is_file():
            if d in extra:
                os.environ["PATH"] += os.pathsep + d
            return True
    return False


def transcribe(path, language=None, song=False):
    """Word-level transcript: {"language", "words": [[start, end, word], ...]}. song=True keeps singing that speech detection drops."""
    global _whisper
    def go(language=language):
        if song:
            segs, info = _whisper.model.transcribe(str(path), word_timestamps=True, vad_filter=False, language=language, condition_on_previous_text=False,
                                                    temperature=[0.0, 0.4, 0.8])
            if info.language == "ur" and not language:      # sung Hindi is usually guessed as Urdu
                return go("hi")
        else:
            segs, info = _whisper.transcribe(str(path), word_timestamps=True, batch_size=4, language=language)
        words, last_log, last_pct = [], 0.0, -10.0
        total = getattr(info, "duration", 0) or 0
        for s in segs:
            for w in (s.words or []):
                if w.word.strip():
                    words.append([round(w.start, 2), round(w.end, 2), w.word.strip()])
            if total > 0:
                pct = min(100.0, (s.end / total) * 100.0)
                now = time.monotonic()
                if pct - last_pct >= 10.0 or now - last_log >= 3.0 or pct >= 100.0:
                    log(f"Transcribing: {progress_bar(pct)} ({s.end:.0f}s / {total:.0f}s)")
                    last_log, last_pct = now, pct
        return {"language": info.language, "words": words}
    if _whisper is None and _gpu_ready():
        try:
            log(f"Loading Whisper model ({config().get('whisper_model', 'large-v3-turbo')}) on GPU...")
            _whisper = _model(True)
            return go()
        except Exception as e:
            log(f"GPU speech failed, using the CPU instead ({str(e)[:120]})")
            _whisper = None
    if _whisper is None:
        log(f"Loading Whisper model ({config().get('whisper_model', 'large-v3-turbo')}) on CPU...")
        _whisper = _model(False)
    return go()


def lines(words, a=0, b=1e9):
    """Transcript as '[12.3-15.0] text' lines for prompts."""
    out, cur = [], []
    for w in words:
        if not a <= w[0] <= b:
            continue
        if cur and (w[0] - cur[-1][1] > 0.6 or cur[-1][2][-1] in ".?!।" or len(cur) >= 18):
            out.append(cur); cur = []
        cur.append(w)
    if cur:
        out.append(cur)
    return "\n".join(f"[{c[0][0]:.1f}-{c[-1][1]:.1f}] {' '.join(w[2] for w in c)}" for c in out)
