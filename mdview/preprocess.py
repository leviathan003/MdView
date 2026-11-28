"""GitHub-flavoured extras rich doesn't do: math, HTML, task lists, alerts, footnotes, emoji, bare URLs,
standalone images → media blocks. Code spans and fences are left alone."""
import re

from markdown_it import MarkdownIt
from rich.emoji import Emoji

from mdview.mathtex import script_text, tex_inline

CODE_RE = re.compile(r"(?<!`)(`+)(?!`)(?:(?!\n[ \t]*\n).)+?(?<!`)\1(?!`)", re.S)
MATH_RE = re.compile(r"\]\([^)\n]*\)|<https?://[^>\n]*>|\\\$|\$\$(.+?)\$\$|\$(?=[^\s$])((?:\\.|[^$\\\n])+?)(?<=[^\s\\])\$(?!\d)", re.S)
URL_RE = re.compile(r"(?<![(<\"'=\[\w/])https?://[^\s<>()\[\]]*[^\s<>()\[\].,;:!?'\"*_]")
IMGLINE_RE = re.compile(r"^ {0,3}\[?!\[([^\]]*)\](?:\(\s*(?:<([^>\n]+)>|([^)\s]+))(?:\s+[\"'(][^\n]*?[\"')])?\s*\)"
                        r"|\[([^\]]*)\])(?:\]\([^)]*\))?[ \t]*$", re.M)  # ![a](src), ![a](<s p>), ![a][ref], [![a](src)](link)
REFDEF_RE = re.compile(r"^ {0,3}\[([^\]^][^\]]*)\]:\s*(?:<([^>\n]+)>|(\S+))", re.M)
NOTE_RE = re.compile(r"\[\^([^\]\s]+)\](?!:)")
ALERTS = dict(NOTE="ℹ️ Note", TIP="💡 Tip", IMPORTANT="❗ Important", WARNING="⚠️ Warning", CAUTION="🛑 Caution")
BLOCK_TAGS = ("p|div|center|details|figure|figcaption|table|thead|tbody|tfoot|tr|ul|ol|dl|dt|dd|section|article|"
              "header|footer|nav|main|aside|blockquote|picture|caption|address|hgroup")
INLINE_TAGS = "a|span|font|small|big|u|ins|mark|abbr|td|th|li|source|cite|q|var|samp|tt|nobr|wbr|label|time|colgroup|col"


def md_escape(s):
    return re.sub(r"([\\`*_\[\]<>|#~$!&])", r"\\\1", s)


def attr(tag, name):
    m = re.search(rf"\b{name}\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))", tag, re.I)
    return next((g for g in m.groups() if g is not None), "") if m else ""


def html(s):
    """Convert the HTML that READMEs use into markdown (rich would drop it)."""
    if "<" not in s:
        return s
    F = re.I | re.S
    dest = lambda src: f"<{src}>" if re.search(r"\s", src) else src
    s = re.sub(r"<pre\b[^>]*>(.*?)</pre\s*>", lambda m: "\n```\n" + re.sub(r"<[^>]+>", "", m[1]).strip("\n") + "\n```\n",
               s, flags=F)
    s = re.sub(r"<(video|audio)\b([^>]*)>(.*?)</\1\s*>",
               lambda m: f"\n![{m[1].lower()}]({dest(attr(m[2], 'src') or attr(m[3], 'src'))})\n", s, flags=F)
    s = re.sub(r"<(video|audio)\b([^>]*)>", lambda m: f"\n![{m[1].lower()}]({dest(attr(m[2], 'src'))})\n"
               if attr(m[2], "src") else "", s, flags=F)
    s = re.sub(r"<img\b([^>]*)>", lambda m: f"![{attr(m[1], 'alt')}]({dest(attr(m[1], 'src'))})" if attr(m[1], "src")
               else "", s, flags=F)
    s = re.sub(r"<a\b([^>]*)>(.*?)</a\s*>", lambda m: f"[{m[2].strip()}]({attr(m[1], 'href')})"
               if attr(m[1], "href") and m[2].strip() else m[2], s, flags=F)
    s = re.sub(r"<summary\b[^>]*>(.*?)</summary\s*>", lambda m: f"\n\n**▸ {m[1].strip()}**\n\n", s, flags=F)
    s = re.sub(r"<h([1-6])\b[^>]*>(.*?)</h\1\s*>", lambda m: f"\n\n{'#' * int(m[1])} {m[2].strip()}\n\n", s, flags=F)
    for tags, mark in (("b|strong", "**"), ("i|em", "*"), ("s|del|strike", "~~"), ("code|kbd2", "`")):
        s = re.sub(rf"<({tags})\b[^>]*>(.*?)</\1\s*>", lambda m: mark + m[2] + mark, s, flags=F)
    s = re.sub(r"<(sup|sub)>(.*?)</\1\s*>", lambda m: script_text(m[2], m[1]) or f"^({m[2]})", s, flags=F)
    s = "\n".join(re.sub(r"<br\s*/?>", " ", l, flags=re.I) if l.lstrip().startswith("|") else l for l in s.split("\n"))
    s = re.sub(r"<br\s*/?>[ \t]*(\n|$)", r"  \1", s, flags=re.I)
    s = re.sub(r"<br\s*/?>", "  \n", s, flags=re.I)
    s = re.sub(r"<hr\b[^>]*>", "\n\n---\n\n", s, flags=re.I)
    s = re.sub(r"<li\b[^>]*>", "\n- ", s, flags=re.I)
    s = re.sub(rf"</?(?:{BLOCK_TAGS})\b[^>]*>", "\n", s, flags=re.I)
    s = re.sub(r"</(?:td|th)\s*>", " ", s, flags=re.I)
    return re.sub(rf"</?(?:{INLINE_TAGS})\b[^>]*>", "", s, flags=re.I)


