"""mdview's image engine: real pictures in every terminal, each drawn the best way that terminal offers.
mdterm protocol · kitty graphics (Unicode placeholders) · iTerm2 inline images · sixel · X11 overlay windows
(overlay.py, for terminals with no image support of their own) · sextant / half-block art as the last resort.
MDVIEW_GRAPHICS=<engine> skips detection."""
import base64
import io
import os
import re
import sys
import time
import zlib

from rich.color import Color
from rich.control import ControlType
from rich.segment import Segment
from rich.style import Style

ENGINES = ("mdterm", "kitty", "iterm", "sixel", "overlay", "sextants", "blocks", "off")
PRINTABLE = ("mdterm", "kitty", "iterm", "sixel")  # engines that work for `mdview -p` (pictures stay in the scrollback)
ITERM_APPS = {"iTerm.app", "WezTerm", "mintty", "rio"}
PUA0 = 0x100000
KITTY_QUERY = "\x1b_Gi=31,s=1,v=1,a=q,t=d,f=24;AAAA\x1b\\"
DA1_RE = re.compile(r"\x1b\[\?([\d;]*)c")
_NOOP = [(ControlType.CURSOR_FORWARD, 0)]  # marks escape sequences as zero-width for rich
_state = {}
# Row/column marks for kitty's Unicode image placeholders: rowcolumn-diacritics.txt from the kitty graphics protocol.
_KITTY_MARKS = (
    "305 30d-30e 310 312 33d-33f 346 34a-34c 350-352 357 35b 363-36f 483-487 592-595 597-599 59c-5a1 5a8-5a9 5ab-5ac "
    "5af 5c4 610-617 657-65b 65d-65e 6d6-6dc 6df-6e2 6e4 6e7-6e8 6eb-6ec 730 732-733 735-736 73a 73d 73f-741 743 745 "
    "747 749-74a 7eb-7f1 7f3 816-819 81b-823 825-827 829-82d 951 953-954 f82-f83 f86-f87 135d-135f 17dd 193a 1a17 "
    "1a75-1a7c 1b6b 1b6d-1b73 1cd0-1cd2 1cda-1cdb 1ce0 1dc0-1dc1 1dc3-1dc9 1dcb-1dcc 1dd1-1de6 1dfe 20d0-20d1 "
    "20d4-20d7 20db-20dc 20e1 20e7 20e9 20f0 2cef-2cf1 2de0-2dff a66f a67c-a67d a6f0-a6f1 a8e0-a8f1 aab0 aab2-aab3 "
    "aab7-aab8 aabe-aabf aac1 fe20-fe26 10a0f 10a38 1d185-1d189 1d1aa-1d1ad 1d242-1d244")
KITTY_MARKS = [c for part in _KITTY_MARKS.split() for lo, _, hi in [part.partition("-")]
               for c in range(int(lo, 16), int(hi or lo, 16) + 1)]


# ── asking the terminal ────────────────────────────────────────────────────
def query(seq, timeout=1.0):
    """Send seq + DA1 to the terminal and return its reply (every terminal answers DA1, which ends the read)."""
    if not sys.stdout.isatty() or os.name == "nt":
        return ""
    import select
    import termios
    try:
        fd = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY)
    except OSError:
        return ""
    old = termios.tcgetattr(fd)
    try:
        new = termios.tcgetattr(fd)
        new[3] &= ~(termios.ICANON | termios.ECHO)
        new[6][termios.VMIN], new[6][termios.VTIME] = 0, 0
        termios.tcsetattr(fd, termios.TCSANOW, new)
        os.write(fd, (seq + "\x1b[c").encode())
        buf, end = b"", time.monotonic() + timeout
        while not DA1_RE.search(buf.decode("latin-1")) and time.monotonic() < end:
            if select.select([fd], [], [], max(0.0, end - time.monotonic()))[0]:
                buf += os.read(fd, 4096)
        return buf.decode("latin-1")
    except OSError:
        return ""
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, old)
        os.close(fd)


