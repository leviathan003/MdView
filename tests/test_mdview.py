"""End-to-end tests. Run: `python -m pytest tests` (or `python tests/test_mdview.py` without pytest).
Covers rendering, the CLI in a real pseudo-terminal, and the viewer driven by Textual's pilot."""
import asyncio
import functools
import http.server
import io
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # test the checkout, not an installed copy

from rich.console import Console  # noqa: E402

from mdview.mathtex import tex, tex_inline  # noqa: E402
from mdview.render import print_blocks, render  # noqa: E402
from mdview.viewer import viewer_app  # noqa: E402

ENV = {**os.environ, "PYTHONPATH": str(ROOT), "COLUMNS": "100", "LINES": "30"}


def plain(md, base, width=60):
    blocks, wide = render(md, width, base)
    return "\n".join("".join(s.text for s in l) for b in blocks if b[0] == "lines" for l in b[1]), wide


def red_png(path, size=(40, 20)):
    from PIL import Image
    Image.new("RGB", size, (255, 0, 0)).save(path)
    return path


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


# ── rendering ──────────────────────────────────────────────────────────────
def test_tables_and_headings(tmp_path):
    md = "# T\n\n" + "word " * 40 + "\n\n| " + " | ".join(f"column_{i}" for i in range(12)) + " |\n|" + "---|" * 12 \
        + "\n| " + " | ".join(f"value_{i}" for i in range(12)) + " |\n\nafter\n"
    txt, wide = plain(md, tmp_path)
    assert wide and "…" not in txt and "column_11" in txt and "value_11" in txt
    assert all(len(l.rstrip()) <= 60 for l in txt.split("╭")[0].splitlines())
    assert not plain("| a | b |\n|---|---|\n| 1 | 2 |\n", tmp_path)[1]
    lines = plain("# Title\n\n## 1. Sub\n\n| name | score |\n|---|---|\n| a | 1.5 |\n| bb | 10.25 |\n",
                  tmp_path)[0].splitlines()
    assert next(l for l in lines if "Title" in l).index("Title") > 20  # h1 centered
    assert next(l for l in lines if "Sub" in l).startswith("1. Sub")  # h2 left
    row = lambda k: next(l for l in lines if l.strip("│ ").startswith(k)).rstrip("│ ")
    assert row("a ").endswith("1.5") and len(row("a ")) == len(row("bb"))  # numbers right-aligned


def test_inline_math():
    assert tex_inline(r"\alpha^2 + \frac{1}{2} \leq \sqrt{x_i}") == "α² + ¹⁄₂ ≤ √xᵢ"
    assert tex_inline(r"\sum_{i=1}^{n} i = \frac{n(n+1)}{2}") == "∑ᵢ₌₁ⁿ i = (n(n+1))/2"
    assert tex_inline(r"\mathbb{R}^n \to \mathcal{L}") == "ℝⁿ → ℒ"
    assert tex_inline(r"e^{i\pi}+1=0") == "e^(iπ)+1=0"
    assert tex_inline(r"\left( \frac{a}{b} \right)^2") == "(a/b)²"
    assert tex_inline(r"\vec{v} \cdot \hat{n} \not\in \emptyset") == "v⃗ · n̂ ∉ ∅"


def test_display_math():
    q = tex(r"x = \frac{-b \pm \sqrt{b^2-4ac}}{2a}", flat=False)
    lines, base = q
    assert "x =" in lines[base] and set(lines[base].split("x =")[1].strip()) == {"─"}  # bar on the baseline
    assert "√b²−4ac" in lines[base - 1] and "2a" in lines[base + 1]
    assert tex(r"\begin{pmatrix} a & b \\ c & d \end{pmatrix}", flat=False)[0] == ["⎛a   b⎞", "⎝c   d⎠"]
    assert tex(r"a &= b + c \\ &= d", flat=False)[0] == ["a = b + c", "  = d"]
    cases = tex(r"f(x) = \begin{cases} 1 & x > 0 \\ 0 & \text{otherwise} \end{cases}", flat=False)[0]
    assert "⎰1   x > 0" in cases[0] and "⎱0   otherwise" in cases[1]
    lim = tex(r"\sum_{i=1}^{n} i", flat=False)[0]
    assert lim[0].strip() == "n" and lim[1].startswith(" ∑") and lim[2].startswith("i=1")


