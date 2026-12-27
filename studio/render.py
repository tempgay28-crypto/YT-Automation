"""Turns an edit plan + style into the finished video. No AI here: same plan in, same video out."""
import datetime, functools, re, shutil, subprocess, tempfile
from concurrent.futures import ThreadPoolExecutor
import cv2, numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from .core import *
from .style import FONT_LIST

INDIC = re.compile(r"[\u0900-\u097F]")


@functools.lru_cache(512)
def _shaped(text, file, px, stroke):
    """Hindi needs real text shaping, which Pillow lacks on Windows; ffmpeg has it. Returns (mask, left pad, baseline)."""
    pad, w, h = px, int(px * (len(text) * 1.1 + 2)), px * 3
    with tempfile.TemporaryDirectory(dir=DATA, prefix="txt_") as t:
        (Path(t) / "t.txt").write_text(text, encoding="utf-8")
        shutil.copy(FONTS / file, Path(t) / "f.ttf")
        raw = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=black:s={w}x{h}", "-vf",
                              f"drawtext=fontfile=f.ttf:textfile=t.txt:expansion=none:text_shaping=1:fontsize={px}:fontcolor=white:"
                              f"borderw={stroke}:bordercolor=white:x={pad}:y={px * 2}:y_align=baseline,format=gray", "-frames:v", "1", "-f", "rawvideo", "-"],
                             capture_output=True, cwd=t, creationflags=NOWIN)
    if len(raw.stdout) != w * h:
        raise StudioError("ffmpeg could not draw text: " + raw.stderr.decode(errors="replace")[-300:])
    return Image.frombytes("L", (w, h), raw.stdout), pad, px * 2


class Text:
    """One font at one size. All drawing is by baseline so scripts line up."""
    def __init__(self, name, px, text=""):
        self.px, self.indic = max(8, int(px)), bool(INDIC.search(text))
        if self.indic and name not in ("Rozha One", "Khand", "Mukta", "Poppins", "Poppins Italic"):
            name = "Rozha One" if name == "Playfair Display" else "Mukta"
        self.file = FONT_LIST[name]
        self.f = ImageFont.truetype(str(FONTS / self.file), self.px)
        if name in ("Montserrat", "Playfair Display"):
            self.f.set_variation_by_axes([800])

    def getlength(self, text):
        if not INDIC.search(text):
            return self.f.getlength(text)
        box = _shaped(text, self.file, 120, 0)[0].getbbox()
        return (box[2] - 120) * self.px / 120 if box else 0

    def draw(self, d, x, cy, text, fill, stroke=0):
        """Left edge x, optically centred on cy."""
        base = cy + self.px * .35
        if not INDIC.search(text):
            d.text((x, base), text, font=self.f, fill=fill, anchor="ls", stroke_width=stroke, stroke_fill=fill)
        else:
            m, pad, b = _shaped(text, self.file, self.px, stroke)
            d.bitmap((x - pad, base - b), m, fill=fill)


def get_font(name, px, text=""):
    return Text(name, px, text)


def wrap(tokens, font, max_w):
    sp, rows, cur, w = font.getlength(" "), [], [], 0
    for t in tokens:
        tw = font.getlength(t[0])
        if cur and w + sp + tw > max_w:
            rows.append(cur); cur, w = [], 0
        w += tw + (sp if cur else 0)
        cur.append(t)
    return rows + [cur] if cur else rows


def balanced(tokens, font, max_w):
    """Same number of rows as a greedy wrap, but evenly filled."""
    n, best = len(wrap(tokens, font, max_w)), max_w
    while best > max_w * 0.5 and len(wrap(tokens, font, best - 10)) == n:
        best -= 10
    return wrap(tokens, font, best)


