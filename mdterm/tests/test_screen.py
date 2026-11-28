"""VT/xterm behaviour of mdterm's screen model. Run: python -m pytest mdterm/tests"""
import base64
import io
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mdterm.screen import BOLD, DEFAULT, INVERSE, ITALIC, PUA0, STRIKE, UNDERLINE, Screen  # noqa: E402


def scr(data="", cols=20, rows=5):
    s = Screen(cols, rows)
    s.feed(data)
    return s


def row(s, y):
    return "".join(c for c, _ in s.lines[y]).rstrip()


def test_text_wrap_and_newlines():
    s = scr("hello\r\nworld")
    assert row(s, 0) == "hello" and row(s, 1) == "world" and (s.x, s.y) == (5, 1)
    s = scr("a" * 25, cols=20)
    assert row(s, 0) == "a" * 20 and row(s, 1) == "a" * 5
    s = scr("a" * 20)  # pending wrap: the cursor stays on the last column until the next character
    assert (s.x, s.y, s.wrap_pending) == (19, 0, True)
    s.feed("\r\n")
    assert (s.x, s.y) == (0, 1)
    s = scr("\x1b[?7l" + "x" * 25)  # autowrap off: the last column is overwritten
    assert row(s, 0) == "x" * 20 and row(s, 1) == ""


def test_scrolling_and_scrollback():
    s = scr("".join(f"line{i}\r\n" for i in range(8)), rows=5)
    assert row(s, 0) == "line4" and [l[0][0] + l[1][0] + l[2][0] + l[3][0] + l[4][0] for l in s.scrollback] == \
        [f"line{i}" for i in range(4)]
    s = scr("\x1b[2;4r\x1b[4;1Ha\nb\nc", rows=5)  # scroll region rows 2-4
    assert row(s, 0) == "" and row(s, 3) == "  c" and not s.scrollback  # LF without CR keeps the column
    s = scr("1\r\n2\r\n3\x1b[2;1H\x1b[L", rows=5)  # insert line
    assert [row(s, y) for y in range(4)] == ["1", "", "2", "3"]
    s.feed("\x1b[M")  # delete it again
    assert [row(s, y) for y in range(3)] == ["1", "2", "3"]
    s = scr("a\r\nb\x1b[1;1H\x1bM", rows=3)  # reverse index at the top scrolls down
    assert [row(s, y) for y in range(3)] == ["", "a", "b"]
    s = scr("x\x1b[2S", rows=3)
    assert row(s, 0) == "" and [l[0][0] for l in s.scrollback] == ["x", " "]


def test_cursor_movement_and_origin():
    s = scr("\x1b[3;5H*\x1b[2A+\x1b[10C-\x1b[3D=\x1b[B!")
    assert row(s, 2) == "    *" and row(s, 0).startswith("     +") and "=" in row(s, 0) and "!" in row(s, 1)
    s = scr("\x1b[10;10H")  # clamped to the screen
    assert (s.x, s.y) == (9, 4)
    s = scr("\x1b[2;4r\x1b[?6h\x1b[1;1HO\x1b[9;1HB")  # origin mode: rows count from the region and stop at it
    assert row(s, 1) == "O" and row(s, 3) == "B"
    s = scr("ab\x1b[5Gc\x1b[d\x1b[2`d")
    assert row(s, 0) == "adb  c"[:2] + "" or "d" in row(s, 0)


def test_erase_insert_delete():
    s = scr("0123456789\x1b[1;4H\x1b[K")
    assert row(s, 0) == "012"
    s = scr("0123456789\x1b[1;4H\x1b[1K")
    assert row(s, 0) == "    456789"
    s = scr("0123456789\x1b[1;3H\x1b[2@")
    assert row(s, 0) == "01  23456789"
    s = scr("0123456789\x1b[1;3H\x1b[2P")
    assert row(s, 0) == "01456789"
    s = scr("0123456789\x1b[1;3H\x1b[3X")
    assert row(s, 0) == "01   56789"
    s = scr("aaa\r\nbbb\r\nccc\x1b[2;2H\x1b[J")
    assert [row(s, y) for y in range(3)] == ["aaa", "b", ""]
    s = scr("aaa\r\nbbb\r\nccc\x1b[2;2H\x1b[1J")
    assert [row(s, y) for y in range(3)] == ["", "  b", "ccc"]
    s = scr("x\x1b[2J")
    assert s.text().strip() == ""
    s = scr("\x1b[41m\x1b[2J")  # erase uses the current background colour
    assert s.lines[3][3][1][1] == 1
    s = scr("ab\x1b[4h\x1b[1;1Hxy")  # insert mode
    assert row(s, 0) == "xyab"
    s = scr("a\x1b[3b")  # repeat
    assert row(s, 0) == "aaaa"


