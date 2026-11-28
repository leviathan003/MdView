"""Images (local, remote, SVG), video poster frames and audio links."""
import hashlib
import re
import shutil
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path

from rich.color import Color
from rich.style import Style
from rich.text import Text

from mdview import STYLE, cache_dir
from mdview.graphics import cell_size, flatten

IMG_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".ico", ".svg", ".svgz", ".avif"}
VID_EXT = {".mp4", ".webm", ".mov", ".mkv", ".avi", ".m4v", ".ogv"}
AUD_EXT = {".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac", ".opus", ".oga"}
def fetch(src, base):
    """Local Path for src, downloading http(s) URLs into the cache (5 s timeout)."""
    if re.match(r"https?://", src):
        suffix = Path(urllib.parse.urlparse(src).path).suffix.lower()
        p = cache_dir() / (hashlib.sha1(src.encode()).hexdigest() + (suffix if len(suffix) < 7 else ""))
        if not p.exists():
            req = urllib.request.Request(src, headers={"User-Agent": "mdview"})
            with urllib.request.urlopen(req, timeout=5) as r:
                p.write_bytes(r.read(20_000_000))
        return p
    if src.startswith("file:"):
        return Path(urllib.request.url2pathname(urllib.parse.urlparse(src).path))
    return (base / urllib.parse.unquote(src.split("?")[0].split("#")[0])).resolve()


def load_image(path):
    from PIL import Image
    ext = path.suffix.lower()
    if ext in VID_EXT:  # poster frame
        out = cache_dir() / (hashlib.sha1(str(path).encode()).hexdigest() + ".poster.png")
        if not out.exists() and shutil.which("ffmpeg"):
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "0.5", "-i", str(path), "-frames:v", "1",
                            str(out)], capture_output=True, timeout=30)
        if not out.exists():
            return None
        path = out
    if ext in (".svg", ".svgz") or path.read_bytes()[:256].lstrip().startswith((b"<svg", b"<?xml")):
        return None  # vector images: shown as their caption, which opens them
    im = Image.open(path)
    im.load()
    return flatten(im)


def fit(im, width):
    cw, ch = cell_size()
    maxr = max(8, shutil.get_terminal_size().lines - 4)
    cols = max(1, min(width, round(im.width / cw)))
    rows = max(1, round(cols * cw * im.height / im.width / ch))
    if rows > maxr:
        rows = maxr
        cols = max(1, min(width, round(rows * ch * im.width / im.height / cw)))
    return cols, rows


def halfblock(im, cols, rows):
    from PIL import Image
    im = im.convert("RGBA")
    im = Image.alpha_composite(Image.new("RGBA", im.size, (0, 0, 0, 255)), im).convert("RGB")
    px = im.resize((cols, rows * 2), Image.LANCZOS).load()
    out = []
    for y in range(rows):
        t = Text(no_wrap=True)
        for x in range(cols):
            t.append("▀", Style(color=Color.from_rgb(*px[x, 2 * y]), bgcolor=Color.from_rgb(*px[x, 2 * y + 1])))
        out.append(t)
    return out


def sextant_char(mask):
    """Glyph for a 2×3 cell pattern; bit 1<<i is sub-pixel i (top-left, top-right, middle-left, … bottom-right)."""
    if mask in (0, 63, 21, 42):
        return {0: " ", 63: "█", 21: "▌", 42: "▐"}[mask]
    return chr(0x1FB00 + mask - 1 - (mask > 21) - (mask > 42))


def sextants(im, cols, rows):
    """Image as sextant characters: 2×3 sub-pixels per cell in the two colours that fit them best."""
    from PIL import Image
    data = flatten(im).resize((cols * 2, rows * 3), Image.LANCZOS).tobytes()
    stride, styles, out = cols * 6, {}, []
    for cy in range(rows):
        t = Text(no_wrap=True)
        for cx in range(cols):
            px = []
            for k in range(6):
                i = (cy * 3 + k // 2) * stride + (cx * 2 + k % 2) * 3
                px.append((data[i], data[i + 1], data[i + 2]))
            lum = [r * 299 + g * 587 + b * 114 for r, g, b in px]
            hi, lo = lum.index(max(lum)), lum.index(min(lum))
            if lum[hi] - lum[lo] < 12000:  # flat cell: one colour
                avg = tuple(sum(c[j] for c in px) // 6 for j in range(3))
                fg = bg = avg
                mask = 0
            else:
                a, b = px[hi], px[lo]
                for _ in range(2):  # two rounds of 2-means
                    mask = sum(1 << k for k, c in enumerate(px)
                               if sum((c[j] - a[j]) ** 2 for j in range(3)) <= sum((c[j] - b[j]) ** 2 for j in range(3)))
                    ga = [c for k, c in enumerate(px) if mask >> k & 1]
                    gb = [c for k, c in enumerate(px) if not mask >> k & 1] or ga
                    a = tuple(sum(c[j] for c in ga) // len(ga) for j in range(3))
                    b = tuple(sum(c[j] for c in gb) // len(gb) for j in range(3))
                fg, bg = a, b
            key = (fg, bg)
            st = styles.get(key)
            if st is None:
                st = styles[key] = Style(color=Color.from_rgb(*fg), bgcolor=Color.from_rgb(*bg))
            t.append(sextant_char(mask), st)
        out.append(t)
    return out


def cell_image(im, cols, rows, engine=None):
    """The picture as coloured characters (where pixels can't be used): sextants where drawn, else half blocks."""
    from mdview import graphics
    engine = engine or graphics.detect()
    if engine not in ("sextants", "blocks"):
        engine = "sextants" if graphics.draws_sextants() else "blocks"
    return sextants(im, cols, rows) if engine == "sextants" else halfblock(im, cols, rows)


def media_parts(src, alt, base, width):
    ext = Path(urllib.parse.urlparse(src).path).suffix.lower()
    kind = "video" if ext in VID_EXT or alt in ("video",) else "audio" if ext in AUD_EXT or alt == "audio" else "image"
    remote = bool(re.match(r"https?://", src))
    name = alt if alt and alt not in ("video", "audio") else Path(urllib.parse.urlparse(src).path).name or src
    im, err = None, ""
    try:
        path = fetch(src, base)
        target = src if remote and kind != "image" else path.as_uri()
        if kind != "audio":
            im = load_image(path)
    except Exception as e:
        target, err = src if remote else str((base / src)), f"  ⚠ {type(e).__name__}"
    icon = {"image": "🖼 ", "video": "▶ Play video: ", "audio": "🔊 Play audio: "}[kind]
    parts = [("img", im) + fit(im, width)] if im else []
    caption = Text(icon + name, Style(color="#87afd7", italic=True, link=target))
    caption.append(err, STYLE["dim"])
    return parts + [("text", [caption], False)]