def capabilities():
    """What the terminal says about itself: {kitty, sixel, version, cell, answered, registers, sixel_px} (asked once)."""
    if "caps" not in _state:
        reply = query(KITTY_QUERY + "\x1b[16t\x1b[14t\x1b[18t\x1b[>0q\x1b[?1;1;0S\x1b[?2;1;0S") if sys.stdout.isatty() else ""
        da1 = DA1_RE.search(reply)
        version = re.search(r"\x1bP>\|([^\x1b]*)", reply)
        regs = re.search(r"\x1b\[\?1;0;(\d+)S", reply)  # XTSMGRAPHICS: sixel colour registers, largest sixel
        geo = re.search(r"\x1b\[\?2;0;(\d+);(\d+)S", reply)
        caps = {"kitty": "\x1b_Gi=31;OK" in reply, "sixel": bool(da1) and "4" in da1[1].split(";"),
                "version": version[1] if version else "", "answered": bool(da1), "cell": None,
                "registers": int(regs[1]) if regs else 256,
                "sixel_px": (int(geo[1]), int(geo[2])) if geo and int(geo[1]) else (1000, 1000)}  # xterm's default
        cell = re.search(r"\x1b\[6;(\d+);(\d+)t", reply)
        text = re.search(r"\x1b\[4;(\d+);(\d+)t", reply)
        size = re.search(r"\x1b\[8;(\d+);(\d+)t", reply)
        if cell and int(cell[1]) and int(cell[2]):
            caps["cell"] = (int(cell[2]), int(cell[1]))
        elif text and size and int(size[1]) and int(size[2]) and int(text[1]):
            caps["cell"] = (int(text[2]) / int(size[2]), int(text[1]) / int(size[1]))
        _state["caps"] = caps
    return _state["caps"]


def kitty_native():
    """kitty and Ghostty draw kitty's Unicode-placeholder images (WezTerm and Konsole only part of the protocol)."""
    env = os.environ
    return (env.get("TERM") in ("xterm-kitty", "xterm-ghostty") or "KITTY_WINDOW_ID" in env
            or env.get("TERM_PROGRAM") == "ghostty" or bool(re.match(r"kitty|ghostty", capabilities()["version"], re.I)))


def draws_sextants():
    """Terminals that draw the sextant block characters themselves (no font needed)."""
    env = os.environ
    vte, term = env.get("VTE_VERSION", ""), env.get("TERM", "")
    return ((vte.isdigit() and int(vte) >= 6600) or "KITTY_WINDOW_ID" in env or term in ("xterm-kitty", "xterm-ghostty")
            or term.startswith(("foot", "alacritty")) or "ALACRITTY_WINDOW_ID" in env or "WT_SESSION" in env
            or env.get("TERM_PROGRAM") in ("WezTerm", "ghostty"))


def detect():
    """The best way this terminal can show a picture."""
    if "engine" in _state:
        return _state["engine"]
    forced = os.environ.get("MDVIEW_GRAPHICS", "").strip().lower()
    if forced in ENGINES:
        _state["engine"] = forced
        return forced
    engine = "sextants" if draws_sextants() else "blocks"
    if sys.stdout.isatty() and os.name != "nt" and not os.environ.get("TMUX"):
        caps = capabilities()
        app = os.environ.get("TERM_PROGRAM", "")
        if caps["version"].startswith("mdterm"):
            engine = "mdterm"
        elif caps["kitty"] and kitty_native():
            engine = "kitty"
        elif app in ITERM_APPS or re.match(r"iTerm2|WezTerm|mintty", caps["version"]):
            engine = "iterm"
        elif caps["sixel"]:
            engine = "sixel"
        else:
            from mdview import overlay
            if overlay.available():
                engine = "overlay"
    _state["engine"] = engine
    return engine


def cell_size():
    """Cell size in pixels: the tty, the terminal's own report, or 10×20."""
    if "cell" not in _state:
        cell = None
        try:
            import fcntl
            import struct
            import termios
            fd = os.open("/dev/tty", os.O_RDONLY | os.O_NOCTTY)
            try:
                rows, cols, xp, yp = struct.unpack("HHHH", fcntl.ioctl(fd, termios.TIOCGWINSZ, b"\0" * 8))
            finally:
                os.close(fd)
            if xp and yp and cols and rows:
                cell = (xp / cols, yp / rows)
        except Exception:
            pass
        if cell is None and sys.stdout.isatty() and os.name != "nt":
            cell = capabilities()["cell"]
        _state["cell"] = cell or (10, 20)
    return _state["cell"]


