"""Full-resolution pictures in terminals that can't draw them (GNOME Terminal and other X11 terminals):
borderless child windows of the terminal's own window, placed exactly over the picture's cells (the
ueberzug technique). Child windows move, hide and stack with the terminal. Talks to libX11 via ctypes."""
import ctypes
import ctypes.util
import os
import select
import shutil
import sys
import termios
import time

MARK_A, MARK_B = (255, 0, 255), (0, 255, 255)  # calibration colours (magenta, cyan)


class XWindowAttributes(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int), ("y", ctypes.c_int), ("width", ctypes.c_int), ("height", ctypes.c_int),
                ("border_width", ctypes.c_int), ("depth", ctypes.c_int), ("visual", ctypes.c_void_p),
                ("root", ctypes.c_ulong), ("class_", ctypes.c_int), ("bit_gravity", ctypes.c_int),
                ("win_gravity", ctypes.c_int), ("backing_store", ctypes.c_int), ("backing_planes", ctypes.c_ulong),
                ("backing_pixel", ctypes.c_ulong), ("save_under", ctypes.c_int), ("colormap", ctypes.c_ulong),
                ("map_installed", ctypes.c_int), ("map_state", ctypes.c_int), ("all_event_masks", ctypes.c_long),
                ("your_event_mask", ctypes.c_long), ("do_not_propagate_mask", ctypes.c_long),
                ("override_redirect", ctypes.c_int), ("screen", ctypes.c_void_p)]


class XImage(ctypes.Structure):
    _fields_ = [("width", ctypes.c_int), ("height", ctypes.c_int), ("xoffset", ctypes.c_int), ("format", ctypes.c_int),
                ("data", ctypes.c_void_p), ("byte_order", ctypes.c_int), ("bitmap_unit", ctypes.c_int),
                ("bitmap_bit_order", ctypes.c_int), ("bitmap_pad", ctypes.c_int), ("depth", ctypes.c_int),
                ("bytes_per_line", ctypes.c_int), ("bits_per_pixel", ctypes.c_int), ("red_mask", ctypes.c_ulong),
                ("green_mask", ctypes.c_ulong), ("blue_mask", ctypes.c_ulong)]


_ERROR_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)(lambda d, e: 0)


def _xlib():
    path = ctypes.util.find_library("X11")
    if not path:
        return None
    x = ctypes.CDLL(path)
    P, U, I, L = ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long
    sigs = {"XOpenDisplay": (P, [ctypes.c_char_p]), "XCloseDisplay": (I, [P]), "XDefaultRootWindow": (U, [P]),
            "XInternAtom": (U, [P, ctypes.c_char_p, I]), "XFree": (I, [P]), "XFlush": (I, [P]), "XSync": (I, [P, I]),
            "XGetWindowProperty": (I, [P, U, U, L, L, I, U, ctypes.POINTER(U), ctypes.POINTER(I),
                                       ctypes.POINTER(U), ctypes.POINTER(U), ctypes.POINTER(P)]),
            "XGetWindowAttributes": (I, [P, U, ctypes.POINTER(XWindowAttributes)]),
            "XGetImage": (ctypes.POINTER(XImage), [P, U, I, I, ctypes.c_uint, ctypes.c_uint, U, I]),
            "XCreateImage": (ctypes.POINTER(XImage), [P, P, ctypes.c_uint, I, I, P, ctypes.c_uint, ctypes.c_uint, I, I]),
            "XCreatePixmap": (U, [P, U, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint]), "XFreePixmap": (I, [P, U]),
            "XCreateGC": (P, [P, U, U, P]), "XFreeGC": (I, [P, P]),
            "XPutImage": (I, [P, U, P, ctypes.POINTER(XImage), I, I, I, I, ctypes.c_uint, ctypes.c_uint]),
            "XCreateSimpleWindow": (U, [P, U, I, I, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, U, U]),
            "XSetWindowBackgroundPixmap": (I, [P, U, U]), "XMapRaised": (I, [P, U]), "XUnmapWindow": (I, [P, U]),
            "XMapWindow": (I, [P, U]), "XMoveWindow": (I, [P, U, I, I]),
            "XMoveResizeWindow": (I, [P, U, I, I, ctypes.c_uint, ctypes.c_uint]), "XClearWindow": (I, [P, U]),
            "XDestroyWindow": (I, [P, U]), "XSetErrorHandler": (P, [P])}
    for name, (res, args) in sigs.items():
        fn = getattr(x, name)
        fn.restype, fn.argtypes = res, args
    return x