def overlay_image(style, plan, W, H, handle):
    """Everything that stays on screen: header, date badge, handle."""
    img = Image.new("RGBA", (W, H))
    d = ImageDraw.Draw(img)
    tall = H / W > 1.6                         # 9:16: stay clear of the app's own buttons
    top, bottom, side = (int(H * .07), int(H * .80), int(W * .06)) if tall else (int(H * .025), int(H * .975), int(W * .035))
    REF = W * 1.25 if tall else H              # sizes were measured on the reference canvas
    h = style["header"]
    if h["show"]:
        x_max, y, rows = W - 2 * side - int(W * .04), top, []
        k, hl, sb = h["kicker"], h["headline"], h["sub"]
        text = plan.get("headline", "").strip()
        hi = plan.get("highlight", "").strip()
        if hl["uppercase"]:
            text, hi = text.upper(), hi.upper()
        a = text.find(hi) if hi else -1
        toks, pos = [], 0
        for w in text.split():
            i = text.index(w, pos); pos = i + len(w)
            toks.append((w, a >= 0 and i < a + len(hi) and pos > a))
        run_ = [t for t in toks if t[1]]
        if run_:
            i = toks.index(run_[0])
            toks[i:i + len(run_)] = [(" ".join(t[0] for t in run_), True)]
        px = hl["size"] * REF
        while True:
            f = get_font(hl["font"], px, text)
            hrows = balanced(toks, f, x_max)
            if px < 20 or (len(hrows) <= max(1, int(hl["max_lines"])) and all(
                    sum(f.getlength(t[0]) for t in r) + f.getlength(" ") * (len(r) - 1) <= x_max for r in hrows)):
                break
            px *= .95
        def small(part, value, lines_max=1):
            p = part["size"] * REF
            f2 = get_font(part["font"], p, value)
            while f2.getlength(value) > x_max * .95 and p > 14:
                p *= .95; f2 = get_font(part["font"], p, value)
            return f2, p
        lh = px * 1.17
        kick = plan.get("kicker", "").strip() if k["show"] else ""
        sub = plan.get("sub", "").strip() if sb["show"] else ""
        kf, kp = small(k, kick) if kick else (None, 0)
        sf, sp_ = small(sb, sub) if sub else (None, 0)
        block = kp * 1.6 + lh * len(hrows) + sp_ * 1.6
        solid = max(h["height"] * REF + (top if tall else 0), top + block)
        fade = max(20, h["fade"] * REF)
        ramp = np.clip((solid + fade - np.arange(H)) / fade, 0, 1)
        ramp = ramp * ramp * (3 - 2 * ramp)
        bg = Image.new("RGBA", (W, H), h["bg"])
        bg.putalpha(Image.fromarray(np.repeat((ramp * 255).astype("uint8")[:, None], W, 1)))
        img.alpha_composite(bg)
        if kick:
            w = kf.getlength(kick); x = (W - w) / 2
            if k["quote_mark"]:
                q = get_font("Playfair Display", kp * 2.6)
                q.draw(d, x - q.getlength("\u201c") - kp * .3, y + kp * 1.45, "\u201c", k["quote_color"])
            kf.draw(d, x, y + kp * .75, kick, k["color"])
            y += kp * 1.6
        sp = f.getlength(" ")
        for r in hrows:
            w = sum(f.getlength(t[0]) for t in r) + sp * (len(r) - 1)
            x, cy = (W - w) / 2, y + lh / 2
            spans, cx = [], x
            for t in r:
                spans.append((cx, cx + f.getlength(t[0]), t)); cx += f.getlength(t[0]) + sp
            hot = [s for s in spans if s[2][1]]
            if hot:
                d.rectangle((hot[0][0] - px * .16, y + lh * .03, hot[-1][1] + px * .16, y + lh * .97), fill=hl["highlight_bg"])
            for x0, _, t in spans:
                f.draw(d, x0, cy, t[0], hl["highlight_color"] if t[1] else hl["color"])
            y += lh
        if sub:
            sf.draw(d, (W - sf.getlength(sub)) / 2, y + sp_ * .8, sub, sb["color"])
        plan["_header_px"] = int(solid)
    if style["badge"]["show"]:
        b, s = style["badge"], int(W * .082)
        try:
            now = datetime.date.fromisoformat(plan.get("event_date", ""))
        except ValueError:
            now = datetime.date.today()
        x, y1 = side, bottom
        d.rounded_rectangle((x, y1 - int(s * 1.25), x + s, y1), int(s * .06), fill=b["bg"])
        d.text((x + s / 2, y1 - s * .84), f"{now.day:02d}", font=get_font("Anton", s * .62).f, fill=b["color"], anchor="mm")
        d.text((x + s / 2, y1 - s * .24), now.strftime("%b").upper(), font=get_font("Anton", s * .34).f, fill=b["color"], anchor="mm")
    hd = style["handle"]
    if hd["show"] and handle:
        f = get_font("Montserrat", W * .021).f
        pos = {"bottom-right": (W - side, bottom, "rs"), "top-right": (W - side, top + W * .02, "rs"), "bottom-left": (side, bottom, "ls")}[hd["position"]]
        d.text(pos[:2], handle, font=f, fill=hd["color"], anchor=pos[2])
    return img