def math_sub(m):
    if m[1] is not None:
        return f"\n\n```math\n{m[1].strip()}\n```\n\n"
    if m[2] is not None:
        u = tex_inline(m[2])
        return f"*{md_escape(u)}*" if u else ""
    return m[0]


def inline(s, notes):
    s = MATH_RE.sub(math_sub, html(s))
    s = NOTE_RE.sub(lambda m: script_text(str(notes.get(m[1], m[1]))) or f"[{m[1]}]", s)
    return URL_RE.sub(lambda m: f"<{m[0]}>", Emoji.replace(s))


def outside_code(s, fn):
    out, pos = [], 0
    for m in CODE_RE.finditer(s):
        out += [fn(s[pos:m.start()]), m[0]]
        pos = m.end()
    return "".join(out + [fn(s[pos:])])


def transform(s, refs, notes):
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    s = re.sub(r"^[ \t]+(?=</?[a-zA-Z])", "", s, flags=re.M)
    s = re.sub(r"\$`([^`\n]+)`\$", lambda m: f"*{md_escape(tex_inline(m[1]))}*", s)
    s = outside_code(s, lambda part: inline(part, notes))
    s = re.sub(r"^(\s*(?:[-*+]|\d+[.)])\s+)\[([ xX])\](?=\s)", lambda m: m[1] + ("☑" if m[2] in "xX" else "☐"), s,
               flags=re.M)
    s = re.sub(r"^(\s*>\s*)\[!(\w+)\]\s*$", lambda m: f"{m[1]}**{ALERTS.get(m[2].upper(), m[2])}**", s, flags=re.M)
    s = re.sub(r"^\[\^([^\]]+)\]:[ \t]*", lambda m: f"- {script_text(str(notes.get(m[1], m[1]))) or m[1]} ", s,
               flags=re.M)
    def media(m):
        src = m[2] or m[3] or refs.get((m[4] or m[1]).strip().lower())
        return f"\n```mdview-media\n{src}\n{m[1]}\n```\n" if src else m[0]

    return IMGLINE_RE.sub(media, s)


def preprocess(text):
    text = text.replace("\r\n", "\n")
    if m := re.match(r"---\n(.*?\n)---\n", text, re.S):  # YAML front matter
        text = f"```yaml\n{m[1]}```\n" + text[m.end():]
    lines, spans, pos = text.splitlines(keepends=True), [], 0
    for tok in MarkdownIt("commonmark", {"maxNesting": 100}).enable("table").parse(text):
        if tok.type in ("fence", "code_block") and tok.map and tok.map[0] >= pos:
            spans += [("".join(lines[pos:tok.map[0]]), True), ("".join(lines[tok.map[0]:tok.map[1]]), False)]
            pos = tok.map[1]
    spans.append(("".join(lines[pos:]), True))
    refs = {m[1].strip().lower(): m[2] or m[3] for m in REFDEF_RE.finditer(text)}
    notes = {}  # footnotes are numbered in order of first reference, like GitHub
    for label in [m[1] for m in NOTE_RE.finditer(text)] + re.findall(r"^\[\^([^\]]+)\]:", text, re.M):
        notes.setdefault(label, len(notes) + 1)
    return "".join(transform(s, refs, notes) if live else s for s, live in spans)
