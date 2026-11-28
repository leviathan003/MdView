"""mdterm window: runs a program in a pseudo-terminal and draws its Screen with pygame.
`Terminal.step()` does one round of I/O, input and drawing, so tests can drive it headlessly."""
import codecs
import fcntl
import os
import pty
import pwd
import re
import select
import shlex
import shutil
import signal
import struct
import subprocess
import sys
import termios
import time

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
os.environ.setdefault("SDL_VIDEO_X11_WMCLASS", "mdterm")
import pygame  # noqa: E402

from mdterm.fonts import Fonts  # noqa: E402
from mdterm.screen import (BOLD, DEFAULT, DIM, HIDDEN, INVERSE, ITALIC, PUA0, STRIKE, UNDERLINE,  # noqa: E402
                           VERSION, Screen)

PAD = 4
URL_RE = re.compile(r"(?:https?|file|ftp)://[^\s<>\"'`]+[^\s<>\"'`.,;:!?)\]]")
LEAKED = ("VTE_", "KITTY_", "WEZTERM_", "ITERM_", "GNOME_TERMINAL", "KONSOLE_", "ALACRITTY_", "WT_", "TERMINATOR",
          "TILIX_", "GHOSTTY_")
CSI_KEYS = {pygame.K_UP: "A", pygame.K_DOWN: "B", pygame.K_RIGHT: "C", pygame.K_LEFT: "D", pygame.K_HOME: "H",
            pygame.K_END: "F"}
TILDE_KEYS = {pygame.K_INSERT: 2, pygame.K_DELETE: 3, pygame.K_PAGEUP: 5, pygame.K_PAGEDOWN: 6, pygame.K_F5: 15,
              pygame.K_F6: 17, pygame.K_F7: 18, pygame.K_F8: 19, pygame.K_F9: 20, pygame.K_F10: 21,
              pygame.K_F11: 23, pygame.K_F12: 24}
SS3_KEYS = {pygame.K_F1: "P", pygame.K_F2: "Q", pygame.K_F3: "R", pygame.K_F4: "S"}
CTRL_SYMBOLS = {"[": "\x1b", "\\": "\x1c", "]": "\x1d", "^": "\x1e", "6": "\x1e", "_": "\x1f", "/": "\x1f",
                "-": "\x1f", " ": "\x00", "@": "\x00", "2": "\x00", "?": "\x7f", "8": "\x7f"}


def child_env(extra=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith(LEAKED)}
    for k in ("TERM_PROGRAM_VERSION", "COLORFGBG", "TMUX", "TMUX_PANE", "LINES", "COLUMNS", "SDL_VIDEODRIVER",
              "PYGAME_HIDE_SUPPORT_PROMPT", "SDL_VIDEO_X11_WMCLASS"):
        env.pop(k, None)
    env.update(TERM="xterm-256color", COLORTERM="truecolor", TERM_PROGRAM="mdterm", TERM_PROGRAM_VERSION=VERSION)
    env.update(extra or {})
    return env


def default_shell():
    shell = os.environ.get("SHELL")
    if not shell:
        try:
            shell = pwd.getpwuid(os.getuid()).pw_shell
        except KeyError:
            shell = None
    return shell if shell and os.path.exists(shell) else "/bin/sh"