def available():
    """X11 desktop session, local, and libX11 present."""
    return (sys.platform.startswith("linux") and bool(os.environ.get("DISPLAY")) and not os.environ.get("SSH_CONNECTION")
            and os.environ.get("XDG_SESSION_TYPE", "x11") != "wayland" and ctypes.util.find_library("X11") is not None)


def ancestors():
    pids, p = set(), os.getpid()
    while p > 1 and p not in pids:
        pids.add(p)
        try:
            p = int(open(f"/proc/{p}/stat").read().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            break
    return pids


class Picture:
    """One picture's windows: `clip` (visible part, child of the terminal) holds `inner` (the whole picture)."""
    __slots__ = ("clip", "inner", "image", "pixmap", "offset", "geometry", "shown")

    def __init__(self, clip, inner):
        self.clip, self.inner = clip, inner
        self.image = self.pixmap = self.offset = self.geometry = None
        self.shown = False


class Overlay:
    def __init__(self):
        self.x = _xlib()
        self.dpy = self.x.XOpenDisplay(None) if self.x else None
        if not self.dpy:
            raise OSError("no X display")
        self.x.XSetErrorHandler(ctypes.cast(_ERROR_HANDLER, ctypes.c_void_p))  # a closed window must not kill us
        self.windows = {}  # key -> Picture
        self.hidden = False  # the whole overlay (terminal not in front)
        self.term = self.terminal_window()
        if not self.term:
            raise OSError("terminal window not found")
        attrs = XWindowAttributes()
        self.x.XGetWindowAttributes(self.dpy, self.term, ctypes.byref(attrs))
        self.depth, self.visual = attrs.depth, attrs.visual
        self.gc = self.x.XCreateGC(self.dpy, self.term, 0, None)
        self.origin, self.cell = calibrate(self)

    # ── X helpers ───────────────────────────────────────────────────────
    def prop(self, window, name, count=1024):
        atom = self.x.XInternAtom(self.dpy, name.encode(), 1)
        if not atom:
            return []
        t, f, n, after, data = ctypes.c_ulong(), ctypes.c_int(), ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_void_p()
        if self.x.XGetWindowProperty(self.dpy, window, atom, 0, count, 0, 0, ctypes.byref(t), ctypes.byref(f),
                                     ctypes.byref(n), ctypes.byref(after), ctypes.byref(data)) != 0 or not data:
            return []
        values = list(ctypes.cast(data, ctypes.POINTER(ctypes.c_ulong))[:n.value]) if f.value == 32 else []
        self.x.XFree(data)
        return values

    def terminal_window(self):
        """WINDOWID if the terminal sets it, else the desktop window owned by one of our ancestor processes."""
        wid = os.environ.get("WINDOWID", "")
        if wid.isdigit():
            return int(wid)
        root = self.x.XDefaultRootWindow(self.dpy)
        mine = ancestors()
        owned = [w for w in self.prop(root, "_NET_CLIENT_LIST") if set(self.prop(w, "_NET_WM_PID")) & mine]
        active = self.prop(root, "_NET_ACTIVE_WINDOW")
        if active and active[0] in owned:
            return active[0]
        return owned[0] if len(owned) == 1 else None

    def grab(self):
        """The terminal window's pixels as BGRX bytes, with its size."""
        attrs = XWindowAttributes()
        self.x.XGetWindowAttributes(self.dpy, self.term, ctypes.byref(attrs))
        img = self.x.XGetImage(self.dpy, self.term, 0, 0, attrs.width, attrs.height, 0xFFFFFFFF, 2)
        if not img:
            return None, 0, 0, 0
        im = img.contents
        data = ctypes.string_at(im.data, im.bytes_per_line * im.height)
        stride = im.bytes_per_line
        self.x.XFree(im.data)
        self.x.XFree(img)
        return data, attrs.width, attrs.height, stride

    # ── pictures ────────────────────────────────────────────────────────
    # Each picture is uploaded once, as the background of a window as big as the whole picture, inside a
    # "clip" window the size of its visible part. Scrolling only moves those two windows: no pixels are sent.
    def upload(self, im):
        """A server-side pixmap holding a PIL image."""
        w, h = im.size
        data = im.convert("RGB").convert("RGBA").tobytes("raw", "BGRA")  # opaque alpha byte for ARGB visuals
        buf = ctypes.create_string_buffer(data, len(data))
        xi = self.x.XCreateImage(self.dpy, self.visual, self.depth, 2, 0, ctypes.cast(buf, ctypes.c_void_p), w, h, 32, 0)
        pixmap = self.x.XCreatePixmap(self.dpy, self.term, w, h, self.depth)
        self.x.XPutImage(self.dpy, pixmap, self.gc, xi, 0, 0, 0, 0, w, h)
        xi.contents.data = None  # the buffer belongs to Python
        self.x.XFree(xi)
        return pixmap

    def show(self, key, im, x, y, box=None):
        """Show the part box = (left, top, right, bottom) of a PIL image (default: all of it) with its top-left
        at pixel (x, y) of the terminal's text area. Showing the same image again, anywhere, sends no pixels."""
        left, top, right, bottom = box or (0, 0, *im.size)
        w, h = right - left, bottom - top
        if w <= 0 or h <= 0:
            return self.hide(key)
        p = self.windows.get(key)
        if p is None:
            clip = self.x.XCreateSimpleWindow(self.dpy, self.term, 0, 0, 1, 1, 0, 0, 0)
            self.x.XSetWindowBackgroundPixmap(self.dpy, clip, 0)  # None: always covered by the picture
            inner = self.x.XCreateSimpleWindow(self.dpy, clip, 0, 0, 1, 1, 0, 0, 0)
            p = self.windows[key] = Picture(clip, inner)
        if p.image is not im:
            pixmap = self.upload(im)
            self.x.XMoveResizeWindow(self.dpy, p.inner, -left, -top, *im.size)
            self.x.XSetWindowBackgroundPixmap(self.dpy, p.inner, pixmap)
            self.x.XClearWindow(self.dpy, p.inner)
            self.x.XMapWindow(self.dpy, p.inner)
            if p.pixmap:
                self.x.XFreePixmap(self.dpy, p.pixmap)
            p.image, p.pixmap, p.offset = im, pixmap, (left, top)
        ox, oy = self.origin
        geometry = (ox + x, oy + y, w, h)
        if p.geometry != geometry:
            self.x.XMoveResizeWindow(self.dpy, p.clip, *geometry)
            p.geometry = geometry
        if p.offset != (left, top):
            self.x.XMoveWindow(self.dpy, p.inner, -left, -top)
            p.offset = (left, top)
        if not p.shown:
            p.shown = True
            if not self.hidden:
                self.x.XMapRaised(self.dpy, p.clip)
        self.x.XFlush(self.dpy)

    def hide(self, key=None):
        changed = False
        for k in ([key] if key is not None else list(self.windows)):
            p = self.windows.get(k)
            if p and p.shown:
                p.shown, changed = False, True
                self.x.XUnmapWindow(self.dpy, p.clip)
        if changed:
            self.x.XFlush(self.dpy)

    def set_hidden(self, hidden):
        """Hide or bring back every picture that is showing, e.g. while another window is in front."""
        if hidden == self.hidden:
            return
        self.hidden = hidden
        for p in self.windows.values():
            if p.shown:
                (self.x.XUnmapWindow if hidden else self.x.XMapRaised)(self.dpy, p.clip)
        self.x.XFlush(self.dpy)

    def close(self):
        if not self.dpy:
            return
        for p in self.windows.values():
            self.x.XDestroyWindow(self.dpy, p.clip)  # and the picture window inside it
            if p.pixmap:
                self.x.XFreePixmap(self.dpy, p.pixmap)
        self.windows.clear()
        self.x.XFreeGC(self.dpy, self.gc)
        self.x.XSync(self.dpy, 0)
        self.x.XCloseDisplay(self.dpy)
        self.dpy = None


def find_block(data, width, height, stride, rgb):
    """Bounding box (x0, y0, x1, y1) of the pixels with exactly this colour, or None. Matches must start on a
    pixel: the same bytes can also appear straddling two pixels (e.g. 24-bit windows with a zero padding byte)."""
    needle = bytes((rgb[2], rgb[1], rgb[0]))
    first = last = None
    i = data.find(needle)
    while i >= 0:
        if i % 4 == 0 and (i % stride) // 4 < width:
            first = i
            break
        i = data.find(needle, i + 1)
    if first is None:
        return None
    i = data.rfind(needle)
    while i >= 0:
        if i % 4 == 0 and (i % stride) // 4 < width:
            last = i
            break
        i = data.rfind(needle, 0, i + len(needle) - 1)  # allow overlaps, or a straddling match hides the real one
    y0, x0 = divmod(first, stride)
    y1, x1 = divmod(last, stride)
    return x0 // 4, y0, x1 // 4, y1


def calibrate(ov, timeout=1.5):
    """Draw two coloured blocks on the alternate screen, find them in the window's pixels, and work out where
    cell (0, 0) is and how big a cell is. Leaves the screen as it was."""
    cols, rows = shutil.get_terminal_size()
    a, b = (2, 1), (cols - 6, rows - 3)  # (col, row) of each 4×2-cell block
    fd = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY)
    old = termios.tcgetattr(fd)
    try:
        new = termios.tcgetattr(fd)
        new[3] &= ~(termios.ICANON | termios.ECHO)
        termios.tcsetattr(fd, termios.TCSANOW, new)
        block = lambda c, r, rgb: "".join(f"\x1b[{r + 1 + k};{c + 1}H\x1b[48;2;{rgb[0]};{rgb[1]};{rgb[2]}m    "
                                          for k in range(2))
        os.write(fd, ("\x1b[?1049h\x1b[?25l\x1b[0m\x1b[2J" + block(*a, MARK_A) + block(*b, MARK_B) + "\x1b[0m").encode())
        end = time.monotonic() + timeout
        found = None
        while time.monotonic() < end:
            time.sleep(0.03)
            data, w, h, stride = ov.grab()
            if data:
                pa, pb = find_block(data, w, h, stride, MARK_A), find_block(data, w, h, stride, MARK_B)
                if pa and pb and pb[0] > pa[0] and pb[1] > pa[1]:
                    found = pa, pb
                    break
    finally:
        os.write(fd, b"\x1b[2J\x1b[?25h\x1b[?1049l")
        while select.select([fd], [], [], 0)[0]:  # drop anything typed meanwhile
            os.read(fd, 1024)
        termios.tcsetattr(fd, termios.TCSANOW, old)
        os.close(fd)
    if not found:
        raise OSError("could not find the terminal's text area")
    pa, pb = found
    cw = (pb[0] - pa[0]) / (b[0] - a[0])
    ch = (pb[1] - pa[1]) / (b[1] - a[1])
    if not (3 <= cw <= 200 and 6 <= ch <= 400) or abs((pa[2] - pa[0] + 1) - 4 * cw) > 2:
        raise OSError("calibration did not line up")
    return (round(pa[0] - a[0] * cw), round(pa[1] - a[1] * ch)), (cw, ch)


def open_overlay():
    """An Overlay for this terminal, or None when pictures can't be placed over it."""
    if not available() or not sys.stdout.isatty():
        return None
    try:
        return Overlay()
    except Exception:
        return None


if __name__ == "__main__":  # manual check: python -m mdview.overlay picture.png
    from PIL import Image
    ov = open_overlay()
    print("overlay:", bool(ov), ov and (ov.origin, ov.cell))
    if ov and len(sys.argv) > 1:
        cw, ch = ov.cell
        im = Image.open(sys.argv[1])
        im.thumbnail((int(40 * cw), int(12 * ch)))
        print("\n" * 14)
        ov.show("t", im, int(2 * cw), int(2 * ch))
        time.sleep(4)
        ov.close()
    sys.exit(0 if ov else 1)
