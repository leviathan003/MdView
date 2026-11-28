"""Edge cases and fuzzing: nothing a markdown file can contain should crash or garble mdview.
Run: `python -m pytest tests` (or `python tests/test_robustness.py`). MDVIEW_CORPUS=<dir> also renders every .md in it."""
import asyncio
import io
import os
import random
import struct
import sys
import tempfile
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402
from rich.cells import cell_len  # noqa: E402
from rich.console import Console  # noqa: E402

import mdview.viewer as viewer_mod  # noqa: E402
from mdview.mathtex import tex, tex_inline  # noqa: E402
from mdview.mermaid import mermaid_parts  # noqa: E402
from mdview.preprocess import preprocess  # noqa: E402
from mdview.render import print_blocks, render, render_files  # noqa: E402
from test_mdview import pty_run  # noqa: E402


def text_of(md, base, width=80):
    blocks = render(md, width, base)[0]
    return "\n".join("".join(s.text for s in l).rstrip() for b in blocks if b[0] == "lines" for l in b[1])


def imgs(md, base, width=80):
    return [b for b in render(md, width, base)[0] if b[0] == "img"]


# ── fuzzing ────────────────────────────────────────────────────────────────
TEX_BITS = [r"\frac", "{", "}", "^", "_", r"\sqrt[", "]", r"\sqrt", r"\left(", r"\right)", r"\left.", r"\begin{pmatrix}",
            r"\end{pmatrix}", r"\begin{cases}", r"\end{cases}", "&", r"\\", r"\alpha", "x", "1", " ", r"\text{", r"\mathbb{",
            r"\hat", r"\not", r"\binom", r"\overset", r"\boxed{", r"\color{red}", r"\sum", r"\int", r"\lim", "'", "-",
            r"\unknown", r"\{", r"\|", r"\big", r"\end", r"\begin{array}{cc}", r"\operatorname*{", "%", "$", "~", r"\,",
            "é", "中", "😀", r"\underbrace{", r"\overline{", r"\mathcal{", r"\begin{aligned}", r"\end{aligned}"]
MER_BITS = ["graph TD", "graph LR", "flowchart RL", "flowchart BT", "sequenceDiagram", "classDiagram", "stateDiagram-v2",
            "erDiagram", "pie", "gantt", "mindmap", "timeline", "journey", "gitGraph", "A-->B", "A --> B --> A", "A-->A",
            "A[x] -->|l| B{y}", "A & B --> C & D", "A -- text --> B", "A -.-> B", "A ==> B", "A --- B", "A ~~~ B",
            "A --o B", "A <--> B", "subgraph s", "end", "A((c))", "D>f]", "E{{h}}", "participant X as Y", "X->>Y: hi",
            "Y-->>X: yo", "X->>X: self", "Note over X,Y: n", "loop l", "alt a", "else e", "Animal <|-- Dog", "class D {",
            "}", "Dog : +bark()", "[*] --> S", "S --> [*]", "C ||--o{ O : places", '"a" : 3', '"b" : 0', "title T",
            "dateFormat YYYY-MM-DD", "section S", "t1 :a1, 2024-01-01, 3d", "t2 :after a1, 2d", "t4 :bad, nonsense",
            "  root((r))", "    child", "2002 : a : b", "commit", "branch dev", "checkout dev", "merge main", "%% c", "",
            "中文 --> 😀", "A-->", "-->B", "A[unclosed", "x" * 120, "A-->B;B-->C;C-->D;D-->E;E-->A"]