def open_external(target):
    opener = "open" if sys.platform == "darwin" else "xdg-open"
    if shutil.which(opener):
        subprocess.Popen([opener, target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


class Terminal:
    def __init__(self, argv=None, cols=110, rows=32, font_size=15, cwd=None, headless=False, env=None):
        if headless:
            os.environ["SDL_VIDEODRIVER"] = "dummy"
        pygame.display.init()
        pygame.font.init()
        self.fonts = Fonts(font_size)
        info = pygame.display.Info()
        if not headless and info.current_w > 0 and info.current_h > 0:  # never open larger than the screen
            cols = max(20, min(cols, int(info.current_w * 0.95 - 2 * PAD) // self.fonts.cw))
            rows = max(5, min(rows, int(info.current_h * 0.9 - 2 * PAD) // self.fonts.ch))
        self.screen = Screen(cols, rows)
        self.screen.cell_px = (self.fonts.cw, self.fonts.ch)
        self.window = pygame.display.set_mode(self.pixel_size(cols, rows), pygame.RESIZABLE)
        pygame.display.set_caption("mdterm")
        try:
            pygame.display.set_icon(make_icon(64))
        except pygame.error:
            pass
        pygame.key.set_repeat(400, 30)
        pygame.key.start_text_input()
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.scroll = 0
        self.selection = None  # ((col, absolute row), (col, absolute row))
        self.selecting = False
        self.focused = True
        self.suppress_text = None
        self.mouse_buttons = 0
        self.last_click = (0, None, 0)
        self.images = {}
        self.cursor_cell = None
        self.title = "mdterm"
        self.exit_code = None
        self.alive = True
        self.last_draw = 0.0
        self.spawn(argv or [default_shell()], cwd, env)

    # ── process ─────────────────────────────────────────────────────────
    def spawn(self, argv, cwd, env):
        env = child_env(env)
        pid, fd = pty.fork()
        if pid == 0:
            try:
                if cwd:
                    os.chdir(os.path.expanduser(cwd))
                os.execvpe(argv[0], argv, env)
            except OSError as e:
                sys.stderr.write(f"mdterm: {argv[0]}: {e.strerror}\r\n")
            os._exit(127)
        self.pid, self.fd = pid, fd
        fcntl.fcntl(fd, fcntl.F_SETFL, fcntl.fcntl(fd, fcntl.F_GETFL) | os.O_NONBLOCK)
        self.set_winsize()

    def set_winsize(self):
        s = self.screen
        try:
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", s.rows, s.cols, s.cols * self.fonts.cw,
                                                                  s.rows * self.fonts.ch))
        except OSError:
            pass

    def send(self, data):
        if not self.alive or not data:
            return
        data = data.encode() if isinstance(data, str) else data
        while data:
            try:
                n = os.write(self.fd, data)
                data = data[n:]
            except BlockingIOError:
                select.select([], [self.fd], [], 1)
            except OSError:
                return

    def read(self, budget=1 << 20):
        got = 0
        while got < budget:
            try:
                data = os.read(self.fd, 1 << 16)
            except BlockingIOError:
                break
            except OSError:  # EIO: the program exited and closed the terminal
                data = b""
            if not data:
                self.finish()
                break
            got += len(data)
            self.screen.feed(self.decoder.decode(data))
        if self.screen.replies:
            self.send("".join(self.screen.replies))
            self.screen.replies.clear()
        if self.screen.clipboard is not None:
            set_clipboard(self.screen.clipboard)
            self.screen.clipboard = None
        return got

    def finish(self):
        if not self.alive:
            return
        self.alive = False
        try:
            _, status = os.waitpid(self.pid, 0)
            self.exit_code = os.waitstatus_to_exitcode(status)
        except ChildProcessError:
            self.exit_code = 0
        try:
            os.close(self.fd)
        except OSError:
            pass

    def close(self):
        if self.alive:
            try:
                os.kill(self.pid, signal.SIGHUP)
            except ProcessLookupError:
                pass
            deadline = time.time() + 2
            while self.alive and time.time() < deadline:
                try:
                    done, status = os.waitpid(self.pid, os.WNOHANG)
                except ChildProcessError:
                    done, status = self.pid, 0
                if done:
                    self.alive = False
                    self.exit_code = os.waitstatus_to_exitcode(status)
                    break
                time.sleep(0.02)
            if self.alive:
                os.kill(self.pid, signal.SIGKILL)
                self.finish()

    # ── main loop ───────────────────────────────────────────────────────
    def run(self, screenshot=None):
        while self.alive:
            self.step()
        if screenshot:
            self.draw(force=True)
            pygame.image.save(self.window, screenshot)
        pygame.quit()
        return self.exit_code or 0

    def step(self, timeout=0.01):
        if self.alive:
            if select.select([self.fd], [], [], timeout)[0]:
                self.read()
        else:
            time.sleep(timeout)
        for event in pygame.event.get():
            self.handle(event)
        synced = 2026 in self.screen.modes and time.time() - self.last_draw < 0.15
        if not synced:
            self.draw()

    # ── geometry ────────────────────────────────────────────────────────
    def pixel_size(self, cols, rows):
        return cols * self.fonts.cw + 2 * PAD, rows * self.fonts.ch + 2 * PAD

    def cell_at(self, px, py):
        cw, ch = self.fonts.cw, self.fonts.ch
        return (max(0, min(self.screen.cols - 1, (px - PAD) // cw)), max(0, min(self.screen.rows - 1, (py - PAD) // ch)))

    def resized(self, w, h):
        cols, rows = max(2, (w - 2 * PAD) // self.fonts.cw), max(2, (h - 2 * PAD) // self.fonts.ch)
        self.window = pygame.display.get_surface()
        if (cols, rows) != (self.screen.cols, self.screen.rows):
            self.screen.resize(cols, rows)
            self.set_winsize()
        self.screen.touch()

    def zoom(self, delta):
        size = 15 if delta == 0 else max(7, min(48, self.fonts.size + delta))
        self.fonts = Fonts(size)
        self.screen.cell_px = (self.fonts.cw, self.fonts.ch)
        self.images.clear()
        w, h = self.window.get_size()
        self.resized(w, h)
        self.set_winsize()

    # ── drawing ─────────────────────────────────────────────────────────
    def visible_lines(self):
        s = self.screen
        if not self.scroll or s.in_alt:
            return s.lines
        back = list(s.scrollback)[-self.scroll:] if self.scroll else []
        return (back + s.lines)[:s.rows]

    def colors(self, style, selected):
        s = self.screen
        fg, bg, flags, _ = style
        if fg == DEFAULT and flags & BOLD:
            fgc = s.fg_rgb
        else:
            fgc = s.rgb(fg, True)
        bgc = s.rgb(bg, False)
        if flags & DIM:
            fgc = blend(fgc, bgc, 0.5)
        if bool(flags & INVERSE) != bool(5 in s.modes) != selected:
            fgc, bgc = bgc, fgc
        if flags & HIDDEN:
            fgc = bgc
        return fgc, bgc

    def draw(self, force=False):
        s = self.screen
        cursor = (s.x, s.y) if 25 in s.modes and not self.scroll else None
        if s.title != self.title:
            self.title = s.title
            pygame.display.set_caption(s.title or "mdterm")
        rows = set(range(s.rows)) if (s.dirty_all or force) else set(s.dirty)
        if cursor != self.cursor_cell:
            for c in (cursor, self.cursor_cell):
                if c:
                    rows.add(c[1])
        if not rows:
            return
        if s.image_version != getattr(self, "_image_version", -1):
            self._image_version = s.image_version
            self.images = {k: v for k, v in self.images.items() if k[0] in s.images}
        lines = self.visible_lines()
        sel = self.selection_cells()
        if s.dirty_all or force:
            self.window.fill(rgb_tuple(s.bg_rgb))
        for y in sorted(rows):
            if y < len(lines):
                self.draw_row(y, lines[y], sel)
        if cursor:
            self.draw_cursor(*cursor, lines)
        self.cursor_cell = cursor
        s.dirty.clear()
        s.dirty_all = False
        self.last_draw = time.time()
        pygame.display.flip()

    def draw_row(self, y, line, sel):
        cw, ch = self.fonts.cw, self.fonts.ch
        top = PAD + y * ch
        abs_row = self.abs_row(y)
        for x, (text, style) in enumerate(line):
            if text == "":
                continue
            selected = sel is not None and sel(x, abs_row)
            fgc, bgc = self.colors(style, selected)
            o = ord(text[0])
            wide = 2 if x + 1 < len(line) and line[x + 1][0] == "" else 1
            rect = pygame.Rect(PAD + x * cw, top, cw * wide, ch)
            self.window.fill(rgb_tuple(bgc), rect)
            if PUA0 <= o < PUA0 + 0x10000 and style[0] >= 256:
                self.draw_tile(rect, style[0] - 256, (o - PUA0) & 255, (o - PUA0) >> 8)
                continue
            if 0x2580 <= o <= 0x259F and len(text) == 1:
                draw_block(self.window, rect, o, fgc, bgc)
            elif text != " ":
                flags = style[2]
                self.window.blit(self.fonts.glyph(text, bool(flags & BOLD), bool(flags & ITALIC), fgc, wide), rect)
            flags = style[2]
            if flags & UNDERLINE or style[3]:
                pygame.draw.line(self.window, rgb_tuple(fgc), (rect.left, rect.bottom - 2), (rect.right - 1, rect.bottom - 2))
            if flags & STRIKE:
                pygame.draw.line(self.window, rgb_tuple(fgc), (rect.left, rect.centery), (rect.right - 1, rect.centery))
        if len(line) < self.screen.cols:
            self.window.fill(rgb_tuple(self.screen.bg_rgb), (PAD + len(line) * cw, top, (self.screen.cols - len(line)) * cw, ch))

    def draw_tile(self, rect, image_id, tx, ty):
        im = self.screen.images.get(image_id)
        if im is None:
            return
        cw, ch = self.fonts.cw, self.fonts.ch
        cols, rows = im.info.get("mdterm_cells", (max(1, round(im.width / cw)), max(1, round(im.height / ch))))
        key = (image_id, cw, ch)
        surf = self.images.get(key)
        if surf is None:
            scaled = im.resize((cols * cw, rows * ch)) if im.size != (cols * cw, rows * ch) else im
            surf = pygame.image.frombytes(scaled.tobytes(), scaled.size, "RGB")
            self.images[key] = surf
        self.window.blit(surf, rect.topleft, pygame.Rect(tx * cw, ty * ch, cw, ch))

    def draw_cursor(self, x, y, lines):
        cw, ch = self.fonts.cw, self.fonts.ch
        rect = pygame.Rect(PAD + x * cw, PAD + y * ch, cw, ch)
        color = rgb_tuple(self.screen.fg_rgb)
        if not self.focused:
            pygame.draw.rect(self.window, color, rect, 1)
        elif self.screen.cursor_shape == "bar":
            self.window.fill(color, (rect.left, rect.top, 2, ch))
        elif self.screen.cursor_shape == "underline":
            self.window.fill(color, (rect.left, rect.bottom - 2, cw, 2))
        else:
            text, style = lines[y][x] if y < len(lines) and x < len(lines[y]) else (" ", (DEFAULT, DEFAULT, 0, 0))
            fgc, bgc = self.colors(style, False)
            self.window.fill(rgb_tuple(fgc), rect)
            if text.strip() and not (PUA0 <= ord(text[0]) < PUA0 + 0x10000):
                self.window.blit(self.fonts.glyph(text, bool(style[2] & BOLD), bool(style[2] & ITALIC), bgc, 1), rect)

    # ── selection ───────────────────────────────────────────────────────
    def abs_row(self, y):
        """Row number counted from the oldest scrollback line, so selections survive scrolling."""
        return len(self.screen.scrollback) - (0 if self.screen.in_alt else self.scroll) + y

    def selection_cells(self):
        if not self.selection:
            return None
        (x0, r0), (x1, r1) = sorted(self.selection, key=lambda p: (p[1], p[0]))
        return lambda x, r: (r0, x0) <= (r, x) <= (r1, x1)

    def selected_text(self):
        if not self.selection:
            return ""
        s = self.screen
        (x0, r0), (x1, r1) = sorted(self.selection, key=lambda p: (p[1], p[0]))
        all_lines = (list(s.scrollback) + s.main) if not s.in_alt else ([[]] * len(s.scrollback) + s.lines)
        out = []
        for r in range(r0, r1 + 1):
            if 0 <= r < len(all_lines):
                cells = all_lines[r][(x0 if r == r0 else 0):(x1 + 1 if r == r1 else None)]
                out.append("".join(c for c, _ in cells if not (c and PUA0 <= ord(c[0]) < PUA0 + 0x10000)).rstrip())
        return "\n".join(out)

    def word_bounds(self, x, y):
        line = self.visible_lines()[y]
        text = "".join(c[:1] or " " for c, _ in line)
        start = end = x
        is_word = lambda c: c.isalnum() or c in "-_./~:@%+#?=&"
        while start > 0 and is_word(text[start - 1]):
            start -= 1
        while end < len(text) - 1 and is_word(text[end + 1]):
            end += 1
        return start, end

    def link_at(self, x, y):
        line = self.visible_lines()[y]
        link = line[x][1][3]
        if link:
            return self.screen.links.get(link)
        text = "".join(c[:1] or " " for c, _ in line)
        for m in URL_RE.finditer(text):
            if m.start() <= x < m.end():
                return m[0]
        return None

    # ── input ───────────────────────────────────────────────────────────
    def handle(self, event):
        t = event.type
        if t == pygame.QUIT:
            self.close()
        elif t == pygame.VIDEORESIZE:
            self.resized(event.w, event.h)
        elif t == pygame.WINDOWFOCUSGAINED or t == pygame.WINDOWFOCUSLOST:
            self.focused = t == pygame.WINDOWFOCUSGAINED
            if 1004 in self.screen.modes:
                self.send("\x1b[I" if self.focused else "\x1b[O")
            self.screen.touch(self.screen.y)
        elif t == pygame.WINDOWEXPOSED:
            self.screen.touch()
        elif t == pygame.KEYDOWN:
            self.key(event)
        elif t == pygame.TEXTINPUT:
            if self.suppress_text is not None and event.text == self.suppress_text:
                self.suppress_text = None
                return
            self.suppress_text = None
            self.type_text(event.text)
        elif t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP, pygame.MOUSEMOTION):
            self.mouse(event)
        elif t == pygame.MOUSEWHEEL:
            self.wheel(event)
        elif t == pygame.DROPFILE:
            self.paste(shlex.quote(event.file) + " ")

    def type_text(self, text):
        self.scroll_to_bottom()
        self.send(text)

    def scroll_to_bottom(self):
        if self.scroll:
            self.scroll = 0
            self.screen.touch()

    def key(self, event):
        mods = event.mod
        ctrl, shift, alt = bool(mods & pygame.KMOD_CTRL), bool(mods & pygame.KMOD_SHIFT), bool(mods & pygame.KMOD_ALT)
        k, uni = event.key, event.unicode or ""
        if ctrl and shift:  # terminal shortcuts
            if k == pygame.K_c:
                set_clipboard(self.selected_text())
                return self.suppress(uni)
            if k == pygame.K_v:
                self.paste(get_clipboard())
                return self.suppress(uni)
            if k == pygame.K_n:
                self.new_window()
                return self.suppress(uni)
        if ctrl and k in (pygame.K_EQUALS, pygame.K_PLUS, pygame.K_KP_PLUS):
            return self.suppress(uni) or self.zoom(1)
        if ctrl and k in (pygame.K_MINUS, pygame.K_KP_MINUS) and not shift:
            return self.suppress(uni) or self.zoom(-1)
        if ctrl and k == pygame.K_0:
            return self.suppress(uni) or self.zoom(0)
        if shift and not ctrl and not alt and k in (pygame.K_PAGEUP, pygame.K_PAGEDOWN) and not self.screen.in_alt:
            page = self.screen.rows - 1
            self.scroll = max(0, min(len(self.screen.scrollback), self.scroll + (page if k == pygame.K_PAGEUP else -page)))
            self.screen.touch()
            return
        seq = self.key_sequence(k, ctrl, shift, alt, uni)
        if seq is not None:
            self.suppress(uni)
            self.type_text(seq)

    def suppress(self, uni):
        self.suppress_text = uni or None

    def key_sequence(self, k, ctrl, shift, alt, uni):
        mod = 1 + shift + 2 * alt + 4 * ctrl
        app = 1 in self.screen.modes
        if k in CSI_KEYS:
            c = CSI_KEYS[k]
            if mod > 1:
                return f"\x1b[1;{mod}{c}"
            return ("\x1bO" if app else "\x1b[") + c
        if k in TILDE_KEYS:
            return f"\x1b[{TILDE_KEYS[k]};{mod}~" if mod > 1 else f"\x1b[{TILDE_KEYS[k]}~"
        if k in SS3_KEYS:
            return f"\x1b[1;{mod}{SS3_KEYS[k]}" if mod > 1 else "\x1bO" + SS3_KEYS[k]
        if k in (pygame.K_RETURN, pygame.K_KP_ENTER):
            return ("\x1b" if alt else "") + "\r"
        if k == pygame.K_BACKSPACE:
            return ("\x1b" if alt else "") + ("\x08" if ctrl else "\x7f")
        if k == pygame.K_TAB:
            return "\x1b[Z" if shift else "\t"
        if k == pygame.K_ESCAPE:
            return "\x1b"
        if ctrl and not shift or ctrl and uni in "@^_?":
            name = pygame.key.name(k)
            if len(name) == 1 and "a" <= name <= "z":
                return ("\x1b" if alt else "") + chr(ord(name) - 96)
            if name in CTRL_SYMBOLS or uni in CTRL_SYMBOLS:
                return ("\x1b" if alt else "") + CTRL_SYMBOLS.get(name, CTRL_SYMBOLS.get(uni))
            if name == "space":
                return "\x00"
            return None
        if alt and uni and uni.isprintable():
            return "\x1b" + uni
        return None  # ordinary text arrives as TEXTINPUT

    def paste(self, text):
        if not text:
            return
        text = text.replace("\r\n", "\r").replace("\n", "\r")
        if 2004 in self.screen.modes:
            text = "\x1b[200~" + text.replace("\x1b", "") + "\x1b[201~"
        self.type_text(text)

    def mouse_report(self, button, x, y, press, motion=False):
        mods = pygame.key.get_mods()
        code = button + (32 if motion else 0) + (4 if mods & pygame.KMOD_SHIFT else 0) + \
            (8 if mods & pygame.KMOD_ALT else 0) + (16 if mods & pygame.KMOD_CTRL else 0)
        if 1006 in self.screen.modes:
            self.send(f"\x1b[<{code};{x + 1};{y + 1}{'M' if press else 'm'}")
        else:
            if not press:
                code = 3 + (code & ~3)
            self.send(b"\x1b[M" + bytes([32 + code, min(255, 33 + x), min(255, 33 + y)]))

    def mouse(self, event):
        x, y = self.cell_at(*event.pos)
        tracking = self.screen.mouse_tracking and not pygame.key.get_mods() & pygame.KMOD_SHIFT
        if tracking:
            if event.type == pygame.MOUSEMOTION:
                held = event.buttons[0] or event.buttons[1] or event.buttons[2]
                if self.screen.mouse_tracking == 1003 or (self.screen.mouse_tracking == 1002 and held):
                    if (x, y) != getattr(self, "_last_motion", None):
                        self._last_motion = (x, y)
                        button = 0 if event.buttons[0] else 1 if event.buttons[1] else 2 if event.buttons[2] else 3
                        self.mouse_report(button, x, y, True, motion=True)
            elif event.button in (1, 2, 3):
                self.mouse_report(event.button - 1, x, y, event.type == pygame.MOUSEBUTTONDOWN)
            return
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            mods = pygame.key.get_mods()
            if mods & pygame.KMOD_CTRL:
                link = self.link_at(x, y)
                if link:
                    open_external(link)
                    return
            now = time.time()
            clicks = self.last_click[2] + 1 if now - self.last_click[0] < 0.4 and self.last_click[1] == (x, y) else 1
            self.last_click = (now, (x, y), clicks)
            row = self.abs_row(y)
            if clicks == 2:
                a, b = self.word_bounds(x, y)
                self.selection = ((a, row), (b, row))
            elif clicks >= 3:
                self.selection = ((0, row), (self.screen.cols - 1, row))
            else:
                self.selection = ((x, row), (x, row))
                self.selecting = True
            self.screen.touch()
        elif event.type == pygame.MOUSEMOTION and self.selecting:
            self.selection = (self.selection[0], (x, self.abs_row(y)))
            self.screen.touch()
        elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            self.selecting = False
            if self.selection and self.selection[0] == self.selection[1]:
                self.selection = None
                self.screen.touch()
            elif self.selection:
                set_clipboard(self.selected_text(), primary=True)
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 2:
            self.paste(get_clipboard(primary=True) or get_clipboard())

    def wheel(self, event):
        s = self.screen
        steps = int(event.y) or (1 if event.precise_y > 0 else -1 if event.precise_y < 0 else 0)
        if not steps:
            return
        if s.mouse_tracking and not pygame.key.get_mods() & pygame.KMOD_SHIFT:
            x, y = self.cell_at(*pygame.mouse.get_pos())
            for _ in range(min(abs(steps), 5)):
                self.mouse_report(64 if steps > 0 else 65, x, y, True)
        elif s.in_alt:
            if 1007 in s.modes:
                key = ("\x1bO" if 1 in s.modes else "\x1b[") + ("A" if steps > 0 else "B")
                self.send(key * (3 * abs(steps)))
        else:
            self.scroll = max(0, min(len(s.scrollback), self.scroll + 3 * steps))
            s.touch()

    def new_window(self):
        main = os.path.join(os.path.dirname(os.path.abspath(__file__)), "__main__.py")
        cwd = self.screen.cwd or os.getcwd()
        subprocess.Popen([sys.executable, "-I", main, "--cwd", cwd], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ── helpers ────────────────────────────────────────────────────────────────
def rgb_tuple(c):
    return (c >> 16) & 255, (c >> 8) & 255, c & 255


def blend(a, b, t):
    return sum(int(((a >> s) & 255) * (1 - t) + ((b >> s) & 255) * t) << s for s in (16, 8, 0))


def draw_block(surface, rect, o, fg, bg):
    """Block elements U+2580–U+259F drawn exactly to the cell, so bars and half blocks line up."""
    x, y, w, h = rect
    col = rgb_tuple(fg)
    if o == 0x2580:
        surface.fill(col, (x, y, w, h // 2))
    elif 0x2581 <= o <= 0x2588:  # lower eighths … full block
        part = round(h * (o - 0x2580) / 8)
        surface.fill(col, (x, y + h - part, w, part))
    elif 0x2589 <= o <= 0x258F:  # left seven eighths … one eighth
        part = round(w * (0x2590 - o) / 8)
        surface.fill(col, (x, y, part, h))
    elif o == 0x2590:
        surface.fill(col, (x + w // 2, y, w - w // 2, h))
    elif 0x2591 <= o <= 0x2593:
        surface.fill(rgb_tuple(blend(bg, fg, (o - 0x2590) / 4)), rect)
    elif o == 0x2594:
        surface.fill(col, (x, y, w, max(1, h // 8)))
    elif o == 0x2595:
        surface.fill(col, (x + w - max(1, w // 8), y, max(1, w // 8), h))
    else:  # quadrants
        quads = {0x2596: "l", 0x2597: "r", 0x2598: "L", 0x2599: "Llr", 0x259A: "Lr", 0x259B: "LRl", 0x259C: "LRr",
                 0x259D: "R", 0x259E: "Rl", 0x259F: "Rlr"}.get(o, "")
        hw, hh = w // 2, h // 2
        for q in quads:
            surface.fill(col, {"L": (x, y, hw, hh), "R": (x + hw, y, w - hw, hh), "l": (x, y + hh, hw, h - hh),
                               "r": (x + hw, y + hh, w - hw, h - hh)}[q])


_clip = {}


def set_clipboard(text, primary=False):
    if not text:
        return
    _clip["primary" if primary else "clipboard"] = text
    try:
        if not primary:
            pygame.scrap.put_text(text)
            return
    except Exception:
        pass
    tool = (["xclip", "-selection", "primary" if primary else "clipboard"] if shutil.which("xclip") else
            ["xsel", "--primary" if primary else "--clipboard", "--input"] if shutil.which("xsel") else
            ["wl-copy"] + (["--primary"] if primary else []) if shutil.which("wl-copy") else None)
    if tool:
        try:
            subprocess.run(tool, input=text.encode(), timeout=2)
        except (OSError, subprocess.SubprocessError):
            pass


def get_clipboard(primary=False):
    if not primary:
        try:
            text = pygame.scrap.get_text()
            if text:
                return text
        except Exception:
            pass
    return _clip.get("primary" if primary else "clipboard", "")


def make_icon(size=256):
    """The mdterm icon: a dark rounded window with a prompt and a small picture."""
    surf = pygame.Surface((size, size), pygame.SRCALPHA)
    r = size // 8
    pygame.draw.rect(surf, (24, 26, 32), (0, 0, size, size), border_radius=r)
    pygame.draw.rect(surf, (97, 175, 239), (0, 0, size, size), width=max(2, size // 32), border_radius=r)
    u = size / 16
    pygame.draw.lines(surf, (152, 195, 121), False, [(3 * u, 4 * u), (6 * u, 6.5 * u), (3 * u, 9 * u)], max(2, int(u)))
    pygame.draw.rect(surf, (229, 192, 123), (7.5 * u, 8.5 * u, 3.5 * u, 0.9 * u))
    pygame.draw.rect(surf, (198, 120, 221), (9 * u, 3 * u, 4.5 * u, 3.5 * u), border_radius=int(u / 2))
    pygame.draw.polygon(surf, (24, 26, 32), [(9.5 * u, 6 * u), (11 * u, 4.2 * u), (12.8 * u, 6 * u)])
    return surf