def reset():
    _state.clear()


# ── pictures ───────────────────────────────────────────────────────────────
def flatten(im):
    """RGB on black: transparent pixels must not show the terminal's own background."""
    from PIL import Image
    if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
        im = im.convert("RGBA")
        return Image.alpha_composite(Image.new("RGBA", im.size, (0, 0, 0, 255)), im).convert("RGB")
    return im.convert("RGB")


def scaled(im, cols, rows):
    """The picture at the exact pixel size of cols × rows cells (never upscaled past 2× the source)."""
    from PIL import Image
    cw, ch = cell_size()
    w, h = max(1, round(cols * cw)), max(1, round(rows * ch))
    if w > im.width * 2 or h > im.height * 2:
        w, h = min(w, im.width * 2), min(h, im.height * 2)
    return flatten(im).resize((w, h), Image.LANCZOS)


def png(im):
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def image_id(im, cols, rows):
    """Stable 24-bit id per picture and size (never 0)."""
    return (zlib.crc32(f"{im.size}{cols}x{rows}".encode(), zlib.crc32(im.tobytes())) & 0xFFFFFF) or 1


def control(seq):
    return Segment(seq, None, _NOOP)


def id_style(iid, bg=None):
    return Style(color=Color.from_rgb(iid >> 16, (iid >> 8) & 255, iid & 255), bgcolor=bg)


# mdterm: store the picture, then cells U+100000 + row·256 + col in foreground colour = id show its tiles
def transmit(im, cols, rows, iid):
    data = base64.b64encode(png(scaled(im, cols, rows))).decode()
    return f"\x1b_mdterm;i={iid},c={cols},r={rows};{data}\x1b\\"


def placeholder_rows(iid, cols, rows, bg=None):
    style = id_style(iid, bg)
    return [[Segment("".join(chr(PUA0 + y * 256 + x) for x in range(cols)), style)] for y in range(rows)]


# kitty: transmit + direct placement (printing), or a virtual placement shown through Unicode placeholders (viewer)
def kitty_chunks(data, head):
    chunks = [data[i:i + 4096] for i in range(0, len(data), 4096)] or [""]
    return "".join(f"\x1b_G{head + ',' if k == 0 else ''}m={int(k < len(chunks) - 1)};{c}\x1b\\" for k, c in enumerate(chunks))


def kitty(im, cols, rows):
    return kitty_chunks(base64.standard_b64encode(png(scaled(im, cols, rows))).decode(),
                        f"a=T,f=100,q=2,C=1,c={cols},r={rows}")


def kitty_virtual(im, cols, rows, iid):
    return kitty_chunks(base64.standard_b64encode(png(scaled(im, cols, rows))).decode(),
                        f"a=T,U=1,f=100,q=2,i={iid},c={cols},r={rows}")


def kitty_rows(iid, cols, rows, bg=None):
    style = id_style(iid, bg)
    cols, rows = min(cols, len(KITTY_MARKS)), min(rows, len(KITTY_MARKS))
    return [[Segment("".join(f"\U0010EEEE{chr(KITTY_MARKS[y])}{chr(KITTY_MARKS[x])}" for x in range(cols)), style)]
            for y in range(rows)]


# iTerm2 inline images (iTerm2, WezTerm, mintty)
def iterm(im, cols, rows, prescaled=False):
    data = png(im if prescaled else scaled(im, cols, rows))
    return (f"\x1b]1337;File=inline=1;size={len(data)};width={cols};height={rows};preserveAspectRatio=0:"
            f"{base64.standard_b64encode(data).decode()}\x07")


# sixel, encoded here: each colour's 6-pixel column bits are summed with big-int arithmetic
_ONE = {}
_PLUS63 = bytes((i + 63) & 0xFF for i in range(256))
_RUN = re.compile(rb"(.)\1{3,}")