MD_BITS = ["# h", "## h", "text", "**b**", "`c`", "$x$", "$$", "$$x^2$$", "\\$", "$5", "| a | b |", "|---|---|",
           "| 1 | $x$ |", "- [ ] t", "> [!NOTE]", "> q", "[^1]", "[^1]: n", ":rocket:", "https://x.y/z.",
           "<img src='nope.png'>", "<video src=v.mp4>", "<details>", "<summary>s</summary>", "</details>", "<br>", "<b>x",
           "<a href=x>", "<!--", "-->", "![a](b.png)", "[l](#a)", "[l](f.md)", "```", "```mermaid", "```math", "~~~",
           "    code", "1. n", "  - nested", "---", "<div>", "<table><tr><td>x</td></tr></table>", "\t", "\r\n", "﻿",
           "中文全角", "😀" * 30, "a" * 300, "<", ">", "&amp;", "\\", "<sup>2</sup>", "<pre>", "![r][ref]", "[ref]: x.png"]


def test_fuzz_math_mermaid_markdown(tmp_path):
    rng = random.Random(1234)
    for _ in range(1500):
        s = "".join(rng.choice(TEX_BITS) for _ in range(rng.randint(1, 14)))
        lines, base = tex(s, flat=False)
        assert 0 <= base < max(1, len(lines)), s
        assert "\n" not in tex_inline(s)
    for _ in range(600):
        s = "\n".join(rng.choice(MER_BITS) for _ in range(rng.randint(1, 10)))
        parts = mermaid_parts(s, tmp_path, 80)
        assert parts and parts[-1][0] == "text", s
    for _ in range(300):
        s = "\n".join(rng.choice(MD_BITS) for _ in range(rng.randint(1, 15)))
        for w in (1, 7, 40, 160):
            render(s, w, tmp_path)


def test_corpus_from_env():
    corpus = os.environ.get("MDVIEW_CORPUS")
    if not corpus:
        return
    files = [p for ext in ("*.md", "*.markdown") for p in Path(corpus).rglob(ext) if p.is_file()]
    for p in files:
        for w in (30, 100):
            render(p.read_text(encoding="utf-8-sig", errors="replace"), w, p.parent)
    print(f"rendered {len(files)} corpus files")


# ── file encodings and odd inputs ──────────────────────────────────────────
def test_encodings_and_odd_files(tmp_path):
    (tmp_path / "crlf.md").write_bytes("﻿# Title\r\n\r\nline $x^2$\r\n\r\n| a |\r\n|---|\r\n| 1 |\r\n".encode())
    (tmp_path / "latin1.md").write_bytes("# caf\xe9\n\nna\xefve\n".encode("latin-1"))
    (tmp_path / "empty.md").write_bytes(b"")
    (tmp_path / "binary.md").write_bytes(bytes(range(256)) * 20)
    (tmp_path / "huge line.md").write_text("word " * 20000 + "\n", encoding="utf-8")
    blocks, wide = render_files([tmp_path / n for n in ("crlf.md", "latin1.md", "empty.md", "binary.md")], 50)
    txt = "\n".join("".join(s.text for s in l) for b in blocks if b[0] == "lines" for l in b[1])
    assert "Title" in txt and "x²" in txt and "﻿" not in txt and "caf" in txt and not wide
    assert len(render_files([tmp_path / "huge line.md"], 80)[0][0][1]) > 1000  # wrapped, not one giant line
    assert render("", 80, tmp_path)[0] == [] and render("\n\n   \n", 80, tmp_path)[0] == []


def test_deep_nesting_and_tiny_widths(tmp_path):
    md = "".join("  " * i + f"- level {i} $\\alpha_{i}$\n" for i in range(40)) + "> " * 30 + "deep quote\n"
    for w in (1, 2, 5, 12, 300):
        render(md, w, tmp_path)
    assert "level 39" in text_of(md, tmp_path, 400)


# ── math in context ────────────────────────────────────────────────────────
def test_math_does_not_eat_dollars(tmp_path):
    txt = text_of("Prices $5.00 and $6, path `$HOME`, var \\$PATH\\$, [link](https://x.y/$a$) <https://q.r/$b$>\n\n"
                  "```bash\necho \"$HOME $PATH\"\n```\n\n    indented $code$\n", tmp_path)
    for want in ("$5.00 and $6", "$HOME", "$PATH$", 'echo "$HOME $PATH"', "indented $code$", "link", "https://q.r/$b$"):
        assert want in txt, want
    links = {s.style.link for b in render("[link](https://x.y/$a$)", 80, tmp_path)[0] for l in b[1] for s in l
             if s.style and s.style.link}
    assert links == {"https://x.y/$a$"}