def group_words(words, stack):
    """[(start, end, [visible words])]: words pile up to `stack`, then clear."""
    out, cur = [], []
    for i, (a, b, w) in enumerate(words):
        nxt = words[i + 1][0] if i + 1 < len(words) else b + .35
        if len(cur) >= stack or (cur and a - words[i - 1][1] > .45) or (cur and cur[-1][-1] in ".?!,।"):
            cur = []
        cur = cur + [w]
        out.append((a, max(a + .08, min(nxt, b + .5)), [re.sub(r"[.,!?।\"“”]+$", "", x) or x for x in cur]))
    return out


def word_mask(ws, st, W, H):
    k = len(ws)
    base = st["size"] * (W * 1.25 if H / W > 1.6 else H) * (1 if k == 1 else .72 if k == 2 else .56)
    ims = []
    for w in ws:
        w = w.upper() if st["uppercase"] else w
        px = base
        f = get_font(st["font"], px, w)
        sq = st["squeeze"] or 1
        while f.getlength(w) * sq > W * .84:
            px *= .93; f = get_font(st["font"], px, w)
        pad, sw = int(px * .5), int(px * st["outline"])
        im = Image.new("L", (int(f.getlength(w)) + pad * 2, int(px * 1.9)))
        f.draw(ImageDraw.Draw(im), pad, im.height / 2, w, 255, sw)
        core = Image.new("L", im.size)
        f.draw(ImageDraw.Draw(core), pad, im.height / 2, w, 255)
        size = (max(1, int(im.width * sq)), im.height)
        ims.append((im.resize(size, Image.LANCZOS), core.resize(size, Image.LANCZOS), px))
    gap = [int(px * 1.18) for *_, px in ims]
    y = H * st["y"] - sum(gap) / 2
    full, inner = Image.new("L", (W, H)), Image.new("L", (W, H))
    for (im, core, px), g in zip(ims, gap):
        box = (int((W - im.width) / 2), int(y + g / 2 - im.height / 2))
        full.paste(im, box, im); inner.paste(core, box, core)
        y += g
    x0, y0, x1, y1 = full.getbbox() or (0, 0, 1, 1)
    crop = lambda m: np.asarray(m.crop((x0, y0, x1, y1)), "float32")[:, :, None] / 255
    return y0, x0, crop(full), crop(inner)


def luma(bgr):
    v = np.asarray(bgr, "float64").ravel()[:3] / 255
    v = np.where(v <= .04045, v / 12.92, ((v + .055) / 1.055) ** 2.4)
    return float(v @ [.0722, .7152, .2126])


def readable(color, area, mask):
    """Is the text colour distinct enough from the footage right behind it?"""
    back = (area * mask).sum((0, 1)) / max(1, mask.sum())
    a, b = sorted((luma(color * .85), luma(back)))
    hue = np.linalg.norm(color / max(1, np.linalg.norm(color)) - back / max(1, np.linalg.norm(back)))
    return (b + .05) / (a + .05) >= (1.6 if hue > .5 else 1.9)