def test_math_in_markdown(tmp_path):
    txt = plain("Energy $E=mc^2$ costs $5 and $10, `echo $HOME$` stays, \\$x\\$ too.\n\n"
                "$$\\int_0^1 x\\,dx$$\n\n```math\n\\frac{a}{b}\n```\n\n```sh\necho $PATH$\n```\n", tmp_path)[0]
    assert "E=mc²" in txt and "$5 and $10" in txt and "echo $HOME$" in txt and "$x$" in txt
    assert "∫" in txt and "───" in txt and "echo $PATH$" in txt


# ── mermaid ────────────────────────────────────────────────────────────────
def test_mermaid_flowchart(tmp_path):
    flow = plain("```mermaid\ngraph TD\nA[Start] --> B{Ok?}\nB -->|yes| C[Done]\nB -->|no| A\n```\n", tmp_path, 80)[0]
    rows = flow.splitlines()
    assert "▼" in flow and "yes" in flow and "no" in flow and "▲" in flow and "mermaid.live" in flow
    at = lambda s: next(i for i, l in enumerate(rows) if s in l)
    assert at("Start") < at("Ok?") < at("Done")
    assert "┌───────┐" in flow and "│ Ok? │" in flow and "╲──┬──╱" in flow  # rect and decision shapes
    lr = plain("```mermaid\nflowchart LR\n  a(one) -- go --> b[two] & c[three]\n  b --> d\n```\n", tmp_path, 80)[0]
    assert "►" in lr and "go" in lr and lr.index("one") < lr.index("two") and "╭─────╮" in lr


def test_mermaid_sequence(tmp_path):
    seq = plain("```mermaid\nsequenceDiagram\nautonumber\nparticipant A as Alice\nA->>Bob: Hi\nBob-->>A: Yo\n"
                "loop daily\nBob->>Bob: think\nend\nNote over A,Bob: done\n```", tmp_path, 80)[0]
    for want in ("Alice", "Bob", "1. Hi", "2. Yo", "3. think", "►", "◄", "┄", "[loop] daily", "done"):
        assert want in seq, want
    assert seq.count("Alice") == 2  # header + footer boxes


def test_mermaid_other_types(tmp_path):
    for src, want in (("pie title Pets\n\"Dogs\" : 3\n\"Cats\" : 1", "75.0%"),
                      ("classDiagram\nAnimal <|-- Dog\nAnimal : +name", "+name"),
                      ("stateDiagram-v2\n[*] --> Idle\nIdle --> Run : go\nRun --> [*]", "●"),
                      ("erDiagram\nCUSTOMER ||--o{ ORDER : places", "places 1:0..*"),
                      ("gantt\ndateFormat YYYY-MM-DD\nA :a1, 2024-01-01, 3d\nB :after a1, 2d", "█"),
                      ("mindmap\n  root((R))\n    A\n    B", "└── B"),
                      ("journey\ntitle Day\nsection Work\nCode: 5: Me", "★★★★★"),
                      ("timeline\n2002 : LinkedIn\n2004 : Facebook : Google", "Facebook · Google"),
                      ("gitGraph\ncommit\nbranch dev\ncommit\ncheckout main\nmerge dev", "merge dev → main")):
        out = plain(f"```mermaid\n{src}\n```", tmp_path, 80)[0]
        assert want in out and "mermaid:" not in out, (src, out)
    out = plain("```mermaid\nquadrantChart\n  title Reach\n```", tmp_path, 80)[0]
    if not shutil.which("mmdc"):
        assert "mermaid: quadrantChart" in out and "title Reach" in out  # source box fallback


# ── media ──────────────────────────────────────────────────────────────────
def test_images_local_html_and_svg(tmp_path):
    red_png(tmp_path / "red.png")
    blocks = render("Intro\n\n![logo](red.png)\n\n<p align=\"center\"><img src=\"red.png\" alt=\"again\"></p>\n",
                    60, tmp_path)[0]
    assert [b[0] for b in blocks].count("img") == 2
    buf = io.StringIO()
    print_blocks(blocks, Console(file=buf, width=60, force_terminal=True, color_system="truecolor"), engine="blocks")
    assert "▀" in buf.getvalue() and "48;2;255;0;0" in buf.getvalue() and "🖼 logo" in buf.getvalue()
    (tmp_path / "c.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"/>')
    blocks = render("![chart](c.svg)\n", 60, tmp_path)[0]  # vector images: a clean caption that opens the file
    assert not any(b[0] == "img" for b in blocks)
    caption = [s for b in blocks for l in b[1] for s in l if "chart" in s.text]
    assert caption and "⚠" not in plain("![chart](c.svg)", tmp_path)[0] and caption[0].style.link.endswith("c.svg")


def test_remote_image(tmp_path):
    red_png(tmp_path / "remote.png", (30, 30))
    handler = functools.partial(QuietHandler, directory=str(tmp_path))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_port}/remote.png?t={time.time()}"
        blocks = render(f"![net]({url})\n", 60, tmp_path)[0]
        assert any(b[0] == "img" and b[1].size == (30, 30) for b in blocks)
    finally:
        srv.shutdown()