def test_math_in_tables_headings_lists(tmp_path):
    md = ("# Energy $E=mc^2$\n\n| f | v |\n|---|---|\n| $x_i$ | $|x|$ |\n\n- item $\\sum_i x_i$\n\n"
          "snake $x_1$ and $y_j$ stay, $a_b$ has no subscript b")
    txt = text_of(md, tmp_path)
    for want in ("Energy E=mc²", "∑ᵢ xᵢ", "snake x₁ and yⱼ stay", "a_b has"):
        assert want in txt, want
    assert any("xᵢ" in l and "|x|" in l and l.count("│") == 3 for l in txt.splitlines())  # one table row
    blocks = render(md, 80, tmp_path)[0]
    heads = [s.style.meta["h"] for b in blocks for l in b[1] for s in l if s.style and s.style._meta]
    assert heads and heads[0][2] == "Energy E=mc²"


def test_display_math_layouts():
    big = tex(r"\int_{0}^{\infty} e^{-x^2} dx = \frac{\sqrt{\pi}}{2}", flat=False)[0]
    assert any("∫" in l for l in big) and any("√π" in l for l in big)
    nested = tex(r"\frac{1}{1+\frac{1}{x}}", flat=False)
    assert len(nested[0]) == 5 and nested[0][nested[1]].strip().startswith("─")
    widths = {cell_len(l) for l in tex(r"\begin{bmatrix} 1 & 2 & 3 \\ 40 & 50 & 60 \end{bmatrix}", flat=False)[0]}
    assert len(widths) == 1  # rows line up
    assert tex_inline(r"\text{if } x \in \mathbb{N}") == "if x ∈ ℕ"
    assert tex_inline(r"\frac{x}{") == "x/"  # unbalanced braces: no crash, content kept
    assert tex_inline(r"\begin{pmatrix} x") == "(x)"  # missing \end


# ── mermaid shapes and layout invariants ───────────────────────────────────
def mer(src, tmp_path, w=200):
    return text_of(f"```mermaid\n{src}\n```", tmp_path, w)


def box_rows_aligned(txt, label):
    """Rows of the box around `label` must have the same display width (wide chars counted twice)."""
    rows = txt.splitlines()
    i = next(k for k, l in enumerate(rows) if label in l)
    col = rows[i].index(label)
    left = max(rows[i].rfind("│", 0, col), rows[i].rfind("┃", 0, col))
    right = rows[i].find("│", col)
    width = cell_len(rows[i][left:right + 1])
    above = rows[i - 1]
    start = cell_len(rows[i][:left])
    seg = ""
    pos = 0
    for ch in above:
        if pos >= start:
            seg += ch
        pos += cell_len(ch)
        if cell_len(seg) >= width:
            break
    return cell_len(seg) == width and seg[0] in "┌╭╱" and seg[-1] in "┐╮╲"


def test_mermaid_unicode_and_multiline_labels(tmp_path):
    txt = mer("graph TD\n  A[中文标签] --> B[😀 emoji]\n  B --> C[two<br>lines]", tmp_path)
    assert box_rows_aligned(txt, "中文标签") and box_rows_aligned(txt, "😀 emoji")
    rows = txt.splitlines()
    assert rows[next(i for i, l in enumerate(rows) if "two" in l) + 1].strip("│ ").startswith("lines")