def framing(path, a, b, box=None):
    """Look at a shot: (crop that removes black borders, horizontal centre of the main face 0..1)."""
    det, xs, w, h = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml"), [], 480, 270
    x, y, bw, bh = box or (0, 0, 1, 1)
    inner = f"crop=iw*{bw:.4f}:ih*{bh:.4f}:iw*{x:.4f}:ih*{y:.4f}," if box else ""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(a), "-t", str(b - a), "-i", str(path), "-an", "-vf",
                          f"{inner}fps={6 / max(.5, b - a):.4f},scale={w}:{h},format=gray", "-f", "rawvideo", "-"], capture_output=True, creationflags=NOWIN).stdout
    n = len(raw) // (w * h)
    if not n:
        return inner, .5
    g = np.frombuffer(raw, "uint8", n * w * h).reshape(n, h, w)
    top = np.percentile(g, 97, axis=0)                      # a border stays black in every frame
    cols, rows = np.flatnonzero(np.percentile(top, 90, axis=0) > 14), np.flatnonzero(np.percentile(top, 90, axis=1) > 14)
    x0, x1, y0, y1 = 0, w, 0, h
    if len(cols) and len(rows) and cols[-1] - cols[0] > w * .5 and rows[-1] - rows[0] > h * .5:
        pad = lambda v: 3 if v > 1 else 0                   # step inside soft or rounded edges
        x0, x1 = cols[0] + pad(cols[0]), cols[-1] + 1 - pad(w - 1 - cols[-1])
        y0, y1 = rows[0] + pad(rows[0]), rows[-1] + 1 - pad(h - 1 - rows[-1])
    crop = "" if (x0, x1, y0, y1) == (0, w, 0, h) else f"crop=iw*{(x1-x0)/w:.4f}:ih*{(y1-y0)/h:.4f}:iw*{x0/w:.4f}:ih*{y0/h:.4f},"
    iw = probe(path)
    sq = w / (iw["w"] * bw) * (iw["h"] * bh) / h                          # undo the squash so faces keep their shape
    for fr in g:
        fr = cv2.resize(fr[y0:y1, x0:x1], (x1 - x0, max(48, int((y1 - y0) * sq))))
        fs = det.detectMultiScale(fr, 1.12, 6, minSize=(36, 36))
        if len(fs):
            x, _, fw, _ = max(fs, key=lambda r: r[2] * r[3])
            xs.append((x + fw / 2) / (x1 - x0))
    return inner + crop, float(np.median(xs)) if len(xs) >= 2 else .5


def build_audio(plan, clips, out, lufs):
    ins, fl = [], []
    for i, s in enumerate(plan["audio"]):
        d = s["end"] - s["start"]
        ins += ["-ss", s["start"], "-t", d, "-i", clips[s["clip"]]["path"]]
        fl.append(f"[{i}:a:0]aresample=48000,aformat=channel_layouts=stereo,afade=t=in:d=0.02,afade=t=out:st={max(0, d-.04):.3f}:d=0.04[a{i}]")
    n = len(plan["audio"])
    total = sum(s["end"] - s["start"] for s in plan["audio"])
    fl.append("".join(f"[a{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1,loudnorm=I={lufs}:TP=-1.5:LRA=7,aresample=48000,afade=t=out:st={max(0, total-.25):.3f}:d=0.25[o]")
    run(["ffmpeg", "-v", "error", "-y", *ins, "-filter_complex", ";".join(fl), "-map", "[o]", out])


def onsets(wav):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(wav), "-ac", "1", "-ar", "11025", "-f", "s16le", "-"],
                         capture_output=True, creationflags=NOWIN).stdout
    x = np.frombuffer(raw, "int16").astype("float32") / 32768
    hop = 256
    e = np.log1p(100 * np.sqrt(np.add.reduceat(x * x, np.arange(0, len(x), hop)) / hop)) if len(x) else np.zeros(1)
    return np.maximum(np.diff(e, prepend=e[:1]), 0), hop / 11025


