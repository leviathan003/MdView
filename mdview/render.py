"""Markdown → blocks of pre-rendered lines (rich Segments) or images, shared by printer and viewer."""
import io
import itertools
import re
import urllib.parse
from pathlib import Path

from markdown_it import MarkdownIt
from rich import box
from rich.cells import cell_len
from rich.console import Console, Group
from rich.markdown import CodeBlock, Heading, HorizontalRule, Markdown, TableElement
from rich.rule import Rule
from rich.segment import Segment, Segments
from rich.style import Style
from rich.text import Text

from mdview import graphics
from mdview.mathtex import tex
from mdview.media import cell_image, media_parts
from mdview.mermaid import mermaid_parts
from mdview.preprocess import preprocess

NUMERIC = re.compile(r"[\d\s.,:%+\-−±@/×eE]*\d[\d\s.,:%+\-−±@/×eE]*")
def parser():
    """markdown-it with tables and a nesting limit high enough for deeply nested lists and quotes."""
    return MarkdownIt("commonmark", {"maxNesting": 100}).enable("table")


SPECIAL = ("math", "mermaid", "mdview-media")
_hid = itertools.count()


BG = Style(color="#e0e0e0", bgcolor="#000000")  # light text on black, readable on any terminal theme


class LeftHeading(Heading):
    """h1 stays a centered title; every other heading is left-aligned. Tagged for the viewer's TOC."""
    def __rich_console__(self, console, options):
        self.text.stylize(Style(meta={"h": [next(_hid), int(self.tag[1]), self.text.plain]}))
        if self.tag == "h1":
            yield from super().__rich_console__(console, options)
            return
        self.text.justify = "left"
        if self.tag == "h2":
            yield Text("")
        yield self.text


class NumericTable(TableElement):
    """Boxed table; right-align all-number columns unless the markdown sets alignment."""
    def __rich_console__(self, console, options):
        for col in zip(*(r.cells for r in (self.body.rows if self.body else []))):
            if all(NUMERIC.fullmatch(c.content.plain.strip()) for c in col if c.content.plain.strip()):
                for c in col:
                    if c.justify == "default":
                        c.content.justify = "right"
        for table in super().__rich_console__(console, options):
            table.box = box.ROUNDED
            yield table


class Fence(CodeBlock):
    """Code fences; math / mermaid / media fences nested inside lists or quotes render here."""
    @classmethod
    def create(cls, markdown, token):
        el = super().create(markdown, token)
        el.base = markdown.base
        return el

    def __rich_console__(self, console, options):
        if self.lexer_name.lower() not in SPECIAL:
            yield from super().__rich_console__(console, options)
            return
        for p in fence_parts(self.lexer_name, str(self.text), self.base, options.max_width):
            yield from (cell_image(*p[1:]) if p[0] == "img" else centered(p[1], options.max_width, p[2]))


class Ruler(HorizontalRule):
    def __rich_console__(self, console, options):
        yield Rule(characters="─", style="#4e4e4e")


class MD(Markdown):
    elements = {**Markdown.elements, "heading_open": LeftHeading, "table_open": NumericTable, "fence": Fence,
                "hr": Ruler}

    def __init__(self, src, base):
        super().__init__(src)
        self.parsed = parser().enable("strikethrough").parse(src)  # deep nesting allowed
        self.base = base


def fence_parts(lang, code, base, width):
    lang = lang.lower()
    if lang == "math":
        lines = tex(code.strip(), flat=False)[0]
        return [("text", [Text(l, "italic #ffd787", no_wrap=True) for l in lines], True)]
    if lang == "mermaid":
        return mermaid_parts(code, base, width)
    src, _, alt = code.strip("\n").partition("\n")
    return media_parts(src.strip(), alt.strip(), base, width)