def test_mermaid_directions_and_edges(tmp_path):
    assert "▲" in mer("graph BT\nA-->B", tmp_path) and "◄" in mer("graph RL\nA-->B", tmp_path)
    both = mer("graph LR\nA <--> B", tmp_path)
    assert "►" in both and "◄" in both
    plain = mer("graph TD\nA --- B", tmp_path)
    assert "▼" not in plain and "┬" in plain and "┴" in plain  # undirected edge joins both boxes
    fan = mer("graph TD\nA & B --> C & D", tmp_path)
    assert fan.count("▼") == 2 and fan.count("┬") >= 2  # one arrowhead per target, both sources connected
    assert mer("graph TD\nA-->A\nA-->B", tmp_path).count("▼") == 1  # self-loop skipped, no crash
    cyc = mer("graph TD\nA-->B\nB-->C\nC-->A", tmp_path)
    assert "▲" in cyc and cyc.index("A") < cyc.index("C")
    sub = mer("flowchart TD\nsubgraph one\nA-->B\nend\nB-->C", tmp_path)
    assert all(x in sub for x in "ABC") and "subgraph" not in sub


def test_mermaid_large_graph_is_fast(tmp_path):
    rng = random.Random(7)
    src = "graph TD\n" + "\n".join(f"N{rng.randrange(60)} --> N{rng.randrange(60)}" for _ in range(150))
    t = time.time()
    txt = mer(src, tmp_path, 500)
    assert time.time() - t < 10 and "N1" in txt


def test_mermaid_sequence_details(tmp_path):
    txt = mer("sequenceDiagram\nparticipant W as Web Server\nactor U as User\nU->>+W: GET /\nW-->>-U: 200 OK\n"
              "Note left of U: thinks\nNote right of W: logs\nalt ok\nU-xW: close\nelse fail\nU-)W: retry\nend", tmp_path)
    for want in ("Web Server", "User", "GET /", "200 OK", "thinks", "logs", "[alt] ok", "[else] fail", "×", "‹"):
        assert want in txt, want


def test_mermaid_empty_and_unknown(tmp_path):
    for src in ("", "   ", "%% only a comment", "graph TD", "sequenceDiagram", "pie", "unknownDiagram\nfoo"):
        txt = mer(src, tmp_path)
        assert "mermaid" in txt  # fallback box or live link, never a crash
    assert "mermaid: unknownDiagram" in mer("unknownDiagram\nfoo", tmp_path)


# ── images and media ───────────────────────────────────────────────────────
def png_with_size(path, w, h):
    """A tiny PNG whose header claims w×h (Pillow refuses huge ones as decompression bombs)."""
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"\0\0\0\0")) +
                     chunk(b"IEND", b""))


def test_image_formats_and_failures(tmp_path):
    Image.new("I;16", (20, 10), 30000).save(tmp_path / "deep.png")
    p = Image.new("P", (20, 10))
    p.info["transparency"] = 0
    p.save(tmp_path / "pal.png")
    Image.new("CMYK", (20, 10), (0, 255, 255, 0)).save(tmp_path / "cmyk.jpg")
    frames = [Image.new("RGB", (16, 16), c) for c in ((255, 0, 0), (0, 0, 255))]
    frames[0].save(tmp_path / "anim.gif", save_all=True, append_images=frames[1:], duration=100, loop=0)
    Image.new("RGBA", (5, 400), (0, 255, 0, 128)).save(tmp_path / "tall.png")
    Image.new("RGB", (1, 1)).save(tmp_path / "dot.png")
    (tmp_path / "zero.png").write_bytes(b"")
    (tmp_path / "corrupt.png").write_bytes(b"\x89PNG\r\n\x1a\nnot really")
    (tmp_path / "dir.png").mkdir()
    (tmp_path / "page.html.png").write_text("<html>not an image</html>")
    png_with_size(tmp_path / "bomb.png", 60000, 60000)
    ok = ["deep.png", "pal.png", "cmyk.jpg", "anim.gif", "tall.png", "dot.png"]
    bad = ["zero.png", "corrupt.png", "dir.png", "page.html.png", "bomb.png", "missing.png"]
    md = "\n\n".join(f"![{n}]({n})" for n in ok + bad) + "\n"
    blocks = render(md, 60, tmp_path)[0]
    assert len([b for b in blocks if b[0] == "img"]) == len(ok)
    txt = text_of(md, tmp_path, 60)
    for n in bad:
        assert f"🖼 {n}  ⚠" in txt, n
    tall = next(b for b in imgs("![t](tall.png)", tmp_path, 60))
    assert tall[3] <= max(8, os.get_terminal_size(sys.__stdout__.fileno()).lines - 4 if sys.__stdout__.isatty() else 20)
    buf = io.StringIO()
    print_blocks(blocks, Console(file=buf, width=60, force_terminal=True, color_system="truecolor"), engine="blocks")
    assert buf.getvalue().count("▀") > 6


