"""mdterm end to end: real programs in a headless window (SDL dummy driver), checked on screen and in pixels.
Run: python -m pytest mdterm/tests"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["PYTHONPATH"] = os.pathsep.join([str(ROOT), str(HERE)] + [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p])

import pygame  # noqa: E402
from PIL import Image  # noqa: E402

from mdterm.screen import PUA0  # noqa: E402
from mdterm.window import PAD, Terminal  # noqa: E402

PY = sys.executable


def run(term, seconds, until=None):
    end = time.time() + seconds
    while term.alive and time.time() < end:
        term.step(0.005)
        if until and until():
            return True
    return bool(until and until())


def finish(term, seconds=30):
    run(term, seconds)
    assert not term.alive, "program did not exit"
    term.draw(force=True)
    return term


def pixel(term, col, row, dx=None, dy=None):
    cw, ch = term.fonts.cw, term.fonts.ch
    return tuple(term.window.get_at((PAD + col * cw + (cw // 2 if dx is None else dx), PAD + row * ch + (ch // 2 if dy is None else dy))))[:3]


def key(term, k, mod=0, uni=""):
    term.handle(pygame.event.Event(pygame.KEYDOWN, key=k, mod=mod, unicode=uni, scancode=0))


def text_event(term, text):
    term.handle(pygame.event.Event(pygame.TEXTINPUT, text=text))


def test_text_colours_and_exit_code(tmp_path):
    term = finish(Terminal(["sh", "-c", r"printf 'plain \033[1;31mRED\033[0m \033[42m  \033[0m 中文 😀\n'; exit 3"], 40, 5,
                           headless=True))
    assert "plain RED    中文 😀" in term.screen.text() and term.exit_code == 3
    red = pixel(term, 6, 0, dx=None, dy=None)
    assert any(abs(a - b) < 60 for a, b in zip(red, (224, 108, 117))) or red[0] > 150  # the red text
    assert pixel(term, 10, 0) == (152, 195, 121)  # green background block


def doc_with_images(tmp, long=True):
    im = Image.new("RGB", (240, 120), (255, 0, 0))
    im.paste((0, 0, 255), (120, 0, 240, 120))  # left red, right blue
    im.save(tmp / "pic.png")
    Image.new("RGBA", (60, 60), (0, 255, 0, 0)).save(tmp / "clear.png")  # fully transparent
    (tmp / "doc.md").write_text("# Pictures\n\nContents: [Second](#second) · [Third](#third)\n\n![split](pic.png)\n\n"
                                "Between.\n\n![clear](clear.png)\n\n## Second\n\n"
                                + "line\n\n" * (40 if long else 1) + "## Third\n\nend\n", encoding="utf-8")
    return tmp / "doc.md"


def find_tile(term, tile=0):
    for y, line in enumerate(term.screen.lines):
        for x, (c, st) in enumerate(line):
            if c and ord(c[0]) == PUA0 + tile and st[0] >= 256:
                return x, y, st[0] - 256
    return None


def test_mdview_print_draws_real_pixels(tmp_path):
    doc = doc_with_images(tmp_path, long=False)
    term = finish(Terminal([PY, "-m", "mdview", "-p", str(doc)], 100, 60, cwd=tmp_path, headless=True))
    assert term.exit_code == 0 and len(term.screen.images) == 2, term.screen.text()[:500]
    x, y, iid = find_tile(term)
    cols, rows = term.screen.images[iid].info["mdterm_cells"]
    assert pixel(term, x + 1, y + 1) == (255, 0, 0) and pixel(term, x + cols - 2, y + rows - 2) == (0, 0, 255)
    assert "🖼 split" in term.screen.text() and "Between." in term.screen.text()
    cx, cy, cid = next((x, y, st[0] - 256) for y, line in enumerate(term.screen.lines) for x, (c, st) in enumerate(line)
                       if c and ord(c[0]) == PUA0 and st[0] - 256 != iid)
    assert pixel(term, cx, cy) == (0, 0, 0)  # transparent picture sits on the black page


def test_viewer_keys_mouse_and_ctrl_c(tmp_path):
    doc = doc_with_images(tmp_path)
    term = Terminal([PY, "-m", "mdview", str(doc)], 100, 30, cwd=tmp_path, headless=True)
    assert run(term, 15, lambda: term.screen.in_alt and "Pictures" in term.screen.text() and find_tile(term))
    assert term.screen.mouse_tracking  # Textual asked for the mouse
    x, y, iid = find_tile(term)
    term.draw(force=True)
    assert pixel(term, x + 1, y + 1) == (255, 0, 0)  # image inside the full-screen viewer
    rows = lambda: term.screen.text().splitlines()
    assert "▕" not in "".join(rows())  # no contents sidebar
    link_y = next(i for i, l in enumerate(rows()) if "Contents:" in l)
    link_x = rows()[link_y].index("Third")
    cw, ch = term.fonts.cw, term.fonts.ch
    pos = (PAD + link_x * cw + 2, PAD + link_y * ch + 2)
    for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):  # click [Third](#third) in the document's contents
        term.handle(pygame.event.Event(t, pos=pos, button=1))
    assert run(term, 5, lambda: any(l.strip() == "Third" for l in rows())), term.screen.text()[:400]
    term.send("g")  # back to the top, then "]" goes to the next heading
    run(term, 1)
    term.send("]")
    assert run(term, 5, lambda: "Second" in "".join(rows()[:2])), term.screen.text()[:400]
    term.send("\x03")
    assert run(term, 10, lambda: not term.alive) and term.exit_code == 0


def write_hook(tmp):
    src = (ROOT / "install.sh").read_text()
    body = src.split("cat > \"$APP/cat.sh\" <<'EOF'\n", 1)[1].split("\nEOF\n", 1)[0]
    (tmp / "cat.sh").write_text(body + "\n")
    (tmp / "bin").mkdir()
    (tmp / "bin" / "mdview").write_text(f'#!/bin/sh\nexec "{PY}" -m mdview "$@"\n')
    (tmp / "bin" / "mdview").chmod(0o755)
    (tmp / "rc").write_text(f"PS1='$ '\nPATH=\"{tmp}/bin:$PATH\"\n. {tmp}/cat.sh\n")


def test_cat_hook_only_takes_markdown(tmp_path):
    """The hook opens the viewer for markdown files and nothing else."""
    write_hook(tmp_path)
    (tmp_path / "doc.md").write_text("# Doc\n\nhello from markdown\n")
    (tmp_path / "UPPER.MD").write_text("# Upper\n\nshouting\n")
    (tmp_path / "notes.markdown").write_text("# Long ext\n\nlonger\n")
    (tmp_path / "notes.txt").write_text("plain text file\n")
    (tmp_path / "dir.md").mkdir()
    term = Terminal(["bash", "--rcfile", str(tmp_path / "rc"), "-i"], 100, 30, cwd=tmp_path, headless=True)
    prompt = lambda: term.screen.text().rstrip().endswith("$")
    assert run(term, 10, prompt)

    def shell(cmd, expect, viewer=False):
        term.send("clear\r")
        run(term, 3, lambda: term.screen.text().strip() in ("$", "$ clear"))
        term.send(cmd + "\r")
        if viewer:
            assert run(term, 15, lambda: term.screen.in_alt and expect in term.screen.text()), (cmd, term.screen.text())
            term.send("\x03")
            assert run(term, 8, lambda: not term.screen.in_alt and prompt()), cmd
        else:
            assert run(term, 8, lambda: re.search(expect, term.screen.text()) and prompt()), (cmd, term.screen.text())
            assert not term.screen.in_alt, cmd

    shell("cat doc.md", "hello from markdown", viewer=True)
    shell("cat UPPER.MD", "shouting", viewer=True)
    shell("cat notes.markdown", "longer", viewer=True)
    shell("cat notes.txt", "plain text file")
    shell("cat doc.md notes.txt", r"# Doc[\s\S]*plain text file")  # mixed list: the real cat, raw markdown
    shell("cat -n doc.md", r"1\s+# Doc")
    shell("cat missing.md", "No such file")
    shell("cat dir.md", "Is a directory")
    shell("echo piped | cat", "piped")
    shell("cat doc.md | head -1", "# Doc")
    shell("cat doc.md > out.txt; command cat out.txt", "hello from markdown")
    term.send("exit\r")
    assert run(term, 5, lambda: not term.alive)


def raw_echo(tmp):
    """A program that switches its terminal to raw mode and prints what it receives, as Python repr."""
    prog = tmp / "echo.py"
    prog.write_text("import os, sys, tty, termios, time\nfd = sys.stdin.fileno()\nold = termios.tcgetattr(fd)\n"
                    "tty.setraw(fd)\nsys.stdout.write(sys.argv[1] if len(sys.argv) > 1 else '')\nsys.stdout.write('READY\\r\\n')\n"
                    "sys.stdout.flush()\nend = time.time() + 20\ndata = b''\n"
                    "while time.time() < end and not data.endswith(b'q'):\n    data += os.read(fd, 1024)\n"
                    "    sys.stdout.write(repr(data) + '\\r\\n'); sys.stdout.flush()\n"
                    "termios.tcsetattr(fd, termios.TCSANOW, old)\n")
    return prog


def last_repr(term):
    lines = [l for l in term.screen.text().splitlines() if l.startswith("b'") or l.startswith('b"')]
    return eval(lines[-1]) if lines else b""  # noqa: S307 (our own test program's output)


def test_keyboard_sequences(tmp_path):
    term = Terminal([PY, str(raw_echo(tmp_path))], 100, 30, headless=True)
    assert run(term, 10, lambda: "READY" in term.screen.text())
    K, M = pygame, pygame
    key(term, K.K_UP)
    key(term, K.K_LEFT, M.KMOD_CTRL)
    key(term, K.K_F5)
    key(term, K.K_F1)
    key(term, K.K_TAB, M.KMOD_SHIFT)
    key(term, K.K_c, M.KMOD_CTRL, "\x03")
    key(term, K.K_x, M.KMOD_ALT, "x")
    text_event(term, "x")  # the text event SDL sends after Alt+x is not typed twice
    key(term, K.K_BACKSPACE, 0, "\x08")
    key(term, K.K_PAGEDOWN, M.KMOD_SHIFT | M.KMOD_CTRL)
    text_event(term, "é中")
    key(term, K.K_RETURN, 0, "\r")
    text_event(term, "q")
    want = b"\x1b[A\x1b[1;5D\x1b[15~\x1bOP\x1b[Z\x03\x1bx\x7f\x1b[6;6~" + "é中".encode() + b"\rq"
    assert run(term, 10, lambda: last_repr(term) == want), (last_repr(term), want)
    term.close()
    app = Terminal([PY, str(raw_echo(tmp_path)), "\x1b[?1h"], 100, 30, headless=True)  # application cursor keys
    assert run(app, 10, lambda: "READY" in app.screen.text())
    key(app, K.K_DOWN)
    text_event(app, "q")
    assert run(app, 10, lambda: last_repr(app) == b"\x1bOBq"), last_repr(app)
    app.close()


def test_mouse_reporting_and_paste(tmp_path):
    term = Terminal([PY, str(raw_echo(tmp_path)), "\x1b[?1000h\x1b[?1006h\x1b[?2004h"], 100, 30, headless=True)
    assert run(term, 10, lambda: "READY" in term.screen.text())
    cw, ch = term.fonts.cw, term.fonts.ch
    for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
        term.handle(pygame.event.Event(t, pos=(PAD + 4 * cw + 1, PAD + 2 * ch + 1), button=1))
    term.paste("pasted\nline")
    text_event(term, "q")
    assert run(term, 10, lambda: last_repr(term) == b"\x1b[<0;5;3M\x1b[<0;5;3m\x1b[200~pasted\rline\x1b[201~q"), \
        last_repr(term)
    term.close()


def test_resize_reaches_the_program(tmp_path):
    term = Terminal(["sh", "-c", "stty size; trap 'stty size' WINCH; i=0; while [ $i -lt 100 ]; do sleep 0.1; i=$((i+1)); done"],
                    80, 24, headless=True)
    assert run(term, 10, lambda: "24 80" in term.screen.text())
    term.resized(PAD * 2 + 60 * term.fonts.cw, PAD * 2 + 20 * term.fonts.ch)
    assert run(term, 10, lambda: "20 60" in term.screen.text()), term.screen.text()
    term.close()


def test_scrollback_wheel_and_selection(tmp_path):
    term = Terminal(["sh", "-c", "seq 1 200; sleep 30"], 40, 10, headless=True)
    assert run(term, 10, lambda: "200" in term.screen.text())
    term.handle(pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=10, precise_x=0.0, precise_y=10.0, flipped=False))
    term.draw()
    visible = [("".join(c for c, _ in l)).strip() for l in term.visible_lines()]
    assert visible[0] == "162", visible  # 30 lines up from the bottom
    cw, ch = term.fonts.cw, term.fonts.ch
    term.handle(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=(PAD + 1, PAD + 1), button=1))
    term.handle(pygame.event.Event(pygame.MOUSEMOTION, pos=(PAD + 2 * cw + 1, PAD + 2 * ch + 1), buttons=(1, 0, 0),
                                   rel=(1, 1)))
    term.handle(pygame.event.Event(pygame.MOUSEBUTTONUP, pos=(PAD + 2 * cw + 1, PAD + 2 * ch + 1), button=1))
    assert term.selected_text() == "162\n163\n164"
    text_event(term, "x")  # typing jumps back to the live screen
    assert term.scroll == 0
    term.close()


def test_everyday_programs(tmp_path):
    (tmp_path / "f.txt").write_text("".join(f"row {i}\n" for i in range(100)))
    checks = [(["less", "f.txt"], "row 0", "q", None),
              ([PY, "-q", "-i"], ">>>", "print(6 * 7)\r", "42"),
              (["bash", "--norc", "-i"], "$", "echo $TERM $COLORTERM $TERM_PROGRAM\r", "xterm-256color truecolor mdterm"),
              (["zsh", "-f", "-i"], "%", "echo zsh $((6 * 7))\r", "zsh 42"),
              (["fish", "--no-config", "-i"], ">", "echo fish (math 6 \\* 7)\r", "fish 42")]
    if shutil.which("nano"):
        checks.append((["nano", "f.txt"], "row 0", "\x18", None))
    for argv, ready, keys, expect in checks:
        if not shutil.which(argv[0]):
            continue
        term = Terminal(argv, 80, 24, cwd=tmp_path, headless=True)
        assert run(term, 15, lambda: ready in term.screen.text()), (argv, term.screen.text())
        term.send(keys)
        if expect:
            assert run(term, 10, lambda: expect in term.screen.text()), (argv, term.screen.text())
            term.close()
        else:
            assert run(term, 10, lambda: not term.alive), (argv, term.screen.text())
    if shutil.which("git"):
        subprocess.run(["git", "init", "-q", str(tmp_path / "repo")], check=True)
        for i in range(3):
            (tmp_path / "repo" / f"{i}.txt").write_text(str(i))
            subprocess.run(["git", "-C", str(tmp_path / "repo"), "add", "."], check=True)
            subprocess.run(["git", "-C", str(tmp_path / "repo"), "-c", "user.name=t", "-c", "user.email=t@t",
                            "commit", "-qm", f"commit number {i}"], check=True)
        term = Terminal(["git", "log", "--color=always"], 80, 24, cwd=tmp_path / "repo", headless=True)
        assert run(term, 10, lambda: "commit number 0" in term.screen.text() or "commit number 2" in term.screen.text())
        term.send("q")
        run(term, 5, lambda: not term.alive)
        term.close()


def test_vim_tmux_htop(tmp_path):
    f = tmp_path / "v.txt"
    f.write_text("alpha\nbeta\n")
    if shutil.which("vim"):
        term = Terminal(["vim", "-u", "NONE", "-N", str(f)], 80, 24, headless=True)
        assert run(term, 10, lambda: "alpha" in term.screen.text() and term.screen.in_alt)
        term.send("Gogamma from mdterm\x1b:wq\r")
        assert run(term, 10, lambda: not term.alive) and f.read_text().split() == ["alpha", "beta", "gamma", "from", "mdterm"]
    if shutil.which("tmux"):
        sock = f"mdtest{os.getpid()}"
        term = Terminal(["tmux", "-L", sock, "-f", "/dev/null", "new", "sh -c 'echo inside-tmux; exec sh'"], 100, 30,
                        headless=True)
        try:
            assert run(term, 15, lambda: "inside-tmux" in term.screen.text())
            term.send("\x02%")  # split the window
            assert run(term, 10, lambda: "│" in term.screen.text())
            term.send("echo second-pane\r")
            assert run(term, 10, lambda: "second-pane" in term.screen.text())
        finally:
            subprocess.run(["tmux", "-L", sock, "kill-server"], capture_output=True)
            run(term, 5, lambda: not term.alive)
            term.close()
    if shutil.which("htop"):
        term = Terminal(["htop"], 120, 30, headless=True)
        assert run(term, 10, lambda: "PID" in term.screen.text())
        term.send("q")
        assert run(term, 10, lambda: not term.alive)


def test_screenshot_cli(tmp_path):
    out = tmp_path / "shot.png"
    r = subprocess.run([PY, str(HERE / "mdterm" / "__main__.py"), "--headless", "--size", "30x4", "--screenshot", str(out),
                        "-e", "sh", "-c", "printf hello"], capture_output=True, timeout=60)
    assert r.returncode == 0 and out.exists(), r.stderr
    assert Image.open(out).size[0] > 30 * 5


if __name__ == "__main__":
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
