"""Full-screen viewer that takes over the current terminal (like btop): clickable #anchors and file links,
section keys, history, and pictures through whichever engine the terminal supports (see graphics.py)."""
import asyncio
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from rich.segment import Segment
from rich.style import Style
from textual.app import App
from textual.binding import Binding
from textual.containers import ScrollableContainer
from textual.strip import Strip
from textual.widget import Widget
from textual.widgets import Footer

from mdview import graphics
from mdview.media import cell_image
from mdview.render import BG, render_files, render_text_lines

MD_EXT = (".md", ".markdown", ".mdown", ".mkd")
POSITIONED = ("sixel", "iterm", "overlay")  # engines that draw pictures at screen positions after each repaint
TEXT_AT = re.compile(r"\x1b\[(\d+);(\d+)H(?=[^\x1b]|\x1b\[[\d;]*m)")  # a cursor move followed by text


def slugify(text, seen):
    s = re.sub(r"[^\w\- ]", "", text.strip().lower()).replace(" ", "-")
    n = seen.get(s, 0)
    seen[s] = n + 1
    return s if n == 0 else f"{s}-{n}"


def open_external(target):
    if sys.platform == "win32":
        os.startfile(target)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", target], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)


def viewer_app(paths):
    engine = graphics.detect()  # ask the terminal before Textual takes it over
    if not os.environ.get("COLORTERM") and graphics.capabilities()["version"]:
        os.environ["COLORTERM"] = "truecolor"  # it identifies itself (e.g. XTerm(390)): it takes 24-bit colour codes
    overlay = None
    if engine == "overlay":
        from mdview.overlay import open_overlay
        overlay = open_overlay()
        if overlay:
            graphics._state["cell"] = overlay.cell  # measured, so pictures fill their cells exactly
        else:
            engine = "sextants" if graphics.draws_sextants() else "blocks"
    graphics.cell_size()

    class Lines(Widget):
        def __init__(self, lines):
            super().__init__()
            self.lines = lines
            self.styles.height = len(lines)
            self.styles.width = max((Segment.get_line_length(l) for l in lines), default=1)

        def render_line(self, y):
            return Strip(self.lines[y]) if y < len(self.lines) else Strip.blank(self.size.width)

    class Doc(ScrollableContainer):
        def on_resize(self, event):
            self.app.call_after_refresh(self.app.relayout)

    class Viewer(App):
        CSS = """
        Screen { background: #000000; }
        #doc { background: #000000; scrollbar-size: 1 1; }
        """
        ENABLE_COMMAND_PALETTE = False
        BINDINGS = [Binding("ctrl+c", "quit", "Quit", priority=True), Binding("q,escape,ctrl+q", "quit", show=False),
                    Binding("backspace", "back", "Back"),
                    Binding("right_square_bracket", "heading(1)", "Next section"),
                    Binding("left_square_bracket", "heading(-1)", "Previous"),
                    *[Binding(str(n), f"section({n})", show=False) for n in range(1, 10)],
                    Binding("space", "page(1)", show=False), Binding("b", "page(-1)", show=False),
                    Binding("j", "line(1)", show=False), Binding("k", "line(-1)", show=False),
                    Binding("g", "edge(0)", show=False), Binding("G", "edge(1)", show=False)]

        def __init__(self):
            super().__init__()
            self.paths, self.history, self.links, self.heads, self.rendered_w = paths, [], [], [], None
            self.busy = asyncio.Lock()  # resizes can fire faster than a render finishes
            self.sent = set()  # pictures already handed to the terminal (mdterm, kitty)
            self.pictures = []  # (widget, image, cols, rows, key) drawn at screen positions
            self.scaled, self.encoded = {}, {}
            self.place_timer, self.pending, self.placed = None, None, {}  # placed: screen row → right edge
            self.place_queued = False  # overlay: a placement is waiting for the next frame
            self.engine, self.overlay = engine, overlay

        def compose(self):
            yield Doc(id="doc")
            yield Footer()

        @property
        def doc(self):
            return self.query_one("#doc")

        def on_mount(self):
            self.doc.focus()
            self.watch(self.doc, "scroll_y", self.schedule_place, init=False)
            self.watch(self.doc, "scroll_x", self.schedule_place, init=False)
            self.call_after_refresh(self.relayout)
            if self.engine in ("sixel", "iterm") and getattr(self, "_driver", None) is not None:
                raw = self._driver.write  # Textual's frames erase pictures they overwrite: redraw those rows

                def frames(data):
                    raw(data)
                    self.painted(data)
                self._driver.write = frames

        def on_unmount(self):
            if self.overlay:
                self.overlay.close()

        def on_app_blur(self):  # another tab or window in front: overlay windows must not float over it
            if self.overlay:
                self.overlay.set_hidden(True)

        def on_app_focus(self):
            if self.overlay:
                self.overlay.set_hidden(False)
            self.schedule_place()

        async def relayout(self):
            if self.doc.size.width and self.doc.size.width != self.rendered_w:
                frac = self.doc.scroll_y / max(1, self.doc.virtual_size.height)
                await self.load(self.paths, y=frac, keep=True)

        async def load(self, paths, anchor="", y=0.0, keep=False):
            async with self.busy:
                await self._load(paths, anchor, y, keep)

        def write(self, data):
            driver = getattr(self, "_driver", None)
            if driver is not None and data:
                driver.write(data)

        def picture_widget(self, im, cols, rows):
            if self.engine == "mdterm":
                iid = graphics.image_id(im, cols, rows)
                if iid not in self.sent:
                    self.write(graphics.transmit(im, cols, rows, iid))
                    self.sent.add(iid)
                return Lines(graphics.placeholder_rows(iid, cols, rows, BG.bgcolor))
            if self.engine == "kitty":
                iid = graphics.image_id(im, cols, rows)
                if iid not in self.sent:
                    self.write(graphics.kitty_virtual(im, cols, rows, iid))
                    self.sent.add(iid)
                return Lines(graphics.kitty_rows(iid, cols, rows, BG.bgcolor))
            if self.engine in POSITIONED:  # an empty black area the picture is drawn over
                w = Lines([[Segment(" " * cols, BG)] for _ in range(rows)])
                self.pictures.append((w, im, cols, rows, graphics.image_id(im, cols, rows)))
                return w
            return Lines(render_text_lines(cell_image(im, cols, rows, self.engine)))

        async def _load(self, paths, anchor, y, keep):
            self.paths, self.rendered_w = [Path(p) for p in paths], self.doc.size.width
            blocks = render_files(self.paths, max(20, self.rendered_w - 1))[0]
            self.links, self.heads, widgets, off, seen = [], [], [], 0, {}
            self.pictures = []
            if self.overlay:
                self.overlay.hide()
            for b in blocks:
                if b[0] == "img":
                    if self.engine != "off":
                        widgets.append(self.picture_widget(*b[1:]))
                        off += b[3]
                    continue
                lines, hid = [], set()
                for y_, line in enumerate(b[1]):
                    new = []
                    for s in line:
                        st = s.style
                        h = st.meta.get("h") if st is not None and st._meta else None
                        if h and h[0] not in hid:
                            hid.add(h[0])
                            self.heads.append((off + y_, h[1], h[2], slugify(h[2], seen)))
                        if st is not None and st.link:
                            self.links.append(st.link)
                            st = st.update_link(None) + Style(underline=True, meta={
                                "@click": f"app.follow({len(self.links) - 1})"})
                        new.append(Segment(s.text, st, s.control))
                    lines.append(new)
                widgets.append(Lines(lines))
                off += len(lines)
            await self.doc.remove_children()
            await self.doc.mount_all(widgets)
            self.title = " + ".join(p.name for p in self.paths)
            target = next((h[0] for h in self.heads if h[3] == anchor.lower()), None) if anchor else None
            self.call_after_refresh(lambda: self.doc.scroll_to(
                y=target if target is not None else round(y * self.doc.virtual_size.height) if keep else y,
                animate=False))
            self.call_after_refresh(self.schedule_place)

        # ── pictures drawn at screen positions (sixel, iTerm2, X11 overlay) ──
        def schedule_place(self, *_):
            self.pending = "all"
            self.arm()

        def painted(self, data):
            rows = {int(y) - 1 for y, x in TEXT_AT.findall(data) if int(x) - 1 < self.placed.get(int(y) - 1, 0)}
            if rows:
                if self.pending != "all":
                    self.pending = (self.pending or set()) | rows
                self.arm()

        def arm(self):
            if self.engine not in POSITIONED:
                return
            if self.overlay:  # moving X windows is cheap: follow every frame, don't wait for scrolling to stop
                if not self.place_queued:
                    self.place_queued = True
                    self.call_after_refresh(self.place_pictures)
                return
            if self.place_timer:
                self.place_timer.stop()
            self.place_timer = self.set_timer(0.04, self.place_pictures)  # after Textual has painted the frame

        def full(self, key, im, cols, rows):
            if key not in self.scaled:
                self.scaled[key] = graphics.scaled(im, cols, rows)
            return self.scaled[key]

        def cached(self, part, make):
            if part not in self.encoded:
                self.encoded[part] = make()
                while len(self.encoded) > 600:
                    del self.encoded[next(iter(self.encoded))]
            return self.encoded[part]

        def place_pictures(self):
            only = None if self.pending == "all" else self.pending or set()  # None: everything moved
            self.place_timer, self.pending, self.place_queued = None, None, False
            region = self.doc.scrollable_content_region
            sx, sy = round(self.doc.scroll_x), round(self.doc.scroll_y)
            out, shown = [], set()
            if only is None:
                self.placed = {}
            for w, im, cols, rows, key in self.pictures:
                vr = w.virtual_region
                top, left = region.y + vr.y - sy, region.x + vr.x - sx
                r0, r1 = max(0, region.y - top), min(rows, region.bottom - top)
                c0, c1 = max(0, region.x - left), min(cols, region.right - left)
                if r0 >= r1 or c0 >= c1:
                    continue
                if only is None:
                    for r in range(top + r0, top + r1):
                        self.placed[r] = max(self.placed.get(r, 0), left + c1)
                elif not any(top + r in only for r in range(r0, r1)):
                    continue
                full = self.full(key, im, cols, rows)
                if self.overlay:  # uploaded once; moving and re-cropping it only moves its windows
                    cw, ch = self.overlay.cell
                    self.overlay.show(key, full, round((left + c0) * cw), round((top + r0) * ch),
                                      graphics.crop_box(full, cols, rows, c0, r0, c1, r1))
                    shown.add(key)
                elif self.engine == "sixel":  # row strips: scrolling only redraws cached strips
                    step = graphics.sixel_step()
                    for r in range(r0, r1):
                        if only is not None and top + r not in only:
                            continue
                        for ca in range(c0, c1, step):
                            cb = min(c1, ca + step)
                            seq = self.cached((key, r, ca, cb), lambda: graphics.sixel_strip(full, cols, rows, r, ca, cb))
                            out.append(graphics.at_cell(seq, top + r, left + ca))
                else:
                    seq = self.cached((key, c0, r0, c1, r1), lambda: graphics.iterm(
                        graphics.crop(full, cols, rows, c0, r0, c1, r1), c1 - c0, r1 - r0, prescaled=True))
                    out.append(graphics.at_cell(seq, top + r0, left + c0))
            if self.overlay:
                for key in set(self.overlay.windows) - shown:
                    self.overlay.hide(key)
            self.write("".join(out))

        # ── links, history, keys ──
        def jump(self, anchor):
            anchor = urllib.parse.unquote(anchor).lower()
            for y, _, text, slug in self.heads:
                if anchor in (slug, text.lower()):
                    self.doc.scroll_to(y=y, animate=False)
                    return
            self.notify(f"No heading #{anchor}", severity="warning")

        async def action_follow(self, i):
            href = self.links[i]
            if href.startswith("#"):
                return self.jump(href[1:])
            if href.startswith("file:"):
                u = urllib.parse.urlparse(href)
                p = Path(urllib.request.url2pathname(u.path))
                if p.suffix.lower() in MD_EXT and p.is_file():
                    self.history.append((self.paths, self.doc.scroll_y))
                    return await self.load([p], anchor=u.fragment)
                if not p.exists():
                    return self.notify(f"Not found: {p}", severity="error")
                href = str(p)
            try:
                open_external(href)
                self.notify(f"Opening {href}")
            except OSError as e:
                self.notify(str(e), severity="error")

        async def action_back(self):
            if self.history:
                paths, y = self.history.pop()
                await self.load(paths, y=y)

        def action_heading(self, step):
            """Jump to the next (step 1) or previous (step -1) heading."""
            y = self.doc.scroll_y
            ys = [h[0] for h in self.heads]
            target = (next((t for t in ys if t > y + 1), None) if step > 0 else  # a heading already at the top
                      next((t for t in reversed(ys) if t < y - 1), None))     # (within a row) doesn't count
            if target is not None:
                self.doc.scroll_to(y=target, animate=False)

        def action_section(self, n):
            """Jump to the n-th top-level section."""
            levels = sorted({h[1] for h in self.heads})
            if levels:  # a lone title heading doesn't count: number its sections instead
                top = levels[1] if len(levels) > 1 and sum(h[1] == levels[0] for h in self.heads) == 1 else levels[0]
                tops = [h[0] for h in self.heads if h[1] == top]
                if n <= len(tops):
                    self.doc.scroll_to(y=tops[n - 1], animate=False)

        def action_page(self, n):
            self.doc.scroll_to(y=self.doc.scroll_y + n * self.doc.size.height, animate=False)

        def action_line(self, n):
            self.doc.scroll_to(y=self.doc.scroll_y + n, animate=False)

        def action_edge(self, end):
            self.doc.scroll_to(y=self.doc.max_scroll_y if end else 0, animate=False)

    return Viewer()


def view(paths):
    viewer_app(paths).run()