def test_image_paths_spaces_unicode_refs_links(tmp_path):
    (tmp_path / "sub dir").mkdir()
    Image.new("RGB", (8, 8), (0, 0, 255)).save(tmp_path / "sub dir" / "pïc 1.png")
    md = ("![a](<sub dir/pïc 1.png>)\n\n![b](sub%20dir/p%C3%AFc%201.png \"title\")\n\n![c][logo]\n\n![logo][]\n\n"
          "[![d](sub%20dir/p%C3%AFc%201.png)](https://example.com)\n\n<a href=\"x\"><img src=\"sub dir/pïc 1.png\"></a>\n\n"
          "[logo]: <sub dir/pïc 1.png>\n")
    assert len(imgs(md, tmp_path)) == 6
    inline = text_of("Badges: ![b1](x.svg) ![b2](y.svg) end", tmp_path)
    assert "🌆" in inline and "b1" in inline and not imgs("Badges: ![b1](x.svg) ![b2](y.svg) end", tmp_path)


def test_video_audio_html_variants(tmp_path):
    md = ('<video controls width="250"><source src="clip.webm" type="video/webm"></video>\n\n'
          "<audio src='a.ogg' controls/>\n\n![](movie.MP4)\n\n<VIDEO SRC=\"Up.mov\"></VIDEO>\n")
    txt = text_of(md, tmp_path)
    for want in ("▶ Play video: clip.webm", "🔊 Play audio: a.ogg", "▶ Play video: movie.MP4", "▶ Play video: Up.mov"):
        assert want in txt, want


# ── HTML and GitHub syntax odds and ends ───────────────────────────────────
def test_html_edge_cases(tmp_path):
    md = ("<DIV ALIGN=center>\n  <H2>Centered</H2>\n  <P>para <EM>em</EM> <strong>unclosed\n</DIV>\n\n"
          "| a | b |\n|---|---|\n| one<br>two | x<br/>y |\n\n<pre>\n<b>raw</b> *not md*\n</pre>\n\n"
          "<ul><li>one</li><li>two</li></ul>\n\n<kbd>Ctrl</kbd>+<kbd>C</kbd>\n\nList<String> stays\n")
    txt = text_of(md, tmp_path)
    for want in ("Centered", "para em", "unclosed", "one two", "x y", "Ctrl", "List stays", "• one", "• two",
                 "raw *not md*"):
        assert want in txt, want  # unknown tags like <String> are dropped, as on GitHub; <pre> stays verbatim
    assert "<DIV" not in txt and "<P>" not in txt and "|---|" not in txt
    heads = [s.style.meta["h"][2] for b in render(md, 80, tmp_path)[0] for l in b[1] for s in l
             if s.style and s.style._meta]
    assert "Centered" in heads