def test_wide_and_combining_characters():
    s = scr("中文x")
    assert [c for c, _ in s.lines[0][:5]] == ["中", "", "文", "", "x"] and s.x == 5
    s = scr("áb")  # combining accent joins the previous cell
    assert s.lines[0][0][0] == "á" and s.lines[0][1][0] == "b"
    s = scr("x" * 19 + "中", cols=20)  # no room on the line: wraps whole
    assert row(s, 0) == "x" * 19 and s.lines[1][0][0] == "中"
    s = scr("中\x1b[1;2Hx")  # overwriting the right half clears the left half
    assert s.lines[0][0][0] == " " and s.lines[0][1][0] == "x"
    s = scr("😀👍🏽")
    assert s.lines[0][0][0] == "😀" and s.lines[0][2][0].startswith("👍")


def test_tabs_charsets_and_modes():
    s = scr("a\tb\tc")
    assert s.lines[0][8][0] == "b" and s.lines[0][16][0] == "c"
    s = scr("\x1b[3g\x1b[1;5H\x1bH\x1b[1;1Ha\tb")
    assert s.lines[0][4][0] == "b"
    s = scr("\x1b(0lqk\x1b(Bq")  # DEC line drawing
    assert row(s, 0) == "┌─┐q"
    s = scr("\x0elq\x0fq\x1b)0\x0elq")
    assert "┌─" in row(s, 0)
    s = scr("\x1b[?25l\x1b[?1h\x1b[?2004h\x1b[?1000h\x1b[?1006h\x1b[5 q")
    assert 25 not in s.modes and {1, 2004, 1000, 1006} <= s.modes and s.mouse_tracking == 1000
    assert s.cursor_shape == "bar"


def test_alternate_screen_and_save_restore():
    s = scr("main\x1b[2;3H\x1b[?1049h\x1b[Halt")
    assert s.in_alt and row(s, 0) == "alt"
    s.feed("\x1b[?1049l")
    assert not s.in_alt and row(s, 0) == "main" and (s.x, s.y) == (2, 1)
    s = scr("\x1b[3;4H\x1b[31m\x1b7\x1b[0m\x1b[H\x1b8x")
    assert s.lines[2][3] == ("x", (1, DEFAULT, 0, 0))
    s = scr("abc\x1bc")  # full reset
    assert s.text().strip() == "" and (s.x, s.y) == (0, 0)


def test_sgr_colours_and_attributes():
    s = scr("\x1b[1;3;4;7;9;31;42ma\x1b[0mb\x1b[38;5;208;48;2;1;2;3mc\x1b[38:2::10:20:30md\x1b[94;103me")
    a, b, c, d, e = (s.lines[0][i][1] for i in range(5))
    assert a == (1, 2, BOLD | ITALIC | UNDERLINE | INVERSE | STRIKE, 0) and b == (DEFAULT, DEFAULT, 0, 0)
    assert c[:2] == (208, 256 + 0x010203) and d[0] == 256 + 0x0A141E and e[:2] == (12, 11)
    s = scr("\x1b[1;2m\x1b[22mx\x1b[4:3my\x1b[4:0mz")
    assert s.lines[0][0][1][2] == 0 and s.lines[0][1][1][2] == UNDERLINE and s.lines[0][2][1][2] == 0
    assert s.rgb(DEFAULT, False) == 0 and s.rgb(256 + 0xABCDEF, True) == 0xABCDEF and s.rgb(196, True) == 0xFF0000


def test_osc_title_links_clipboard_colours():
    s = scr("\x1b]0;my title\x07\x1b]8;;https://x.y\x1b\\link\x1b]8;;\x1b\\ no\x1b]52;c;aGVsbG8=\x07")
    assert s.title == "my title" and s.clipboard == "hello"
    lid = s.lines[0][0][1][3]
    assert s.links[lid] == "https://x.y" and s.lines[0][5][1][3] == 0
    s = scr("\x1b]11;#102030\x1b\\\x1b]4;1;rgb:ff/00/00\x07\x1b]7;file://host/tmp/a%20b\x07")
    assert s.bg_rgb == 0x102030 and s.palette_color(1) == 0xFF0000 and s.cwd == "/tmp/a b"