def centered(lines, width, center):
    w = max((l.cell_len for l in lines), default=0)
    pad = max(0, (width - w) // 2) if center else 0
    return [Text(" " * pad) + l for l in lines]


def chunks(text):
    """Yield (kind, source, token): top-level tables and special fences get their own natural width."""
    lines, pos = text.splitlines(keepends=True), 0
    for tok in parser().parse(text):
        if tok.level or not tok.map:
            continue
        lang = tok.info.strip().split(" ")[0].lower() if tok.type == "fence" else ""
        if tok.type != "table_open" and lang not in SPECIAL:
            continue
        start, end = tok.map
        if start > pos:
            yield "md", "".join(lines[pos:start]), None
        yield ("table" if tok.type == "table_open" else lang), "".join(lines[start:end]), tok
        pos = end
    if pos < len(lines):
        yield "md", "".join(lines[pos:]), None


def resolve(href, base):
    """Relative link → absolute file:// URI (keeps #fragment); URLs and #anchors stay as they are."""
    if not href or href.startswith("#") or re.match(r"[a-zA-Z][\w+.-]+:", href):
        return href
    path, _, frag = href.partition("#")
    uri = (base / urllib.parse.unquote(path)).resolve().as_uri()
    return uri + ("#" + frag if frag else "")


def render(text, width, base=Path(".")):
    """Markdown → (blocks, wide). Blocks: ("lines", [[Segment]]) or ("img", PIL image, cols, rows)."""
    blocks, wide = [], False
    blank = lambda line: not "".join(s.text for s in line).strip()

    def push(lines):
        if blocks and blocks[-1][0] == "lines":
            blocks[-1][1].extend(lines)
        else:
            blocks.append(("lines", lines))

    def add(renderable, w, gap):
        """Render into padded lines; chunks are separated by exactly one blank line."""
        con = Console(file=io.StringIO(), width=w, color_system="truecolor", force_terminal=True)
        lines = con.render_lines(renderable, con.options, style=BG, pad=True)
        lines = [[Segment(s.text, s.style.update_link(resolve(s.style.link, base)), s.control)
                  if s.style and s.style.link else s for s in line] for line in lines]
        if gap:
            while lines and blank(lines[0]):
                lines.pop(0)
            if blocks:
                lines.insert(0, [Segment(" " * w, BG)])
        push(lines)

    for kind, src, tok in chunks(preprocess(text)):
        if not src.strip():
            continue
        if kind == "md":
            add(MD(src, base), width, True)
        elif kind == "table":
            probe = Console(file=io.StringIO(), width=10_000, color_system=None)
            probe.print(MD(src, base))
            w = max([width] + [cell_len(l.rstrip()) for l in probe.file.getvalue().splitlines()])
            wide |= w > width
            add(MD(src, base), w, True)
        else:
            for k, p in enumerate(fence_parts(kind, tok.content, base, width)):
                if p[0] == "img":
                    if k == 0 and blocks:
                        push([[Segment(" " * width, BG)]])
                    blocks.append(p)
                    continue
                w = max([width] + [l.cell_len for l in p[1]])
                wide |= w > width
                add(Group(*centered(p[1], w, p[2])), w, k == 0)
    for b in blocks:  # no trailing blank lines at the end of the document
        while b is blocks[-1] and b[0] == "lines" and b[1] and blank(b[1][-1]):
            b[1].pop()
    return blocks, wide


def render_files(paths, width):
    blocks, wide = [], False
    for p in paths:
        p = Path(p)
        b, w = render(p.read_text(encoding="utf-8-sig", errors="replace"), width, p.resolve().parent)
        blocks += b
        wide |= w
    return blocks, wide


def print_blocks(blocks, console=None, engine=None):
    """Print rendered blocks; images use `engine` (default: whatever the terminal supports)."""
    con = console or Console(highlight=False)
    if engine is None and any(b[0] == "img" for b in blocks):
        engine = graphics.detect()
    for b in blocks:
        if b[0] == "img":
            if engine == "mdterm":  # send the picture, then the cells mdterm paints it into
                im, cols, rows = b[1:]
                iid = graphics.image_id(im, cols, rows)
                segs = [graphics.control(graphics.transmit(im, cols, rows, iid))]
                for row in graphics.placeholder_rows(iid, cols, rows, BG.bgcolor):
                    segs += row + [Segment(" " * max(0, con.width - cols), BG), Segment.line()]
                con.print(Segments(segs), soft_wrap=True, end="")
            elif engine in ("kitty", "iterm", "sixel"):
                con.print(graphics.Picture(*b[1:], engine, BG), soft_wrap=True)
            elif engine != "off":
                for t in cell_image(*b[1:], engine):  # fill the rest of the row so the terminal's background never shows
                    t.append(" " * max(0, con.width - b[2]), BG)
                    con.print(t, soft_wrap=True)
            continue
        segs = []
        for line in b[1]:
            for s in line:  # #anchors only mean something inside the viewer
                st = s.style.update_link(None) if s.style and s.style.link and s.style.link.startswith("#") else s.style
                segs.append(Segment(s.text, st, s.control))
            segs.append(Segment.line())
        con.print(Segments(segs), soft_wrap=True)
    return 0


def render_text_lines(texts):
    con = Console(file=io.StringIO(), width=max(t.cell_len for t in texts), force_terminal=True)
    return [con.render_lines(t, con.options, style=BG, pad=True)[0] for t in texts]
