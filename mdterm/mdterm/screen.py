"""Terminal model: parses what programs print (VT100/xterm sequences) into a grid of cells.
No GUI here, so it is fully testable. Cells are (text, style); style is (fg, bg, flags, link).
Colours: -1 default, 0-255 palette, 256 + 0xRRGGBB true colour."""
import base64
import io
import re
import unicodedata
from collections import deque

VERSION = "1.0.0"
DEFAULT = -1
BOLD, DIM, ITALIC, UNDERLINE, BLINK, INVERSE, HIDDEN, STRIKE = (1 << i for i in range(8))
PLAIN = (DEFAULT, DEFAULT, 0, 0)
PUA0 = 0x100000  # image placeholder: chr(PUA0 + row * 256 + col), foreground = 256 + image id
CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
CSI_RE = re.compile(r"\x1b\[([\x30-\x3f]*)([\x20-\x2f]*)([\x40-\x7e])")
DEC_GRAPHICS = str.maketrans("`abcdefghijklmnopqrstuvwxyz{|}~", "◆▒␉␌␍␊°±␤␋┘┐┌└┼⎺⎻─⎼⎽├┤┴┬│≤≥π≠£·")
MAX_PENDING = 64 << 20  # an unterminated string longer than this is dropped
MAX_IMAGES = 400
DEC_MODES = {1, 5, 6, 7, 9, 12, 25, 47, 1000, 1002, 1003, 1004, 1006, 1007, 1015, 1047, 1048, 1049, 2004, 2026}
_widths = {}


def char_width(c):
    """Display width of one character: 0 (combining / zero-width), 1 or 2 (East Asian wide, emoji)."""
    w = _widths.get(c)
    if w is None:
        o = ord(c)
        if o < 0x300:
            w = 1
        elif unicodedata.combining(c) or unicodedata.category(c) in ("Mn", "Me", "Cf") or 0x1160 <= o <= 0x11FF:
            w = 0
        else:
            w = 2 if unicodedata.east_asian_width(c) in "WF" else 1
        _widths[c] = w
    return w