def test_github_extras_edge_cases(tmp_path):
    md = ("- [X] Upper\n- [ ]no-space stays\n1. [x] ordered\n\n> [!warning]\n> careful\n\n> [!UNKNOWN]\n> x\n\n"
          "Ref[^long-name] and [^2].\n\n[^long-name]: first\n[^2]: second\n\n:not_an_emoji: :+1: :tada:\n\n"
          "Visit https://a.b/c?d=1&e=2, or (https://in.paren) or `https://in.code`.\n\nsetext\n===\n")
    txt = text_of(md, tmp_path)
    for want in ("☑ Upper", "[ ]no-space", "☑ ordered", "Warning", "careful", "Ref¹ and ².", "¹ first", "² second",
                 ":not_an_emoji:", "👍", "🎉", "https://a.b/c?d=1&e=2", "https://in.paren", "https://in.code", "setext"):
        assert want in txt, want
    links = {s.style.link for b in render(md, 80, tmp_path)[0] for l in b[1] for s in l if s.style and s.style.link}
    assert "https://a.b/c?d=1&e=2" in links and "https://in.code" not in links
    pre = preprocess("```\n- [ ] in code :rocket: $x$ <b>t</b>\n```\n")
    assert "- [ ] in code :rocket: $x$ <b>t</b>" in pre


def test_front_matter_variants(tmp_path):
    assert "title: x" in text_of("---\ntitle: x\n---\n# Body\n", tmp_path)
    txt = text_of("Intro\n\n---\n\nnot front matter\n", tmp_path)  # a rule later on stays a rule
    assert "Intro" in txt and "not front matter" in txt and "─" * 20 in txt


# ── links, anchors and the viewer ──────────────────────────────────────────
def test_slugs_follow_github(tmp_path):
    doc = tmp_path / "s.md"
    doc.write_text("# Hello, World!\n\n## Hello, World!\n\n## Ünïcode Ünder_score\n\n## `code` *em* [link](x)\n\n"
                   "Setext\n------\n", encoding="utf-8")

    async def drive():
        app = viewer_mod.viewer_app([doc])
        async with app.run_test(size=(90, 30)) as pilot:
            await pilot.pause()
            await pilot.pause()
            return [h[3] for h in app.heads]

    assert asyncio.run(drive()) == ["hello-world", "hello-world-1", "ünïcode-ünder_score", "code-em-link", "setext"]


def test_viewer_keys_resize_wide_tables_and_errors(tmp_path):
    opened = []
    original = viewer_mod.open_external
    viewer_mod.open_external = opened.append
    Image.new("RGB", (8, 8), (9, 9, 9)).save(tmp_path / "pic.png")
    wide = "| " + " | ".join(f"column_number_{i}" for i in range(15)) + " |\n|" + "---|" * 15 + "\n| " + \
        " | ".join(str(i) for i in range(15)) + " |\n"
    doc = tmp_path / "v.md"
    doc.write_text("# A\n\n[bad anchor](#nope) [gone](missing.md) [web](https://example.com) [img](pic.png)\n\n"
                   + wide + "\n" + "word " * 120 + "\n\n" + "line\n\n" * 80 + "## B\n\nend\n", encoding="utf-8")
    empty = tmp_path / "empty.md"
    empty.write_text("", encoding="utf-8")

    async def drive():
        app = viewer_mod.viewer_app([doc])
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await pilot.pause()
            doc_ = app.doc
            for key, check in (("space", lambda y: y > 0), ("b", lambda y: y == 0), ("j", lambda y: y == 1),
                               ("k", lambda y: y == 0), ("G", lambda y: y == doc_.max_scroll_y), ("g", lambda y: y == 0)):
                await pilot.press(key)
                await pilot.pause()
                assert check(doc_.scroll_y), (key, doc_.scroll_y)
            assert doc_.max_scroll_x > 0  # wide table scrolls sideways
            await pilot.press("right", "right")
            await pilot.pause()
            assert doc_.scroll_x > 0
            for target in ("#nope", (tmp_path / "missing.md").resolve().as_uri(), "https://example.com",
                           (tmp_path / "pic.png").resolve().as_uri()):
                await app.action_follow(app.links.index(target))
                await pilot.pause()
            assert opened == ["https://example.com", str((tmp_path / "pic.png").resolve())]
            assert app.paths == [doc]  # errors and external links don't navigate away
            await pilot.press("backspace")  # empty history: no-op
            await pilot.pause()
            assert app.paths == [doc]
            lines_before = sum(len(w.lines) for w in doc_.children if hasattr(w, "lines"))
            await pilot.resize_terminal(50, 20)
            await pilot.pause()
            await pilot.pause()
            await pilot.pause()
            assert app.rendered_w == doc_.size.width
            assert sum(len(w.lines) for w in doc_.children if hasattr(w, "lines")) > lines_before  # re-wrapped
            for size in ((60, 20), (100, 30), (40, 15), (120, 40)):  # rapid resizes stay consistent
                await pilot.resize_terminal(*size)
            for _ in range(6):
                await pilot.pause()
            assert len([w for w in doc_.children if hasattr(w, "lines")]) == 1
        app2 = viewer_mod.viewer_app([empty])
        async with app2.run_test(size=(60, 20)) as pilot:
            await pilot.pause()
            await pilot.pause()
            assert not app2.heads
            await pilot.press("right_square_bracket", "j", "G", "space", "1")

    try:
        asyncio.run(drive())
    finally:
        viewer_mod.open_external = original