def test_video_audio_and_missing(tmp_path):
    txt = plain("![](song.mp3)\n\n![gone](nope.png)\n\n<video src=\"clip.mp4\"></video>\n", tmp_path)[0]
    assert "🔊 Play audio: song.mp3" in txt and "🖼 gone" in txt and "⚠" in txt and "▶ Play video: clip.mp4" in txt
    if shutil.which("ffmpeg"):
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=blue:s=64x32:d=1",
                        str(tmp_path / "blue.mp4")], check=True, timeout=60)
        blocks = render("![](blue.mp4)\n", 60, tmp_path)[0]
        im = next(b for b in blocks if b[0] == "img")[1]
        r, g, b = im.convert("RGB").getpixel((10, 10))
        assert b > 200 and r < 50  # poster frame


# ── GitHub extras, links, printing ─────────────────────────────────────────
def test_html_and_github_extras(tmp_path):
    txt = plain("---\ntitle: x\n---\n- [x] done\n- [ ] todo\n\n> [!NOTE]\n> hi\n\nSee[^1] :rocket: "
                "https://example.com/x.\n\n[^1]: the note\n\n<details><summary>More</summary>\n\nhidden <b>bold</b>"
                "<br>next\n</details>\n\n<!-- secret -->\nH<sub>2</sub>O and x<sup>2</sup>\n", tmp_path)[0]
    for want in ("title: x", "☑ done", "☐ todo", "Note", "See¹", "🚀", "https://example.com/x", "▸ More",
                 "hidden bold", "¹ the note", "H₂O", "x²"):
        assert want in txt, want
    assert "secret" not in txt and "<b>" not in txt
    lines = txt.splitlines()
    assert lines.index(next(l for l in lines if "next" in l)) > lines.index(next(l for l in lines if "hidden" in l))


def test_links_resolved(tmp_path):
    blocks = render("[o](other.md#other) [w](https://w.org) [s](#sec) <https://x.y>\n", 60, tmp_path)[0]
    links = {s.style.link for l in blocks[0][1] for s in l if s.style and s.style.link}
    assert links == {(tmp_path / "other.md").resolve().as_uri() + "#other", "https://w.org", "#sec", "https://x.y"}


def test_print_background_and_anchor_links(tmp_path):
    buf = io.StringIO()
    print_blocks(render("# T\n\ntext [s](#sec) [f](f.md)\n", 40, tmp_path)[0],
                 Console(file=buf, width=40, force_terminal=True, color_system="truecolor"))
    out = buf.getvalue()
    assert all("48;2;0;0;0" in l for l in out.splitlines())  # black background on every line
    assert "\x1b]8;" in out and (tmp_path / "f.md").resolve().as_uri() in out and "#sec" not in out


# ── CLI (subprocess + pseudo-terminal) ─────────────────────────────────────
def run_cli(*args):
    return subprocess.run([sys.executable, "-m", "mdview", *args], capture_output=True, env=ENV, timeout=60)


def test_cli_pipe_is_raw(tmp_path):
    doc = tmp_path / "a.md"
    doc.write_bytes(b"# Raw\n\n$x$ **bold**\n")
    r = run_cli("-p", str(doc))
    assert r.returncode == 0 and r.stdout == doc.read_bytes()
    assert run_cli(str(tmp_path / "missing.md")).returncode == 1
    assert run_cli().returncode == 2 and b"usage" in run_cli("-x").stderr


def pty_run(args, keys=b"", wait=4.0, argv=None, env=None):
    """Run mdview (or argv) in a pseudo-terminal, send keys after `wait` seconds, return (exit code, output)."""
    import pty
    import select
    argv = argv or [sys.executable, "-m", "mdview", *args]
    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe(argv[0], argv, {**(env or ENV), "TERM": "xterm-256color"})
    out, start, sent = b"", time.time(), False
    while time.time() - start < 30:
        if not sent and keys and time.time() - start > wait:
            os.write(fd, keys)
            sent = True
        if select.select([fd], [], [], 0.2)[0]:
            try:
                chunk = os.read(fd, 65536)
            except OSError:  # child closed the terminal
                chunk = b""
            if not chunk:
                return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), out
            out += chunk
    os.kill(pid, 9)
    os.waitpid(pid, 0)
    return -1, out