def parse_color(spec):
    """'#rrggbb', '#rgb' or 'rgb:rr/gg/bb' (1-4 hex digits each) -> 0xRRGGBB, or None."""
    spec = spec.strip()
    if spec.startswith("#") and len(spec) in (4, 7):
        h = spec[1:] if len(spec) == 7 else "".join(c * 2 for c in spec[1:])
        return int(h, 16)
    m = re.fullmatch(r"rgb:([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})", spec)
    if m:
        return sum(int(v, 16) * 255 // (16 ** len(v) - 1) << s for v, s in zip(m.groups(), (16, 8, 0)))
    return None


class Screen:
    def __init__(self, cols=80, rows=24, scrollback=10000):
        self.cols, self.rows = cols, rows
        self.scrollback = deque(maxlen=scrollback)
        self.cell_px = (9, 18)
        self.images = {}  # id -> PIL image (RGB)
        self.image_version = 0
        self.links = {}  # link id -> URI
        self._link_ids = {}
        self.palette_overrides = {}
        self.default_fg = self.default_bg = None
        self.replies = []
        self.title = "mdterm"
        self.title_stack = []
        self.cwd = None
        self.clipboard = None  # text an app asked us to copy (OSC 52)
        self.bell = False
        self.pending = ""
        self.reset()

    # ── state ───────────────────────────────────────────────────────────
    def reset(self):
        self.main = [self.blank_line() for _ in range(self.rows)]
        self.alt = None
        self.lines = self.main
        self.x = self.y = 0
        self.wrap_pending = False
        self.style = PLAIN
        self.top, self.bottom = 0, self.rows - 1
        self.saved = None
        self.modes = {7, 25}  # DEC private modes that are on (autowrap, cursor visible)
        self.insert = self.newline_mode = False
        self.charsets, self.gl = ["B", "B", "B", "B"], 0
        self.tabs = set(range(8, 1000, 8))
        self.cursor_shape = "block"
        self.last_char = " "
        self.images.clear()
        self.dirty_all = True
        self.dirty = set()

    def blank_line(self, bg=DEFAULT):
        return [(" ", (DEFAULT, bg, 0, 0))] * self.cols

    def blank(self):
        return (" ", (DEFAULT, self.style[1], 0, 0))

    @property
    def mouse_tracking(self):
        return max((m for m in (9, 1000, 1002, 1003) if m in self.modes), default=0)

    @property
    def in_alt(self):
        return self.lines is not self.main

    def touch(self, y=None):
        if y is None:
            self.dirty_all = True
        else:
            self.dirty.add(y)

    def text(self, lines=None):
        """Screen contents as text (wide-character fillers dropped, trailing spaces trimmed)."""
        return "\n".join("".join(c for c, _ in line).rstrip() for line in (lines or self.lines))

    def reply(self, s):
        self.replies.append(s)

    # ── input ───────────────────────────────────────────────────────────
    def feed(self, data):
        buf = self.pending + data
        self.pending = ""
        i, n = 0, len(buf)
        while i < n:
            m = CTRL_RE.search(buf, i)
            if not m:
                self.draw(buf[i:])
                break
            j = m.start()
            if j > i:
                self.draw(buf[i:j])
            if buf[j] != "\x1b":
                self.control(buf[j])
                i = j + 1
                continue
            k = self.escape(buf, j)
            if k is None:  # sequence continues in the next chunk
                self.pending = buf[j:] if n - j < MAX_PENDING else ""
                break
            i = k

    def control(self, c):
        if c == "\r":
            self.x, self.wrap_pending = 0, False
        elif c in "\n\x0b\x0c":
            if self.newline_mode:
                self.x = 0
            self.linefeed()
        elif c == "\x08":
            self.wrap_pending = False
            self.x = max(0, self.x - 1)
        elif c == "\t":
            self.x = next((t for t in sorted(self.tabs) if t > self.x and t < self.cols), self.cols - 1)
            self.wrap_pending = False
        elif c == "\x07":
            self.bell = True
        elif c == "\x0e":
            self.gl = 1
        elif c == "\x0f":
            self.gl = 0

    def escape(self, buf, j):
        """Handle the escape sequence at buf[j]; return the index after it, or None if it is incomplete."""
        n = len(buf)
        if j + 1 >= n:
            return None
        c = buf[j + 1]
        if c == "[":
            m = CSI_RE.match(buf, j)
            if m:
                self.csi(m[1], m[2], m[3])
                return m.end()
            k = j + 2
            while k < n and "\x20" <= buf[k] <= "\x3f":
                k += 1
            return None if k >= n else k + 1  # malformed CSI: skip it
        if c in "]P_^X":
            st = buf.find("\x1b\\", j + 2)
            bel = buf.find("\x07", j + 2) if c == "]" else -1
            if st < 0 and bel < 0:
                return None
            end, size = (bel, 1) if bel >= 0 and (st < 0 or bel < st) else (st, 2)
            body = buf[j + 2:end]
            if c == "]":
                self.osc(body)
            elif c == "P":
                self.dcs(body)
            elif c == "_":
                self.apc(body)
            return end + size
        if c in "()*+-./#% ":
            if j + 2 >= n:
                return None
            if c in "()*+":
                self.charsets["()*+".index(c)] = buf[j + 2]
            elif c == "#" and buf[j + 2] == "8":  # DECALN: fill with E
                self.lines[:] = [[("E", PLAIN)] * self.cols for _ in range(self.rows)]
                self.touch()
            return j + 3
        if c == "7":
            self.save_cursor()
        elif c == "8":
            self.restore_cursor()
        elif c == "D":
            self.linefeed()
        elif c == "E":
            self.x = 0
            self.linefeed()
        elif c == "H":
            self.tabs.add(self.x)
        elif c == "M":
            self.reverse_index()
        elif c == "c":
            self.full_reset()
        elif c == "=":
            self.modes.add("keypad")
        elif c == ">":
            self.modes.discard("keypad")
        return j + 2

    # ── text ────────────────────────────────────────────────────────────
    def draw(self, text):
        if self.charsets[self.gl] == "0":
            text = text.translate(DEC_GRAPHICS)
        if text.isascii() and not self.insert:
            return self._draw_ascii(text)
        for c in text:
            w = char_width(c)
            if w == 0:
                self._combine(c)
                continue
            if self.wrap_pending and 7 in self.modes:
                self.wrap()
            if w == 2 and self.x == self.cols - 1:
                if 7 not in self.modes:
                    continue
                self.lines[self.y][self.x] = self.blank()
                self.wrap()
            line = self.lines[self.y]
            if self.insert:
                line[self.x:self.x] = [self.blank()] * w
                del line[self.cols:]
            self._clear_halves(line, self.x, self.x + w)
            line[self.x] = (c, self.style)
            if w == 2:
                line[self.x + 1] = ("", self.style)
            self.last_char = c
            self.touch(self.y)
            self.x += w
            if self.x >= self.cols:
                self.x, self.wrap_pending = self.cols - 1, 7 in self.modes

    def _draw_ascii(self, text):
        st, autowrap = self.style, 7 in self.modes
        while text:
            if self.wrap_pending and autowrap:
                self.wrap()
            line = self.lines[self.y]
            space = self.cols - self.x
            if autowrap:
                chunk, text = text[:space], text[space:]
            else:
                chunk = text[:space] if len(text) <= space else text[:space - 1] + text[-1]
                text = ""
            end = self.x + len(chunk)
            self._clear_halves(line, self.x, end)
            line[self.x:end] = [(c, st) for c in chunk]
            self.last_char = chunk[-1]
            self.touch(self.y)
            if end >= self.cols:
                self.x, self.wrap_pending = self.cols - 1, autowrap
            else:
                self.x, self.wrap_pending = end, False

    def _clear_halves(self, line, start, end):
        """Overwriting part of a wide character blanks its other half."""
        if 0 < start < self.cols and line[start][0] == "":
            line[start - 1] = self.blank()
        if end < self.cols and line[end][0] == "":
            line[end] = self.blank()

    def _combine(self, c):
        x = self.x if self.wrap_pending else self.x - 1
        line = self.lines[self.y]
        if x < 0:
            return
        if line[x][0] == "" and x > 0:
            x -= 1
        ch, st = line[x]
        line[x] = (ch + c, st)
        self.touch(self.y)

    def wrap(self):
        self.wrap_pending = False
        self.x = 0
        self.linefeed()

    def linefeed(self):
        self.wrap_pending = False
        if self.y == self.bottom:
            self.scroll_up(1)
        elif self.y < self.rows - 1:
            self.y += 1

    def reverse_index(self):
        self.wrap_pending = False
        if self.y == self.top:
            self.scroll_down(1)
        elif self.y > 0:
            self.y -= 1

    def scroll_up(self, n=1, top=None):
        top = self.top if top is None else top
        n = max(0, min(n, self.bottom - top + 1))
        if not n:
            return
        removed = self.lines[top:top + n]
        if top == 0 and not self.in_alt:
            self.scrollback.extend(removed)
        del self.lines[top:top + n]
        bg = self.style[1]
        self.lines[self.bottom - n + 1:self.bottom - n + 1] = [self.blank_line(bg) for _ in range(n)]
        self.touch()

    def scroll_down(self, n=1, top=None):
        top = self.top if top is None else top
        n = max(0, min(n, self.bottom - top + 1))
        if not n:
            return
        del self.lines[self.bottom - n + 1:self.bottom + 1]
        bg = self.style[1]
        self.lines[top:top] = [self.blank_line(bg) for _ in range(n)]
        self.touch()

    # ── cursor ──────────────────────────────────────────────────────────
    def move_to(self, x=None, y=None):
        self.wrap_pending = False
        if x is not None:
            self.x = max(0, min(self.cols - 1, x))
        if y is not None:
            if 6 in self.modes:  # origin mode: rows count from the scroll region
                self.y = max(self.top, min(self.bottom, y + self.top))
            else:
                self.y = max(0, min(self.rows - 1, y))

    def save_cursor(self):
        self.saved = (self.x, self.y, self.style, list(self.charsets), self.gl, 6 in self.modes, self.wrap_pending)

    def restore_cursor(self):
        if not self.saved:
            self.move_to(0, 0)
            self.style = PLAIN
            return
        x, y, self.style, cs, self.gl, origin, wrap = self.saved
        self.charsets = list(cs)
        (self.modes.add if origin else self.modes.discard)(6)
        self.x, self.y = min(x, self.cols - 1), min(y, self.rows - 1)
        self.wrap_pending = wrap

    def full_reset(self):
        self.scrollback.clear()
        self.palette_overrides.clear()
        self.default_fg = self.default_bg = None
        self.title = "mdterm"
        self.reset()

    # ── CSI ─────────────────────────────────────────────────────────────
    def csi(self, params, inter, final):
        private = params[:1] if params[:1] in "?<=>" and params else ""
        body = params[len(private):]
        if final == "m" and not private:
            return self.sgr(body)
        nums = [int(p.split(":")[0]) if p.split(":")[0].isdigit() else 0 for p in body.split(";")] if body else []
        p1 = nums[0] if nums else 0
        n = max(1, p1)
        if inter:
            return self.csi_inter(private, nums, inter, final)
        if private == "?":
            if final in "hl":
                for m in nums:
                    self.dec_mode(m, final == "h")
            elif final == "n" and p1 == 6:
                self.reply(f"\x1b[?{self.y + 1};{self.x + 1}R")
            return
        if private == ">":
            if final == "c":
                self.reply("\x1b[>1;10;0c")
            elif final == "q":
                self.reply(f"\x1bP>|mdterm({VERSION})\x1b\\")
            return
        if private:
            return
        if final in "Hf":
            self.move_to(max(1, nums[1] if len(nums) > 1 else 1) - 1, n - 1)
        elif final in "AF":  # up (F: and to column 1); stops at the scroll region's top
            self.y, self.wrap_pending = max(self.top if self.y >= self.top else 0, self.y - n), False
            if final == "F":
                self.x = 0
        elif final in "BEe":  # down (E: and to column 1); stops at the scroll region's bottom
            self.y, self.wrap_pending = min(self.bottom if self.y <= self.bottom else self.rows - 1, self.y + n), False
            if final == "E":
                self.x = 0
        elif final == "C":
            self.move_to(x=self.x + n)
        elif final == "D":
            self.move_to(x=self.x - n)
        elif final in "G`":
            self.move_to(x=n - 1)
        elif final == "a":
            self.move_to(x=self.x + n)
        elif final == "d":
            self.move_to(y=n - 1)
        elif final == "J":
            self.erase_display(p1)
        elif final == "K":
            self.erase_line(p1)
        elif final == "X":
            line = self.lines[self.y]
            end = min(self.cols, self.x + n)
            self._clear_halves(line, self.x, end)
            line[self.x:end] = [self.blank()] * (end - self.x)
            self.touch(self.y)
        elif final == "@":
            line = self.lines[self.y]
            line[self.x:self.x] = [self.blank()] * n
            del line[self.cols:]
            self.touch(self.y)
        elif final == "P":
            line = self.lines[self.y]
            del line[self.x:self.x + n]
            line.extend([self.blank()] * (self.cols - len(line)))
            self.touch(self.y)
        elif final in "LM":
            if self.top <= self.y <= self.bottom:
                (self.scroll_down if final == "L" else self.scroll_up)(n, top=self.y)
                self.x, self.wrap_pending = 0, False
        elif final == "S":
            self.scroll_up(n)
        elif final == "T":
            self.scroll_down(n)
        elif final == "b":
            self.draw(self.last_char * min(n, 65535))
        elif final == "r":
            top = (nums[0] if nums and nums[0] else 1) - 1
            bottom = (nums[1] if len(nums) > 1 and nums[1] else self.rows) - 1
            if 0 <= top < bottom < self.rows:
                self.top, self.bottom = top, bottom
                self.move_to(0, 0)
        elif final == "I":
            for _ in range(n):
                self.control("\t")
        elif final == "Z":
            for _ in range(n):
                self.x = max([t for t in self.tabs if t < self.x] or [0])
        elif final == "g":
            if p1 == 0:
                self.tabs.discard(self.x)
            elif p1 == 3:
                self.tabs.clear()
        elif final in "hl":
            for m in nums:
                if m == 4:
                    self.insert = final == "h"
                elif m == 20:
                    self.newline_mode = final == "h"
        elif final == "c" and p1 == 0:
            self.reply("\x1b[?62;22c")
        elif final == "n":
            if p1 == 5:
                self.reply("\x1b[0n")
            elif p1 == 6:
                y = self.y - (self.top if 6 in self.modes else 0)
                self.reply(f"\x1b[{y + 1};{self.x + 1}R")
        elif final == "s" and not nums:
            self.save_cursor()
        elif final == "u" and not nums:
            self.restore_cursor()
        elif final == "t":
            self.window_op(nums)

    def csi_inter(self, private, nums, inter, final):
        p1 = nums[0] if nums else 0
        if inter == " " and final == "q":
            self.cursor_shape = {0: "block", 1: "block", 2: "block", 3: "underline", 4: "underline", 5: "bar",
                                 6: "bar"}.get(p1, "block")
        elif inter == "!" and final == "p":  # DECSTR soft reset
            self.modes = {7, 25} | (self.modes & {1000, 1002, 1003, 1006, 2004, 1004})
            self.insert, self.style, self.top, self.bottom = False, PLAIN, 0, self.rows - 1
            self.charsets, self.gl, self.saved = ["B"] * 4, 0, None
        elif inter == "$" and final == "p":  # DECRQM: report whether a mode is supported and set
            if private == "?":
                state = (1 if p1 in self.modes else 2) if p1 in DEC_MODES else 0
                self.reply(f"\x1b[?{p1};{state}$y")
            else:
                state = {4: 1 if self.insert else 2, 20: 1 if self.newline_mode else 2}.get(p1, 0)
                self.reply(f"\x1b[{p1};{state}$y")

    def window_op(self, nums):
        p1 = nums[0] if nums else 0
        cw, ch = self.cell_px
        if p1 == 14:
            self.reply(f"\x1b[4;{self.rows * ch};{self.cols * cw}t")
        elif p1 == 16:
            self.reply(f"\x1b[6;{ch};{cw}t")
        elif p1 == 18:
            self.reply(f"\x1b[8;{self.rows};{self.cols}t")
        elif p1 == 22:
            self.title_stack.append(self.title)
        elif p1 == 23 and self.title_stack:
            self.title = self.title_stack.pop()

    def dec_mode(self, m, on):
        if m in (47, 1047, 1049):
            if on and not self.in_alt:
                if m == 1049:
                    self.save_cursor()
                self.alt = [self.blank_line() for _ in range(self.rows)]
                self.lines = self.alt
            elif not on and self.in_alt:
                self.lines = self.main
                self.alt = None
                if m == 1049:
                    self.restore_cursor()
            self.touch()
        elif m == 1048:
            (self.save_cursor if on else self.restore_cursor)()
        elif m == 6:
            (self.modes.add if on else self.modes.discard)(6)
            self.move_to(0, 0)
        elif m == 5:
            (self.modes.add if on else self.modes.discard)(5)
            self.touch()
        else:
            (self.modes.add if on else self.modes.discard)(m)
            if m == 25:
                self.touch(self.y)

    def erase_display(self, how):
        if how == 0:
            self.erase_line(0)
            rng = range(self.y + 1, self.rows)
        elif how == 1:
            self.erase_line(1)
            rng = range(0, self.y)
        elif how == 2:
            rng = range(self.rows)
        else:
            self.scrollback.clear()
            self.touch()
            return
        bg = self.style[1]
        for y in rng:
            self.lines[y] = self.blank_line(bg)
        self.touch()

    def erase_line(self, how):
        line = self.lines[self.y]
        start, end = {0: (self.x, self.cols), 1: (0, self.x + 1), 2: (0, self.cols)}.get(how, (0, 0))
        self._clear_halves(line, start, end)
        line[start:end] = [self.blank()] * (end - start)
        self.touch(self.y)

    def sgr(self, params):
        fg, bg, flags, link = self.style
        parts = params.split(";") if params else ["0"]
        i = 0
        while i < len(parts):
            p = parts[i]
            if ":" in p:  # colon sub-parameters: 38:2::r:g:b, 38:5:n, 4:3
                sub = [int(v) if v.isdigit() else 0 for v in p.split(":")]
                code = sub[0]
                if code in (38, 48) and len(sub) >= 3:
                    color = sub[2] if sub[1] == 5 else 256 + ((sub[-3] & 255) << 16 | (sub[-2] & 255) << 8 | sub[-1] & 255)
                    if code == 38:
                        fg = color
                    else:
                        bg = color
                elif code == 4:
                    flags = flags | UNDERLINE if (sub[1] if len(sub) > 1 else 1) else flags & ~UNDERLINE
                i += 1
                continue
            code = int(p) if p.isdigit() else 0
            if code in (38, 48, 58):
                mode = parts[i + 1] if i + 1 < len(parts) else ""
                color = None
                if mode == "5" and i + 2 < len(parts):
                    color, i = int(parts[i + 2] or 0) & 255, i + 3
                elif mode == "2" and i + 4 < len(parts):
                    r, g, b = (int(v or 0) & 255 for v in parts[i + 2:i + 5])
                    color, i = 256 + (r << 16 | g << 8 | b), i + 5
                else:
                    i += 2
                if color is not None and code == 38:
                    fg = color
                elif color is not None and code == 48:
                    bg = color
                continue
            if code == 0:
                fg, bg, flags = DEFAULT, DEFAULT, 0
            elif code == 1:
                flags |= BOLD
            elif code == 2:
                flags |= DIM
            elif code == 3:
                flags |= ITALIC
            elif code in (4, 21):
                flags |= UNDERLINE
            elif code in (5, 6):
                flags |= BLINK
            elif code == 7:
                flags |= INVERSE
            elif code == 8:
                flags |= HIDDEN
            elif code == 9:
                flags |= STRIKE
            elif code == 22:
                flags &= ~(BOLD | DIM)
            elif code == 23:
                flags &= ~ITALIC
            elif code == 24:
                flags &= ~UNDERLINE
            elif code == 25:
                flags &= ~BLINK
            elif code == 27:
                flags &= ~INVERSE
            elif code == 28:
                flags &= ~HIDDEN
            elif code == 29:
                flags &= ~STRIKE
            elif 30 <= code <= 37:
                fg = code - 30
            elif code == 39:
                fg = DEFAULT
            elif 40 <= code <= 47:
                bg = code - 40
            elif code == 49:
                bg = DEFAULT
            elif 90 <= code <= 97:
                fg = code - 82
            elif 100 <= code <= 107:
                bg = code - 92
            i += 1
        self.style = (fg, bg, flags, link)

    # ── strings: OSC, DCS, APC ──────────────────────────────────────────
    def osc(self, body):
        code, _, rest = body.partition(";")
        if code in ("0", "2"):
            self.title = rest[:256]
        elif code == "7":
            m = re.match(r"file://[^/]*(/.*)", rest)
            if m:
                from urllib.parse import unquote
                self.cwd = unquote(m[1])
        elif code == "8":
            _, _, uri = rest.partition(";")
            fg, bg, flags, _ = self.style
            if uri:
                lid = self._link_ids.setdefault(uri, len(self._link_ids) + 1)
                self.links[lid] = uri
                self.style = (fg, bg, flags, lid)
            else:
                self.style = (fg, bg, flags, 0)
        elif code == "4":
            items = rest.split(";")
            for idx, spec in zip(items[::2], items[1::2]):
                if not idx.isdigit():
                    continue
                if spec == "?":
                    self.reply(f"\x1b]4;{idx};{self.rgb_spec(self.palette_color(int(idx)))}\x1b\\")
                elif parse_color(spec) is not None:
                    self.palette_overrides[int(idx)] = parse_color(spec)
                    self.touch()
        elif code in ("10", "11", "12"):
            if rest == "?":
                color = {"10": self.fg_rgb, "11": self.bg_rgb, "12": self.fg_rgb}[code]
                self.reply(f"\x1b]{code};{self.rgb_spec(color)}\x1b\\")
            elif parse_color(rest) is not None and code != "12":
                setattr(self, "default_fg" if code == "10" else "default_bg", parse_color(rest))
                self.touch()
        elif code == "52":
            _, _, data = rest.partition(";")
            if data and data != "?":
                try:
                    self.clipboard = base64.b64decode(data).decode("utf-8", "replace")
                except ValueError:
                    pass
        elif code == "104":
            self.palette_overrides.clear()
            self.touch()
        elif code in ("110", "111"):
            setattr(self, "default_fg" if code == "110" else "default_bg", None)
            self.touch()

    def dcs(self, body):
        if body.startswith("$q"):
            self.reply("\x1bP0$r\x1b\\")  # DECRQSS: not supported
        elif body.startswith("+q"):
            self.reply("\x1bP0+r\x1b\\")  # XTGETTCAP: not supported

    def apc(self, body):
        """mdterm image protocol: `mdterm;i=<id>,c=<cols>,r=<rows>;<base64 PNG>` stores an image; `mdterm;a=d` drops all."""
        if not body.startswith("mdterm;"):
            return
        head, _, data = body[7:].partition(";")
        keys = dict(kv.split("=", 1) for kv in head.split(",") if "=" in kv)
        if keys.get("a") == "d":
            self.images.clear()
        elif keys.get("i", "").isdigit() and data:
            try:
                from PIL import Image
                im = Image.open(io.BytesIO(base64.b64decode(data)))
                im.load()
                im = im.convert("RGB")
                cw, ch = self.cell_px
                cells = (int(keys.get("c") or 0) or max(1, round(im.width / cw)),
                         int(keys.get("r") or 0) or max(1, round(im.height / ch)))
                im.info["mdterm_cells"] = (min(cells[0], 256), min(cells[1], 256))
                self.images[int(keys["i"])] = im
            except Exception:
                return
            while len(self.images) > MAX_IMAGES:
                del self.images[next(iter(self.images))]
        else:
            return
        self.image_version += 1
        self.touch()

    # ── colours ─────────────────────────────────────────────────────────
    @property
    def fg_rgb(self):
        return 0xE0E0E0 if self.default_fg is None else self.default_fg

    @property
    def bg_rgb(self):
        return 0x000000 if self.default_bg is None else self.default_bg

    def palette_color(self, i):
        if i in self.palette_overrides:
            return self.palette_overrides[i]
        if i < 16:
            return ANSI[i]
        if i < 232:
            i -= 16
            steps = [0, 95, 135, 175, 215, 255]
            return steps[i // 36] << 16 | steps[i // 6 % 6] << 8 | steps[i % 6]
        v = 8 + (i - 232) * 10
        return v << 16 | v << 8 | v

    def rgb(self, color, fg):
        """Cell colour value -> 0xRRGGBB."""
        if color == DEFAULT:
            return self.fg_rgb if fg else self.bg_rgb
        return color - 256 if color >= 256 else self.palette_color(color)

    @staticmethod
    def rgb_spec(c):
        return "rgb:" + "/".join(f"{(c >> s) & 255:02x}" * 2 for s in (16, 8, 0))

    # ── resize ──────────────────────────────────────────────────────────
    def resize(self, cols, rows):
        cols, rows = max(2, cols), max(2, rows)
        if (cols, rows) == (self.cols, self.rows):
            return
        for buf in filter(None, (self.main, self.alt)):
            for k, line in enumerate(buf):
                buf[k] = (line + [(" ", PLAIN)] * cols)[:cols]
        for buf in filter(None, (self.main, self.alt)):
            is_main = buf is self.main
            if rows < len(buf):
                extra = len(buf) - rows
                cursor_y = self.y if self.lines is buf else len(buf) - 1
                from_top = min(extra, max(0, cursor_y - rows + 1))
                if is_main:
                    self.scrollback.extend(buf[:from_top])
                del buf[:from_top]
                del buf[rows:]
                if self.lines is buf:
                    self.y -= from_top
            while len(buf) < rows:
                if is_main and self.scrollback and self.lines is buf:
                    buf.insert(0, (self.scrollback.pop() + [(" ", PLAIN)] * cols)[:cols])
                    self.y += 1
                else:
                    buf.append([(" ", PLAIN)] * cols)
        self.scrollback = deque(((l + [(" ", PLAIN)] * cols)[:cols] for l in self.scrollback), maxlen=self.scrollback.maxlen)
        self.cols, self.rows = cols, rows
        self.top, self.bottom = 0, rows - 1
        self.x, self.y = min(self.x, cols - 1), max(0, min(self.y, rows - 1))
        self.wrap_pending = False
        self.touch()


ANSI = [0x000000, 0xE06C75, 0x98C379, 0xE5C07B, 0x61AFEF, 0xC678DD, 0x56B6C2, 0xD0D0D0,
        0x5C6370, 0xFF7A85, 0xB5E890, 0xFFD58A, 0x82C4FF, 0xDD9CF0, 0x7AD4DF, 0xFFFFFF]