def test_viewer_multiple_files_and_nested_navigation(tmp_path):
    (tmp_path / "a.md").write_text("# A\n\n[to b](b.md#deep)\n", encoding="utf-8")
    (tmp_path / "b.md").write_text("# B\n\n" + "x\n\n" * 50 + "## Deep\n\n[to c](sub/c.md)\n", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "c.md").write_text("# C\n\n[up](../a.md)\n", encoding="utf-8")

    async def drive():
        app = viewer_mod.viewer_app([tmp_path / "a.md", tmp_path / "sub" / "c.md"])
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await pilot.pause()
            assert [h[2] for h in app.heads] == ["A", "C"]  # both files, one document
            await app.action_follow(next(i for i, l in enumerate(app.links) if l.endswith("b.md#deep")))
            await pilot.pause()
            await pilot.pause()
            assert app.paths[0].name == "b.md" and app.doc.scroll_y > 0  # opened at the anchor
            await app.action_follow(next(i for i, l in enumerate(app.links) if l.endswith("c.md")))
            await pilot.pause()
            await app.action_follow(next(i for i, l in enumerate(app.links) if l.endswith("a.md")))
            await pilot.pause()
            assert app.paths == [(tmp_path / "a.md").resolve()]
            for expect in ("c.md", "b.md", "a.md"):
                await pilot.press("backspace")
                await pilot.pause()
                assert app.paths[0].name == expect

    asyncio.run(drive())


# ── CLI edge cases in a real pseudo-terminal ───────────────────────────────
def test_cli_edge_cases(tmp_path):
    if sys.platform == "win32":
        return
    import subprocess
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    (tmp_path / "with space ü.md").write_text("# Spaced\n", encoding="utf-8")
    (tmp_path / "two.md").write_text("# Second\n", encoding="utf-8")
    (tmp_path / "bad.md").write_bytes(b"# Bad \xff\xfe bytes\n")
    code, out = pty_run(["-p", str(tmp_path / "with space ü.md"), str(tmp_path / "two.md"), str(tmp_path / "bad.md")])
    assert code == 0 and b"Spaced" in out and b"Second" in out and b"Bad" in out, out[-300:]
    r = subprocess.run([sys.executable, "-m", "mdview", str(tmp_path)], capture_output=True, env=env)
    assert r.returncode == 1 and b"not a file" in r.stderr
    r = subprocess.run([sys.executable, "-m", "mdview", "--version"], capture_output=True, env=env)
    assert r.returncode == 0 and r.stdout.strip()
    wide = tmp_path / "wide.md"
    wide.write_text("| " + " | ".join(f"long_column_name_{i}" for i in range(20)) + " |\n|" + "---|" * 20 + "\n",
                    encoding="utf-8")
    code, out = pty_run(["-p", str(wide)], keys=b"q")  # too wide to print: opens the viewer instead
    assert code == 0 and b"\x1b[?1049h" in out, out[-300:]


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