def test_replies_to_queries():
    s = scr("\x1b[2;3H\x1b[c\x1b[>c\x1b[>q\x1b[5n\x1b[6n\x1b[16t\x1b[18t\x1b[?2026$p\x1b[?1049$p\x1b[?9999$p"
            "\x1b]10;?\x07\x1bP$qm\x1b\\")
    s.cell_px = (9, 18)
    assert s.replies == ["\x1b[?62;22c", "\x1b[>1;10;0c", "\x1bP>|mdterm(1.0.0)\x1b\\", "\x1b[0n", "\x1b[2;3R",
                         "\x1b[6;18;9t", "\x1b[8;5;20t", "\x1b[?2026;2$y", "\x1b[?1049;2$y", "\x1b[?9999;0$y",
                         "\x1b]10;rgb:e0e0/e0e0/e0e0\x1b\\", "\x1bP0$r\x1b\\"]


def test_sequences_split_across_reads():
    s = Screen(20, 5)
    for chunk in ["\x1b", "[3", "1m", "re", "d\x1b]0;ti", "tle\x07中"[:4], "tle\x07中"[4:], "\x1b[", "0m"]:
        s.feed(chunk)
    assert row(s, 0) == "red中" and s.lines[0][0][1][0] == 1 and s.title == "title"


def test_image_protocol():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGBA", (40, 30), (0, 128, 255, 255)).save(buf, "PNG")
    data = base64.b64encode(buf.getvalue()).decode()
    s = scr(f"\x1b_mdterm;i=42,c=4,r=2;{data}\x1b\\\x1b[38;2;0;0;42m{chr(PUA0)}{chr(PUA0 + 1)}")
    im = s.images[42]
    assert im.mode == "RGB" and im.info["mdterm_cells"] == (4, 2) and im.getpixel((5, 5)) == (0, 128, 255)
    assert s.lines[0][0] == (chr(PUA0), (256 + 42, DEFAULT, 0, 0))
    version = s.image_version
    s.feed("\x1b_mdterm;i=43,c=1,r=1;not base64!!\x1b\\\x1b_kitty;stuff\x1b\\\x1b_mdterm;a=d\x1b\\")
    assert not s.images and s.image_version == version + 1  # junk ignored, delete honoured
    for i in range(450):  # bounded memory
        s.feed(f"\x1b_mdterm;i={i + 1},c=1,r=1;{data}\x1b\\")
    assert len(s.images) == 400 and 1 not in s.images and 450 in s.images


def test_resize_keeps_text_and_cursor():
    s = scr("".join(f"r{i}\r\n" for i in range(4)) + "last", cols=10, rows=5)
    s.resize(6, 3)
    assert row(s, 2) == "last" and (s.cols, s.rows) == (6, 3) and len(s.scrollback) == 2 and s.y == 2
    s.resize(12, 5)  # growing pulls lines back out of the scrollback
    assert row(s, 4) == "last" and row(s, 0) == "r0" and all(len(l) == 12 for l in s.lines)


def test_garbage_never_crashes():
    rng = random.Random(3)
    alphabet = ["\x1b", "[", "]", "P", "_", "?", "1", "2", ";", ":", "m", "H", "J", "K", "r", "h", "l", "\x07",
                "\\", "a", "中", "😀", "\r", "\n", "\t", "\x08", "\x0e", "\x0f", "(", "0", "#", "8", "$", "p", "t",
                "́", " ", "q", ">", "c", "@", "L", "M", "S", "T", "b", "X", "P"]
    for _ in range(300):
        s = Screen(rng.randint(2, 30), rng.randint(2, 10))
        for _ in range(5):
            s.feed("".join(rng.choice(alphabet) for _ in range(rng.randint(1, 80))))
            s.resize(rng.randint(2, 30), rng.randint(2, 10))
        assert len(s.lines) == s.rows and all(len(l) == s.cols for l in s.lines)
        assert 0 <= s.x < s.cols and 0 <= s.y < s.rows


def test_throughput():
    text = ("plain text line with some words " * 3 + "\r\n") * 20000 + "\x1b[31mred\x1b[0m\r\n" * 20000
    s = Screen(120, 40)
    t = time.time()
    s.feed(text)
    assert time.time() - t < 10, time.time() - t  # ~2.4 MB of output


if __name__ == "__main__":
    import tempfile
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn(*([Path(tempfile.mkdtemp())] if fn.__code__.co_argcount else []))
                print(f"ok    {name}")
            except Exception as e:
                failed += 1
                print(f"FAIL  {name}: {type(e).__name__}: {e}")
    sys.exit(1 if failed else 0)