def sixel(im, cols, rows, colors=255, prescaled=False):
    q = (im if prescaled else scaled(im, cols, rows)).quantize(colors=colors, method=0, dither=1)
    w, h = q.size
    pal, data = q.getpalette()[:3 * 256], q.tobytes()
    out = [f'\x1bP0;1;0q"1;1;{w};{h}']
    out += [f"#{c};2;{pal[3 * c] * 100 // 255};{pal[3 * c + 1] * 100 // 255};{pal[3 * c + 2] * 100 // 255}"
            for c in sorted(set(data))]
    bands = []
    for y in range(0, h, 6):
        band_rows = [data[(y + k) * w:(y + k + 1) * w] for k in range(min(6, h - y))]
        parts = []
        for c in sorted(set(b"".join(band_rows))):
            one = _ONE.get(c) or _ONE.setdefault(c, bytes(int(i == c) for i in range(256)))
            bits = sum(int.from_bytes(r.translate(one), "big") << k for k, r in enumerate(band_rows))
            line = bits.to_bytes(w, "big").translate(_PLUS63).rstrip(b"?")
            parts.append(b"#%d" % c + _RUN.sub(lambda m: b"!%d%c" % (len(m[0]), m[1][0]), line))
        bands.append(b"$".join(parts).decode())
    return "".join(out) + "-".join(bands) + "\x1b\\"


def crop_box(full, cols, rows, c0, r0, c1, r1):
    """The pixel box (left, top, right, bottom) of a scaled picture under cells [c0, c1) × [r0, r1)."""
    w, h = full.size
    return round(c0 * w / cols), round(r0 * h / rows), round(c1 * w / cols), round(r1 * h / rows)


def crop(full, cols, rows, c0, r0, c1, r1):
    """The part of a scaled picture under cells [c0, c1) × [r0, r1)."""
    return full.crop(crop_box(full, cols, rows, c0, r0, c1, r1))


def sixel_step():
    """Columns per sixel strip, so each stays inside the terminal's sixel width limit."""
    return max(1, int(capabilities()["sixel_px"][0] // cell_size()[0]))


def sixel_strip(full, cols, rows, r, ca, cb):
    """Cells [ca, cb) of picture row r as one sixel. Strips one text row high stay far below xterm's
    600 KB control-string limit and can be cached and redrawn on their own while scrolling."""
    colors = max(2, min(255, capabilities()["registers"]))
    return sixel(crop(full, cols, rows, ca, r, cb, r + 1), cb - ca, 1, colors=colors, prescaled=True)


def sixel_strips(im, cols, rows):
    """The whole picture as (row, col, sixel) strips."""
    full, step = scaled(im, cols, rows), sixel_step()
    return [(r, c, sixel_strip(full, cols, rows, r, c, min(cols, c + step)))
            for r in range(rows) for c in range(0, cols, step)]


ENCODERS = {"kitty": kitty, "iterm": iterm, "sixel": sixel}


def down(n):
    return f"\x1b[{n}B" if n else ""


def right(n):
    return f"\x1b[{n}C" if n else ""


def at_cell(seq, row, col):
    """Draw seq with its top-left at a screen cell, leaving the cursor where it was."""
    return f"\x1b7\x1b[{row + 1};{col + 1}H{seq}\x1b8"


class Picture:
    """A picture printed with kitty / iTerm2 / sixel: reserve its rows on the page background, then draw over them."""

    def __init__(self, im, cols, rows, engine, bg):
        self.im, self.cols, self.rows, self.engine, self.bg = im, cols, rows, engine, bg

    def __rich_console__(self, console, options):
        width = max(self.cols, options.max_width)
        for _ in range(self.rows):
            yield Segment(" " * width, self.bg)
            yield Segment.line()
        if self.engine == "sixel":
            strips = sixel_strips(self.im, self.cols, self.rows)
            seq = "".join(f"\x1b7{down(r)}{right(c)}{s}\x1b8" for r, c, s in strips)
        else:
            seq = ENCODERS[self.engine](self.im, self.cols, self.rows)
        # cursor hidden while drawing: xterm repaints the cell under it as text, punching holes in the picture
        yield control(f"\x1b[?25l\x1b[{self.rows}A\r\x1b7{seq}\x1b8\x1b[{self.rows}B\r\x1b[?25h")
