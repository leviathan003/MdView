"""mdview's image engine: every encoder decodes back to the picture, detection picks the right engine for each
terminal, the page stays black, and the viewer places pictures. Run: python -m pytest tests"""
import asyncio
import base64
import io
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "mdterm")]

from PIL import Image  # noqa: E402
from rich.console import Console  # noqa: E402

from mdterm.screen import PUA0, Screen  # noqa: E402
from mdview import graphics, overlay  # noqa: E402
from mdview.render import BG, print_blocks, render  # noqa: E402
from mdview.viewer import viewer_app  # noqa: E402

BLACK = "48;2;0;0;0"


def fixed_cells(cw=10, ch=20):
    graphics.reset()
    graphics._state["cell"] = (cw, ch)


def picture(w=160, h=90):
    im = Image.new("RGBA", (w, h), (255, 0, 0, 255))
    im.paste((0, 0, 255, 255), (w // 2, 0, w, h))
    im.paste((0, 0, 0, 0), (0, 0, 10, 10))  # transparent corner
    return im


# ── encoders ───────────────────────────────────────────────────────────────
def test_mdterm_protocol_round_trips_through_mdterm():
    fixed_cells(9, 18)
    im = picture()
    iid = graphics.image_id(im, 12, 4)
    seq = graphics.transmit(im, 12, 4, iid)
    assert re.fullmatch(rf"\x1b_mdterm;i={iid},c=12,r=4;[A-Za-z0-9+/=]+\x1b\\", seq)
    s = Screen(40, 10)
    s.cell_px = (9, 18)
    s.feed(seq)
    got = s.images[iid]
    assert got.size == (108, 72) and got.info["mdterm_cells"] == (12, 4)
    assert got.getpixel((2, 2)) == (0, 0, 0) and got.getpixel((40, 40)) == (255, 0, 0) and got.getpixel((100, 40)) == (0, 0, 255)
    assert graphics.image_id(im, 12, 4) == iid and graphics.image_id(im, 11, 4) != iid
    other = picture()
    other.putpixel((150, 80), (1, 2, 3, 255))  # differs only far from the top: still a different id
    assert graphics.image_id(other, 12, 4) != iid
    rows = graphics.placeholder_rows(0x123456, 5, 3, BG.bgcolor)
    assert [ord(c) - PUA0 for c in rows[2][0].text] == [2 * 256 + x for x in range(5)]
    assert rows[2][0].style.color.triplet == (0x12, 0x34, 0x56)


def decode_sixel(seq):
    """Minimal sixel decoder: returns (width, height, {(x, y): (r, g, b)})."""
    head = re.match(r'\x1bP[\d;]*q"1;1;(\d+);(\d+)', seq)
    assert head and seq.endswith("\x1b\\"), seq[:40]
    w, h = int(head[1]), int(head[2])
    body, i, x, band, color, pal, out = seq[head.end():-2], 0, 0, 0, None, {}, {}
    while i < len(body):
        ch = body[i]
        if ch == "#":
            m = re.match(r"#(\d+)(?:;2;(\d+);(\d+);(\d+))?", body[i:])
            color = int(m[1])
            if m[2] is not None:
                pal[color] = tuple(round(int(v) * 255 / 100) for v in m.groups()[1:])
            i += len(m[0])
            continue
        count = 1
        if ch == "!":
            m = re.match(r"!(\d+)", body[i:])
            count, i = int(m[1]), i + len(m[0])
            ch = body[i]
        if ch == "$":
            x = 0
        elif ch == "-":
            x, band = 0, band + 1
        else:
            bits = ord(ch) - 63
            for _ in range(count):
                for k in range(6):
                    if bits >> k & 1 and band * 6 + k < h:
                        assert (x, band * 6 + k) not in out, "pixel painted twice"
                        out[x, band * 6 + k] = pal[color]
                x += 1
        i += 1
    return w, h, out


def test_sixel_round_trip():
    fixed_cells(8, 16)
    im = picture()
    w, h, pixels = decode_sixel(graphics.sixel(im, 12, 4))
    assert (w, h) == (96, 64) and len(pixels) == w * h  # every pixel painted exactly once
    ref = graphics.scaled(im, 12, 4).quantize(colors=255, method=0, dither=1).convert("RGB")
    worst = max(max(abs(a - b) for a, b in zip(pixels[x, y], ref.getpixel((x, y)))) for x in range(w) for y in range(h))
    assert worst <= 3  # only the 0-100 % palette rounding differs
    assert pixels[2, 2] == (0, 0, 0)  # transparency sits on the black page


def test_sixel_strips_stay_inside_xterms_limits():
    fixed_cells(9, 18)
    graphics._state["caps"] = {"registers": 16, "sixel_px": (400, 400)}
    strips = graphics.sixel_strips(picture(1916, 1196), 120, 40)
    assert len(strips) == 40 * 3 and {c for _, c, _ in strips} == {0, 44, 88}  # 44 columns of 9 px fit in 400 px
    for r, c, seq in strips:
        w, h, pixels = decode_sixel(seq)
        assert len(seq) < 600_000 and (w, h) == (min(44, 120 - c) * 9, 18) and h <= 400, (r, c)
        assert len(set(pixels.values())) <= 16
    left, right = decode_sixel(strips[3][2])[2], decode_sixel(strips[5][2])[2]  # row 1: red half, blue half
    assert max(left.values())[0] > 200 and max(right.values(), key=lambda p: p[2])[2] > 200
    buf = io.StringIO()
    Console(file=buf, width=130, force_terminal=True).print(graphics.Picture(picture(), 12, 3, "sixel", BG), soft_wrap=True)
    moves = re.findall(r"\x1b7((?:\x1b\[\d+[BC])*)\x1bP", buf.getvalue())
    assert moves == ["", "\x1b[1B", "\x1b[2B"]  # each strip drawn at its own row
    graphics.reset()


def kitty_parts(seq):
    chunks = re.findall(r"\x1b_G([^;]*);([^\x1b]*)\x1b\\", seq)
    assert chunks and seq == "".join(f"\x1b_G{k};{v}\x1b\\" for k, v in chunks)
    first = dict(kv.split("=") for kv in chunks[0][0].split(","))
    flags = [dict(kv.split("=") for kv in c[0].split(","))["m"] for c in chunks]
    assert flags[-1] == "0" and set(flags[:-1]) <= {"1"}
    return first, Image.open(io.BytesIO(base64.b64decode("".join(c[1] for c in chunks))))


def test_kitty_direct_virtual_and_placeholders():
    fixed_cells(9, 18)
    first, png = kitty_parts(graphics.kitty(picture(400, 300), 30, 12))
    assert (first["a"], first["f"], first["C"], first["c"], first["r"]) == ("T", "100", "1", "30", "12")
    assert png.size == (270, 216) and png.mode == "RGB"
    first, png = kitty_parts(graphics.kitty_virtual(picture(400, 300), 30, 12, 0x0A0B0C))
    assert first["U"] == "1" and first["i"] == str(0x0A0B0C)
    noise = Image.frombytes("RGB", (300, 200), os.urandom(300 * 200 * 3))
    assert graphics.kitty(noise, 30, 10).count("\x1b_G") > 2  # split into 4096-byte chunks
    rows = graphics.kitty_rows(0x0A0B0C, 3, 2)
    text = rows[1][0].text
    assert text == "".join(f"\U0010EEEE{chr(graphics.KITTY_MARKS[1])}{chr(graphics.KITTY_MARKS[x])}" for x in range(3))
    from rich.cells import cell_len
    assert cell_len(text) == 3 and rows[1][0].style.color.triplet == (0x0A, 0x0B, 0x0C)
    assert len(graphics.KITTY_MARKS) == 297 and graphics.KITTY_MARKS[:3] == [0x305, 0x30D, 0x30E]


def test_iterm_protocol():
    fixed_cells(9, 18)
    seq = graphics.iterm(picture(), 20, 6)
    m = re.fullmatch(r"\x1b\]1337;File=inline=1;size=(\d+);width=20;height=6;preserveAspectRatio=0:([A-Za-z0-9+/=]+)\x07", seq)
    data = base64.b64decode(m[2])
    assert int(m[1]) == len(data) and Image.open(io.BytesIO(data)).size == (180, 108)  # 20×6 cells of 9×18


def test_picture_reserves_black_rows_and_restores_cursor():
    fixed_cells()
    for engine in ("kitty", "iterm", "sixel"):
        buf = io.StringIO()
        con = Console(file=buf, width=50, force_terminal=True, color_system="truecolor")
        con.print(graphics.Picture(picture(), 12, 3, engine, BG), soft_wrap=True)
        reserve, _, rest = buf.getvalue().partition("\x1b[?25l\x1b[3A\r\x1b7")
        assert reserve.count("\n") == 3 and reserve.count(" " * 50) == 3 and reserve.count(BLACK) == 3, engine
        assert rest.endswith("\x1b8\x1b[3B\r\x1b[?25h") and {"kitty": "\x1b_G", "iterm": "\x1b]1337", "sixel": "\x1bP"}[engine] in rest


def readme(tmp):
    picture(1916, 1196).save(tmp / "shot.png")
    picture(120, 120).save(tmp / "logo.png")
    (tmp / "README.md").write_text("# Project\n\n![Main page](shot.png)\n\nText between.\n\n![logo](logo.png)\n\nEnd.\n",
                                   encoding="utf-8")
    return tmp / "README.md"


def visible(line):
    return re.sub(r"\x1b\[\??[\d;]*[A-Za-z]|\x1b[78]|\r|\x1b\]8;[^\x1b]*\x1b\\|\x1b_[^\x1b]*\x1b\\|\x1b\][^\x07]*\x07|"
                  r"\x1bP[^\x1b]*\x1b\\", "", line)


def test_print_every_engine_keeps_the_page_black(tmp_path):
    fixed_cells()
    blocks = render(readme(tmp_path).read_text(), 80, tmp_path)[0]
    assert [b[0] for b in blocks].count("img") == 2
    marks = {"mdterm": "\x1b_mdterm", "kitty": "\x1b_G", "iterm": "\x1b]1337", "sixel": "\x1bP0;1;0q"}
    for engine in graphics.ENGINES:
        buf = io.StringIO()
        print_blocks(blocks, Console(file=buf, width=80, force_terminal=True, color_system="truecolor"), engine=engine)
        out = buf.getvalue()
        assert "🖼 Main page" in out and "Text between." in out, engine
        for line in out.split("\n")[:-1]:  # every row is a full-width row on the black page
            assert len(visible(line)) == 80 and BLACK in line, (engine, visible(line)[:40])
        assert (marks.get(engine, "\x00") in out) == (engine in marks), engine
        has_sextants = any(0x1FB00 <= ord(c) <= 0x1FB3B for c in out)
        assert has_sextants == (engine in ("sextants", "overlay")) or (engine == "overlay" and "▀" in out), engine


def test_sextant_glyphs_and_colours():
    import unicodedata
    from mdview.media import sextant_char, sextants
    assert [sextant_char(m) for m in (0, 63, 21, 42)] == [" ", "█", "▌", "▐"]
    for m in range(1, 63):
        if m not in (21, 42):
            cells = "".join(str(i + 1) for i in range(6) if m >> i & 1)
            assert unicodedata.name(sextant_char(m)) == f"BLOCK SEXTANT-{cells}", m
    edge = Image.new("RGB", (20, 30), (0, 0, 0))
    edge.paste((255, 255, 255), (10, 0, 20, 30))
    cell = sextants(edge, 1, 1)[0]
    fg, bg = cell.spans[0].style.color.triplet, cell.spans[0].style.bgcolor.triplet
    assert cell.plain == "▐" and min(fg) > 200 and max(bg) < 55


# ── detection against fake terminals ───────────────────────────────────────
PROBE = ("import json, sys; sys.path.insert(0, %r); from mdview import graphics; "
         "print(json.dumps(graphics.detect()))")
HINTS = ("TERM_PROGRAM", "TMUX", "MDVIEW_GRAPHICS", "VTE_VERSION", "KITTY_WINDOW_ID", "WT_SESSION", "ALACRITTY_WINDOW_ID",
         "DISPLAY", "WAYLAND_DISPLAY", "XDG_SESSION_TYPE", "SSH_CONNECTION")


def fake_terminal(reply, env_extra=(), timeout=20, probe=PROBE):
    """Run the probe in a pseudo-terminal, answering its DA1 query with `reply`. Returns its output."""
    import pty
    import select
    env = {k: v for k, v in os.environ.items() if k not in HINTS}
    env.update({"TERM": "xterm-256color", "PYTHONPATH": str(ROOT)}, **dict(env_extra))
    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe(sys.executable, [sys.executable, "-c", probe % str(ROOT)], env)
    out, answered, start = b"", False, time.time()
    while time.time() - start < timeout:
        if select.select([fd], [], [], 0.1)[0]:
            try:
                chunk = os.read(fd, 1 << 16)
            except OSError:
                chunk = b""
            if not chunk:
                break
            out += chunk
            if not answered and b"\x1b[c" in out and reply is not None:
                os.write(fd, reply.encode())
                answered = True
    os.waitpid(pid, 0)
    return out.decode(errors="replace")


def detected(out):
    return json.loads(re.findall(r'"[a-z]+"', out)[-1])


def test_detection_picks_the_best_engine_for_each_terminal():
    if sys.platform == "win32":
        return
    x11 = {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"}
    have_x11 = overlay.available.__code__ and __import__("ctypes.util").util.find_library("X11") is not None
    cases = [
        ("mdterm", "\x1bP>|mdterm(1.0.0)\x1b\\\x1b[?62;22c", {"TERM_PROGRAM": "mdterm"}, "mdterm"),
        ("kitty", "\x1b_Gi=31;OK\x1b\\\x1bP>|kitty(0.32.2)\x1b\\\x1b[?62;22c", {"TERM": "xterm-kitty"}, "kitty"),
        ("Ghostty", "\x1b_Gi=31;OK\x1b\\\x1b[?62;22c", {"TERM_PROGRAM": "ghostty"}, "kitty"),
        ("WezTerm", "\x1b_Gi=31;OK\x1b\\\x1b[?62;4;22c", {"TERM_PROGRAM": "WezTerm"}, "iterm"),
        ("iTerm2", "\x1bP>|iTerm2 3.5.0\x1b\\\x1b[?62;4c", {}, "iterm"),
        ("foot", "\x1bP>|foot(1.16.2)\x1b\\\x1b[?62;4;22c", {"TERM": "foot"}, "sixel"),
        ("xterm -ti vt340", "\x1b[?63;1;2;4;6;9;15;16;22;28c", x11, "sixel"),
        ("GNOME Terminal, X11", "\x1b[4;540;800t\x1b[8;30;100t\x1b[?65;1;9c", {"VTE_VERSION": "7600", **x11},
         "overlay" if have_x11 else "sextants"),
        ("GNOME Terminal, Wayland", "\x1b[?65;1;9c", {"VTE_VERSION": "7600", "XDG_SESSION_TYPE": "wayland",
                                                      "WAYLAND_DISPLAY": "wayland-0"}, "sextants"),
        ("GNOME Terminal over ssh", "\x1b[?65;1;9c", {"VTE_VERSION": "7600", "SSH_CONNECTION": "a b c d", **x11}, "sextants"),
        ("leaked TERM_PROGRAM=mdterm in xterm", "\x1b[?65;1;9c", {"TERM_PROGRAM": "mdterm"}, "blocks"),
        ("tmux", "\x1b[?62;4c", {"TMUX": "/tmp/t", "TERM_PROGRAM": "WezTerm"}, "sextants"),
        ("Linux console style", "\x1b[?6c", {}, "blocks"),
    ]
    for name, reply, env, want in cases:
        assert detected(fake_terminal(reply, env.items())) == want, name
    start = time.time()
    assert detected(fake_terminal(None)) == "blocks" and time.time() - start < 15  # silent terminal: 1 s timeout
    out = fake_terminal(None, {"MDVIEW_GRAPHICS": "kitty"}.items())
    assert detected(out) == "kitty" and "\x1b[c" not in out  # override: no query at all


def test_sixel_limits_come_from_the_terminal():
    if sys.platform == "win32":
        return
    probe = PROBE.replace("graphics.detect()", "graphics.capabilities()")
    out = fake_terminal("\x1b[?1;0;16S\x1b[?2;0;800;480S\x1b[?63;1;2;4;6;9;15;16;22;28c", probe=probe)
    caps = json.loads(out[out.rindex("{"):out.rindex("}") + 1])
    assert caps["registers"] == 16 and caps["sixel_px"] == [800, 480] and caps["sixel"]
    out = fake_terminal("\x1b[?62;4c", probe=probe)  # no XTSMGRAPHICS answer: xterm's defaults
    caps = json.loads(out[out.rindex("{"):out.rindex("}") + 1])
    assert caps["registers"] == 256 and caps["sixel_px"] == [1000, 1000]


def test_overlay_marker_search():
    w, h, stride = 40, 30, 40 * 4
    data = bytearray(b"\x10\x10\x10\x00" * w * h)
    for y in range(5, 9):
        for x in range(7, 15):
            data[y * stride + x * 4:y * stride + x * 4 + 3] = bytes((255, 0, 255))  # magenta in BGRX
    assert overlay.find_block(bytes(data), w, h, stride, overlay.MARK_A) == (7, 5, 14, 8)
    assert overlay.find_block(bytes(data), w, h, stride, overlay.MARK_B) is None
    # 24-bit window (xterm): padding byte 0, so magenta FF 00 FF 00 FF 00 also matches between pixels
    data = bytearray(b"\x00\x00\x00\x00" * w * h)
    for y in range(3, 6):
        for x in range(4, 20):
            data[y * stride + x * 4:y * stride + x * 4 + 4] = bytes((255, 0, 255, 0))
    assert overlay.find_block(bytes(data), w, h, stride, overlay.MARK_A) == (4, 3, 19, 5)


# ── the viewer ─────────────────────────────────────────────────────────────
def sections(tmp):
    doc = tmp / "s.md"
    doc.write_text("# Title\n\n" + "".join(f"## Part {i}\n\n" + "text\n\n" * 25 for i in range(1, 6)), encoding="utf-8")
    return doc


def test_viewer_quits_on_ctrl_c_q_escape_and_ctrl_q(tmp_path):
    doc = sections(tmp_path)

    async def still_running_after(keys):
        app = viewer_app([doc])
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.press(*keys)
            await pilot.pause()
            return app.is_running

    for keys in (["ctrl+c"], ["q"], ["escape"], ["ctrl+q"]):
        assert not asyncio.run(still_running_after(keys)), keys
    assert asyncio.run(still_running_after(["j"]))


def test_viewer_section_jumps(tmp_path):
    doc = sections(tmp_path)

    async def drive():
        app = viewer_app([doc])
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.pause()
            ys = {h[2]: h[0] for h in app.heads}
            clamp = lambda y: min(y, app.doc.max_scroll_y)
            for keys, part in ((["right_square_bracket"], "Part 1"), (["right_square_bracket"] * 2, "Part 3"),
                               (["left_square_bracket"], "Part 2"), (["4"], "Part 4"), (["9"], "Part 4")):
                await pilot.press(*keys)
                await pilot.pause()
                assert app.doc.scroll_y == clamp(ys[part]), (keys, part)
            await pilot.press("g")
            await pilot.pause()
            assert app.doc.scroll_y == 0

    asyncio.run(drive())


def drive_engine(tmp_path, engine, size=(100, 40), scroll=None):
    doc = readme(tmp_path)
    graphics.reset()
    graphics._state.update(engine=engine, cell=(10, 20))
    written = []

    async def drive():
        app = viewer_app([doc])
        async with app.run_test(size=size) as pilot:
            app.write = written.append  # what would go to the terminal
            await pilot.pause()
            await app.load(app.paths)  # again, now that writes are captured
            for _ in range(4):
                await pilot.pause(0.05)
            first = list(written)
            if scroll is not None:
                written.clear()
                app.doc.scroll_to(y=scroll, animate=False)
                for _ in range(4):
                    await pilot.pause(0.05)
            firsts = [w.lines[0][0].text[:1] for w in app.doc.children if hasattr(w, "lines") and w.lines]
            return firsts, first, list(written)

    try:
        return asyncio.run(drive())
    finally:
        graphics.reset()


def test_viewer_placeholder_engines(tmp_path):
    for engine, mark in (("mdterm", "\x1b_mdterm;"), ("kitty", "\x1b_Ga=T,U=1")):
        firsts, first, _ = drive_engine(tmp_path, engine)
        assert sum(c in (chr(PUA0), "\U0010EEEE") for c in firsts) == 2, (engine, firsts)
        assert sum(mark in w for w in first) == 2, engine  # each picture sent once


def test_viewer_positioned_engines_follow_scrolling(tmp_path):
    for engine, mark in (("sixel", "\x1bP0;1;0q"), ("iterm", "\x1b]1337;File=inline=1")):
        _, first, after = drive_engine(tmp_path, engine, size=(100, 20), scroll=3)
        drawn = "".join(first)
        rows = [int(m[0]) for m in re.findall(rf"\x1b7\x1b\[(\d+);(\d+)H{re.escape(mark)}", drawn)]
        assert rows, engine
        moved = [int(m[0]) for m in re.findall(rf"\x1b7\x1b\[(\d+);(\d+)H{re.escape(mark)}", "".join(after))]
        assert moved and min(moved) == max(1, min(rows) - 3), (engine, rows, moved)  # redrawn higher after scrolling


def test_viewer_overlay_follows_every_scroll_step(tmp_path):
    """The X11 overlay moves with each frame while scrolling (not once scrolling stops), and moving a
    picture hands over the same uploaded image with a new crop box instead of new pixels."""
    doc = readme(tmp_path)

    class FakeOverlay:
        cell = (10.0, 20.0)

        def __init__(self):
            self.windows, self.calls = {}, []

        def show(self, key, im, x, y, box=None):
            self.windows[key] = im
            self.calls.append((key, id(im), x, y, box))

        hide = set_hidden = close = lambda self, *a: None

    fake = FakeOverlay()
    real = overlay.open_overlay
    overlay.open_overlay = lambda: fake
    graphics.reset()
    graphics._state.update(engine="overlay", cell=(10, 20))

    async def drive():
        app = viewer_app([doc])
        async with app.run_test(size=(100, 20)) as pilot:
            await app.load(app.paths)
            for _ in range(4):
                await pilot.pause(0.05)
            key = fake.calls[-1][0]
            ys = []
            for _ in range(5):  # faster than any debounce: each step must still move the picture
                fake.calls.clear()
                app.doc.scroll_to(y=app.doc.scroll_y + 1, animate=False)
                await pilot.pause(0.005)
                await pilot.pause(0.005)
                moves = [c for c in fake.calls if c[0] == key]
                assert moves, "overlay did not move during scrolling"
                ys.append(moves[-1])
            assert len({c[1] for c in ys}) == 1  # one image object: uploaded once
            tops = [y - box[1] for _, _, _, y, box in ys]  # picture's top edge on screen, cropped part included
            assert [a - b for a, b in zip(tops, tops[1:])] == [20] * 4, ys  # up one 20 px row per step

    try:
        asyncio.run(drive())
    finally:
        overlay.open_overlay = real
        graphics.reset()



def test_viewer_redraws_picture_rows_that_textual_paints_over(tmp_path):
    doc = readme(tmp_path)
    graphics.reset()
    graphics._state.update(engine="sixel", cell=(10, 20))
    written = []

    async def drive():
        app = viewer_app([doc])
        async with app.run_test(size=(100, 30)) as pilot:
            app.write = written.append
            await app.load(app.paths)
            for _ in range(4):
                await pilot.pause(0.05)
            rows = sorted(app.placed)
            assert rows, "picture placed"
            row, right = rows[2], app.placed[rows[2]]
            text_row = min(set(range(28)) - set(rows))
            for frame, redrawn in ((f"\x1b[{row + 1};1H\x1b[0m    ", [row]),  # Textual repainted a picture row
                                   (f"\x1b[{text_row + 1};1Hhello", []),        # a text row
                                   (f"\x1b[{row + 1};{right + 1}H▐", []),        # the scrollbar, right of it
                                   (f"\x1b7\x1b[{row + 1};1H\x1bP0;1;0q\x1b\\\x1b8", [])):  # our own sixel
                written.clear()
                app.painted(frame)
                await pilot.pause(0.1)
                got = sorted({int(m) - 1 for m in re.findall(r"\x1b7\x1b\[(\d+);\d+H\x1bP", "".join(written))})
                assert got == redrawn, (frame, got)

    try:
        asyncio.run(drive())
    finally:
        graphics.reset()


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            args = [Path(tempfile.mkdtemp(prefix="mdview-"))] if fn.__code__.co_argcount else []
            try:
                fn(*args)
                print(f"ok    {name}")
            except Exception as e:
                failed += 1
                print(f"FAIL  {name}: {type(e).__name__}: {e}")
    sys.exit(1 if failed else 0)