def timeline(plan, wav):
    """Visual shots on the output clock. Cuts are nudged onto the nearest strong hit in the audio."""
    total = sum(s["end"] - s["start"] for s in plan["audio"])
    shots, t = [], 0
    src = plan.get("shots") or plan["audio"]
    for s in src:
        d = s["end"] - s["start"]
        shots.append({**s, "t0": t, "t1": min(total, t + d)}); t += d
        if t >= total:
            break
    if t < total - .05:                       # not enough picture: reuse shots from the start
        base, i = list(shots), 0
        while t < total - .05:
            s = base[i % len(base)]; d = s["end"] - s["start"]
            shots.append({**s, "t0": t, "t1": min(total, t + d)}); t += d; i += 1
    if plan.get("shots"):
        env, hop = onsets(wav)
        for a, b in zip(shots, shots[1:]):
            i0, i1 = int(max(a["t0"] + .3, b["t0"] - .22) / hop), int((b["t0"] + .22) / hop)
            if i1 > i0 and len(env[i0:i1]):
                a["t1"] = b["t0"] = (i0 + int(np.argmax(env[i0:i1]))) * hop
    shots[-1]["t1"] = total
    return [s for s in shots if s["t1"] - s["t0"] > .04], total


def render(style, plan, clips, out, handle="", vertical=False):
    W, H = (1080, 1920) if vertical else style["canvas"]
    fps = 30 if style["fps"] >= 29 else 25 if style["fps"] >= 24.5 else 24
    wav = Path(out).with_suffix(".wav")
    build_audio(plan, clips, wav, style["audio"]["lufs"])
    shots, total = timeline(plan, wav)
    ov = overlay_image(style, plan, W, H, handle)
    y0 = int(plan.get("_header_px", 0) * .92) // 2 * 2 if style["header"]["show"] else 0
    vh = H - y0
    g, mo, wd = style["grade"], style["motion"], style["words"]
    words, base = [], 0
    if wd["show"]:
        for s in plan["audio"]:
            words += [[a - s["start"] + base, min(b, s["end"]) - s["start"] + base, w] for a, b, w in clips[s["clip"]]["words"]
                      if s["start"] - .05 <= a < s["end"] - .05]
            base += s["end"] - s["start"]
    groups, masks = group_words(words, max(1, int(wd["stack"]))), {}
    color = np.array([int(wd["color"][i:i + 2], 16) for i in (5, 3, 1)], "float32")
    ovp = Path(out).with_suffix(".png")
    ov.save(ovp)
    bg = style["header"]["bg"].lstrip("#")
    # ffmpeg does the heavy pixel work (grade, vignette, grain, overlay); Python only adds flashes and words
    enc = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{vh}", "-r", str(fps), "-i", "-",
                            "-i", str(ovp), "-i", str(wav), "-filter_complex", f"[0:v]scale=out_color_matrix=bt709,format=yuv420p,pad={W}:{H}:0:{y0}:color=0x{bg}[v];"
                            f"[1:v]scale=out_color_matrix=bt709,format=yuva420p[p];[v][p]overlay=format=yuv420[o]",
                            "-map", "[o]", "-map", "2:a", "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-colorspace", "bt709", "-c:a", "aac",
                            "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(out)], stdin=subprocess.PIPE, creationflags=NOWIN)
    lut = f"clip(((val/255-0.5)*{g['contrast']}+0.5)*{g['brightness']}*255\\,0\\,255)"
    grade = f"hue=s={g['saturation']},format=gbrp,lutrgb=r={lut}:g={lut}:b={lut}"
    if g["vignette"] > .01:
        grade += f",vignette=angle={min(1.2, g['vignette'] * 1.15):.3f}"
    if g["grain"] > .01:
        grade += f",noise=alls={max(1, int(g['grain'] * 45))}:allf=t"
    gi, checked, phrase, clear = 0, None, None, True
    pool = ThreadPoolExecutor(3)               # look at all shots ahead of time
    looks = [pool.submit(framing, clips[s["clip"]]["path"], s["start"], s["start"] + s["t1"] - s["t0"], clips[s["clip"]].get("box")) for s in shots]
    try:
        for si, s in enumerate(shots):
            f0, f1 = round(s["t0"] * fps), round(s["t1"] * fps)
            path, size = clips[s["clip"]]["path"], W * vh * 3
            border, fx = looks[si].result()
            vf = (f"fps={fps},{border}scale={W}:{vh}:force_original_aspect_ratio=increase:flags=lanczos,"
                  f"crop={W}:{vh}:'min(max(iw*{fx:.3f}-{W}/2,0),iw-{W})':'(ih-{vh})*0.35',{grade}")
            dec = subprocess.Popen(["ffmpeg", "-v", "quiet", "-ss", str(s["start"]), "-i", str(path), "-an", "-vf", vf, "-f", "rawvideo",
                                    "-pix_fmt", "bgr24", "-frames:v", str(f1 - f0), "-"], stdout=subprocess.PIPE, creationflags=NOWIN)
            last = None
            for k in range(f0, f1):
                buf = dec.stdout.read(size)
                if len(buf) == size:
                    last = np.frombuffer(buf, "uint8").reshape(vh, W, 3)
                elif last is None:
                    raise StudioError(f"No picture in clip {s['clip']} at {s['start']:.1f}s")
                t, x = k / fps, last
                if mo["zoom"] > 0:
                    z = 1 + mo["zoom"] * (k - f0) / max(1, f1 - f0)
                    x = cv2.warpAffine(x, np.float32([[z, 0, W * (1 - z) / 2], [0, z, vh * (1 - z) / 2]]), (W, vh), flags=cv2.INTER_LINEAR)
                since, plain = t - s["t0"], x             # plain = the picture before any flash
                if mo["flash"] > .01 and si and since < .3:
                    e = mo["flash"] * float(np.exp(-since / .09))
                    soft = cv2.resize(cv2.GaussianBlur(cv2.resize(x, (W // 8, vh // 8)), (0, 0), 1 + 9 * e), (W, vh))
                    m = min(1, e * 1.2)
                    x = cv2.addWeighted(x, (1 - m) * (1 + 1.6 * e), soft, m * (1 + 1.6 * e), 70 * e)
                while gi < len(groups) and groups[gi][1] <= t:
                    gi += 1
                if gi < len(groups) and groups[gi][0] <= t:
                    a, _, ws = groups[gi]
                    if gi not in masks:
                        masks.clear(); masks[gi] = word_mask(ws, wd, W, H)
                    top, left, full, inner = masks[gi]
                    r0 = max(0, top - y0); full, inner = full[r0 - top + y0:], inner[r0 - top + y0:]
                    r1 = min(vh, r0 + len(full)); full, inner = full[:r1 - r0], inner[:r1 - r0]
                    if r1 > r0:
                        x = x.copy()
                        op = 1 if len(ws) > 1 else min(1, .45 + (t - a) / .09 * .55)
                        src = x[r0:r1, left:left + full.shape[1]]
                        reg = src.astype("float32")
                        if wd["outline"] > 0:
                            reg *= 1 - full * op
                        if si != checked or (len(ws) == 1 and gi != phrase):   # decide once per phrase and shot, so the colour never flickers
                            clear = readable(color, plain[r0:r1, left:left + full.shape[1]].astype("float32"), full)
                            checked, phrase = si, gi
                        if not clear:
                            ink = np.array([222, 236, 246], "float32") if color.mean() < 150 else np.array([20, 20, 20], "float32")
                        elif wd["blend"] == "multiply":   # ink that takes its light from the footage, with a floor so it stays readable
                            lum = cv2.blur(src, (61, 61)).mean(2, keepdims=True, dtype="float32") / 255
                            ink = color * np.clip(.78 + lum * .7, 0, 1)
                        else:
                            ink = color
                        x[r0:r1, left:left + full.shape[1]] = np.clip(reg * (1 - inner * op) + ink * inner * op, 0, 255)
                enc.stdin.write(x.tobytes())
            dec.stdout.close(); dec.kill(); dec.wait()
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
        try:
            enc.stdin.close()
        except OSError:
            pass
        enc.wait()
        wav.unlink(missing_ok=True); ovp.unlink(missing_ok=True)
    if enc.returncode:
        raise StudioError("Encoding failed")
    return total