def test_cli_print_in_terminal(tmp_path):
    if sys.platform == "win32":
        return
    (tmp_path / "doc.md").write_text("# Hello\n\nSee [other](other.md) and $\\alpha$.\n", encoding="utf-8")
    code, out = pty_run(["-p", str(tmp_path / "doc.md")])
    assert code == 0, out
    assert b"Hello" in out and "α".encode() in out and b"\x1b[" in out
    assert (tmp_path / "other.md").resolve().as_uri().encode() in out  # Ctrl-clickable OSC 8 file link


def test_viewer_opens_and_quits_in_terminal(tmp_path):
    if sys.platform == "win32":
        return
    (tmp_path / "doc.md").write_text("# Viewer\n\n## Section\n\ntext\n", encoding="utf-8")
    code, out = pty_run([str(tmp_path / "doc.md")], keys=b"q")
    assert code == 0, out[-500:]
    assert b"Section" in out and b"\x1b[?1049h" in out  # full screen, in this terminal


# ── viewer interactions (Textual pilot) ────────────────────────────────────
def test_viewer_contents_links_file_links_and_back(tmp_path):
    """Jumping happens through the document's own contents list (like docs/mathematics.md), no sidebar."""
    (tmp_path / "other.md").write_text("# Other\n\nback\n", encoding="utf-8")
    doc = tmp_path / "doc.md"
    doc.write_text("# Top\n\n**Contents**\n\n- [Middle part](#middle-part)\n- [Conditioning: how far?](#conditioning-how-far)"
                   "\n- [End](#end)\n\n[jump](#end) [file](other.md)\n\n" + "filler\n\n" * 40 + "## Middle part\n\n"
                   + "more\n\n" * 40 + "## Conditioning: how far?\n\n" + "x\n\n" * 40 + "## End\n\nbye\n", "utf-8")

    async def drive():
        app = viewer_app([doc])
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.pause()
            assert [h[3] for h in app.heads] == ["top", "middle-part", "conditioning-how-far", "end"]
            assert not app.query("OptionList")  # no contents sidebar
            ys = {h[3]: min(h[0], app.doc.max_scroll_y) for h in app.heads}
            end = ys["end"]

            async def click_link(text):
                lines = app.doc.children[0].lines
                y, x = next((y, sum(len(s.text) for s in l[:k])) for y, l in enumerate(lines)
                            for k, s in enumerate(l) if s.style and "@click" in s.style.meta and s.text.strip() == text)
                await pilot.click("#doc", offset=(x + 1, y))
                await pilot.pause()

            for text, slug in (("Middle part", "middle-part"), ("Conditioning: how far?", "conditioning-how-far"),
                               ("End", "end")):  # the contents list at the top of the document
                app.doc.scroll_to(y=0, animate=False)
                await pilot.pause()
                await click_link(text)
                assert app.doc.scroll_y == ys[slug], (text, app.doc.scroll_y)
            app.doc.scroll_to(y=0, animate=False)
            await pilot.pause()
            await click_link("jump")  # [jump](#end)
            assert app.doc.scroll_y == end
            app.doc.scroll_to(y=0, animate=False)
            await pilot.pause()
            await click_link("file")  # [file](other.md) opens inside the viewer
            await pilot.pause()
            assert app.paths == [(tmp_path / "other.md").resolve()] and app.heads[0][2] == "Other"
            await pilot.press("backspace")
            await pilot.pause()
            assert app.paths == [doc]

    asyncio.run(drive())


def test_viewer_shows_images(tmp_path):
    red_png(tmp_path / "red.png")
    doc = tmp_path / "img.md"
    doc.write_text("# Pic\n\n![red](red.png)\n\nafter\n", encoding="utf-8")

    async def drive():
        app = viewer_app([doc])
        async with app.run_test(size=(80, 30)) as pilot:
            await pilot.pause()
            await pilot.pause()
            kinds = [type(w).__name__ for w in app.doc.children]
            assert len(kinds) == 3 and kinds[0] == kinds[2] == "Lines", kinds
            # textual-image widget when it imports, otherwise the half-block fallback
            art = {"▀", " ", "█", "▌", "▐"} | {chr(c) for c in range(0x1FB00, 0x1FB3C)}  # blocks or sextants
            assert kinds[1] != "Lines" or all(s.text in art for l in app.doc.children[1].lines for s in l), kinds
            assert any("red" in s.text for l in app.doc.children[2].lines for s in l)  # caption

    asyncio.run(drive())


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
