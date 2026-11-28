"""Mermaid → ASCII/Unicode drawings (any terminal); mmdc PNG or source box for the rest."""
import hashlib
import itertools
import re
import shutil
import subprocess
from collections import defaultdict
from datetime import datetime, timedelta

from rich.cells import cell_len as _cl
from rich.style import Style
from rich.text import Text

from mdview import PALETTE, STYLE, cache_dir

U, D, L, R = 1, 2, 4, 8
BITS = {U | D: "│", L | R: "─", D | R: "╭", D | L: "╮", U | R: "╰", U | L: "╯", U | D | R: "├", U | D | L: "┤",
        L | R | D: "┬", L | R | U: "┴", 15: "┼", U: "│", D: "│", L: "─", R: "─"}
CORNERS = {"rect": "┌┐└┘", "round": "╭╮╰╯", "diamond": "╱╲╲╱"}
SEP = "\x00sep"


class Canvas:
    def __init__(self):
        self.bits, self.ch, self.st = defaultdict(int), {}, {}

    def line(self, a, b):
        (r0, c0), (r1, c1) = a, b
        if r0 == r1:
            lo, hi = sorted((c0, c1))
            for c in range(lo, hi + 1):
                self.bits[r0, c] |= (L if c > lo else 0) | (R if c < hi else 0)
        else:
            lo, hi = sorted((r0, r1))
            for r in range(lo, hi + 1):
                self.bits[r, c0] |= (U if r > lo else 0) | (D if r < hi else 0)

    def put(self, r, c, s, style="node"):
        for ch in s:
            self.ch[r, c], self.st[r, c] = ch, style
            if _cl(ch) == 2:  # wide char: its second cell prints nothing
                c += 1
                self.ch[r, c], self.st[r, c] = "", style
            c += 1

    def text(self):
        cells = set(self.ch) | {k for k, v in self.bits.items() if v}
        if not cells:
            return []
        rows, cols = max(r for r, _ in cells) + 1, max(c for _, c in cells) + 1
        out = []
        for r in range(rows):
            t = Text(no_wrap=True, overflow="ignore")
            for c in range(cols):
                if (r, c) in self.ch:
                    t.append(self.ch[r, c], STYLE[self.st[r, c]])
                else:
                    t.append(BITS.get(self.bits.get((r, c), 0), " "), STYLE["edge"])
            t.rstrip()
            out.append(t)
        return out


def draw_graph(nodes, edges, d="TD"):
    """Layered graph drawing. nodes: {id: (lines, shape)}; edges: [(a, b, label, head_at_b, head_at_a)]."""
    d = {"TB": "TD"}.get(d, d) if d in ("TD", "TB", "BT", "LR", "RL") else "TD"
    vert = d in ("TD", "BT")
    edges = [e for e in edges if e[0] != e[1] and e[0] in nodes and e[1] in nodes]
    order = list(nodes)
    out = defaultdict(list)
    for i, e in enumerate(edges):
        out[e[0]].append(i)
    state, rev = {}, set()

    def dfs(n):  # edges pointing back into the DFS stack get reversed to break cycles
        state[n] = 1
        for i in out[n]:
            m = edges[i][1]
            if state.get(m) == 1:
                rev.add(i)
            elif m not in state:
                dfs(m)
        state[n] = 2

    for n in order:
        if n not in state:
            dfs(n)
    E = [(e[1], e[0]) if i in rev else (e[0], e[1]) for i, e in enumerate(edges)]
    layer = dict.fromkeys(order, 0)
    for _ in order:
        changed = False
        for u, v in E:
            if layer[v] <= layer[u]:
                layer[v], changed = layer[u] + 1, True
        if not changed:
            break
    back = {n for i in rev for n in edges[i][:2]}
    lines = {n: list(nodes[n][0]) + ([""] if not vert and n in back else []) for n in order}
    size = {n: (max(map(_cl, ls), default=1) + 4, len(ls) + 2) for n, ls in lines.items()}
    segs = []
    for i, (u, v) in enumerate(E):
        chain = [u] + [("·", i, k) for k in range(layer[u] + 1, layer[v])] + [v]
        for k, n in enumerate(chain[1:-1], layer[u] + 1):
            layer[n], size[n] = k, (1, 1)
        segs += [(chain[j], chain[j + 1], i) for j in range(len(chain) - 1)]
    nl = max(layer.values()) + 1
    layers = [[n for n in layer if layer[n] == k] for k in range(nl)]
    preds, succs = defaultdict(list), defaultdict(list)
    for u, v, _ in segs:
        succs[u].append(v)
        preds[v].append(u)
    pos = {}

    def index():
        pos.update({n: j for lay in layers for j, n in enumerate(lay)})

    index()
    for _ in range(4):  # barycenter ordering to reduce crossings
        for ks, nb in ((range(1, nl), preds), (range(nl - 2, -1, -1), succs)):
            for k in ks:
                layers[k].sort(key=lambda n: sum(pos[m] for m in nb[n]) / len(nb[n]) if nb[n] else pos[n])
                index()
    dummy = lambda n: isinstance(n, tuple)
    cs = lambda n: size[n][0] if vert else size[n][1]
    ms = lambda n: size[n][1] if vert else size[n][0]
    gap = 3 if vert else 1
    cpos = {}

    def place(lay, want):
        x = -10 ** 9
        for n in lay:
            cpos[n] = max(round(want(n)) - (cs(n) - 1) // 2, x)
            x = cpos[n] + cs(n) + gap

    for lay in layers:
        place(lay, lambda n: 0)
    mid = lambda n: cpos[n] + (cs(n) - 1) // 2  # same column the edges attach to
    for ks, nb in ((range(1, nl), preds), (range(nl - 2, -1, -1), succs), (range(1, nl), preds)):
        for k in ks:
            place(layers[k], lambda n: sum(mid(m) for m in nb[n]) / len(nb[n]) if nb[n] else mid(n))
    lo = min(cpos.values())
    cpos = {n: c - lo for n, c in cpos.items()}

    def port(n, b):
        if dummy(n):
            return cpos[n]
        return cpos[n] + (cs(n) - 2 if b else (cs(n) - 1) // 2)  # back-edges use the far side

    head_v = lambda i: edges[i][4] if i in rev else edges[i][3]
    head_u = lambda i: edges[i][3] if i in rev else edges[i][4]
    tmain = [max([ms(n) for n in lay if not dummy(n)] or [1]) for lay in layers]
    bands = []
    for k in range(nl - 1):
        group = defaultdict(list)
        for u, v, i in segs:
            if layer[u] == k:
                group[(u, port(u, i in rev))].append((v, port(v, i in rev), i))
        tracks, ends = {}, []
        span = lambda g: (min([g[1]] + [p for _, p, _ in group[g]]), max([g[1]] + [p for _, p, _ in group[g]]))
        for g in sorted(group, key=span):
            a, b = span(g)
            t = next((j for j, e in enumerate(ends) if e < a - 1), len(ends))
            ends[t:t + 1] = [b]
            tracks[g] = t
        labs = [_cl(edges[i][2]) for g in group for v, _, i in group[g] if not dummy(v) and edges[i][2]]
        labw = (1 if vert else max(labs) + 2) if labs else 0
        bands.append((group, tracks, len(ends) or 1, 1, labw))
    lstart, bstart, m = [], [], 0
    for k in range(nl):
        lstart.append(m)
        m += tmain[k]
        if k < nl - 1:
            bstart.append(m)
            m += bands[k][2] + bands[k][3] + bands[k][4] + 1
    M = m - 1

    def S(mm, c):
        mm = M - mm if d in ("BT", "RL") else mm
        return (mm, c) if vert else (c, mm)

    fwd = {"TD": "▼", "BT": "▲", "LR": "►", "RL": "◄"}[d]
    bwd = {"▼": "▲", "▲": "▼", "►": "◄", "◄": "►"}[fwd]
    cv = Canvas()
    for n, k in layer.items():
        if dummy(n):
            cv.line(S(lstart[k], cpos[n]), S(lstart[k] + tmain[k] - 1, cpos[n]))
            continue
        a, b = S(lstart[k], cpos[n]), S(lstart[k] + ms(n) - 1, cpos[n] + cs(n) - 1)
        r0, r1 = sorted((a[0], b[0]))
        c0, c1 = sorted((a[1], b[1]))
        for p, q in (((r0, c0), (r0, c1)), ((r1, c0), (r1, c1)), ((r0, c0), (r1, c0)), ((r0, c1), (r1, c1))):
            cv.line(p, q)
        for (r, c), ch in zip(((r0, c0), (r0, c1), (r1, c0), (r1, c1)), CORNERS.get(nodes[n][1], CORNERS["rect"])):
            cv.put(r, c, ch, "edge")
        for j, text in enumerate(lines[n]):
            if text == SEP:
                cv.put(r0 + 1 + j, c0, "├" + "─" * (c1 - c0 - 1) + "┤", "edge")
            else:
                cv.put(r0 + 1 + j, c0 + 1 + (c1 - c0 - 1 - _cl(text)) // 2, text, "node")
    for k, (group, tracks, nt, stub, labw) in enumerate(bands):
        for (u, pu), targets in group.items():
            tm = bstart[k] + stub + tracks[(u, pu)]
            uend = lstart[k] + (tmain[k] if dummy(u) else ms(u)) - 1
            cv.line(S(uend, pu), S(tm, pu))
            for v, pv, i in targets:
                last, vstart = not dummy(v), lstart[k + 1]
                cv.line(S(tm, pu), S(tm, pv))
                cv.line(S(tm, pv), S(vstart - (last and bool(head_v(i))), pv))
                if last and head_v(i):
                    cv.put(*S(vstart - 1, pv), fwd, "edge")
                if not dummy(u) and head_u(i):
                    cv.put(*S(uend + 1, pu), bwd, "edge")
                if last and edges[i][2]:
                    lm = bstart[k] + stub + nt
                    if vert:
                        cv.put(S(lm, pv)[0], pv + 1, edges[i][2], "label")
                    else:
                        cols = sorted((S(lm, pv)[1], S(lm + labw - 1, pv)[1]))
                        cv.put(pv, cols[0] + 1, edges[i][2], "label")
    return cv.text()


NODE_RE = re.compile(r"\s*(\w+)(?:(\(\(|\(\[|\[\[|\[\(|\{\{|\[/|\[\\|\[|\(|\{|>)(.*?)"
                     r"(\)\)|\]\)|\]\]|\)\]|\}\}|/\]|\\\]|\]|\)|\}))?(?::::[\w-]+)?")
EDGE_RE = re.compile(r"\s*(<?)(?:(?:--|==|-\.)\s+([^|]+?)\s+)?(-{2,}|={2,}|-?\.+-?|~{3,})(>|[ox](?=\s))?"
                     r"\s*(?:\|([^|]*)\|)?\s*")
SHAPE = {"((": "round", "([": "round", "(": "round", "[(": "round", "{": "diamond", "{{": "diamond"}


def clean(label):
    label = re.sub(r"fa:fa-[\w-]+\s*", "", label.strip().strip('"').strip("`"))
    label = re.sub(r"\*\*|__|</?\w+>(?<!<br>)", "", label)
    return [l.strip() for l in re.split(r"<br\s*/?>|\\n", label, flags=re.I)] or [""]


def flowchart(lines, raw):
    words = lines[0].split()
    d = words[1].upper() if len(words) > 1 else "TD"
    nodes, edges = {}, []

    def node(s, p):
        m = NODE_RE.match(s, p)
        if not m:
            return None, p
        if m[2]:
            nodes[m[1]] = (clean(m[3]), SHAPE.get(m[2], "rect"))
        else:
            nodes.setdefault(m[1], ([m[1]], "rect"))
        return m[1], m.end()

    def group(s, p):
        ids = []
        while True:
            n, p = node(s, p)
            if not n:
                return ids, p
            ids.append(n)
            m = re.match(r"\s*&\s*", s[p:])
            if not m:
                return ids, p
            p += m.end()

    for stmt in (s.strip() for l in lines[1:] for s in l.split(";")):
        if not stmt or re.match(r"(subgraph|end|classDef|class|style|linkStyle|click|direction)\b", stmt):
            if stmt.startswith("direction"):
                d = (stmt.split() + ["TD"])[1].upper()
            continue
        cur, p = group(stmt, 0)
        while cur:
            m = EDGE_RE.match(stmt, p)
            if not m or m.end() == p:
                break
            nxt, p = group(stmt, m.end())
            if not nxt:
                break
            if not m[3].startswith("~"):
                label = (m[2] or m[5] or "").strip().strip('"')
                edges += [(a, b, label, bool(m[4]), bool(m[1])) for a in cur for b in nxt]
            cur = nxt
    return draw_graph(nodes, edges, d)


def state_diagram(lines, raw):
    nodes, edges, d, in_note = {}, [], "TD", False

    def nid(s, side):
        if s == "[*]":
            key = "[*]" + "se"[side]
            nodes.setdefault(key, (["●" if side == 0 else "◉"], "round"))
            return key
        nodes.setdefault(s, ([s], "round"))
        return s

    for l in lines[1:]:
        if in_note:
            in_note = not l.startswith("end note")
            continue
        if l.startswith("note"):
            in_note = ":" not in l
            continue
        if l.startswith("direction"):
            d = (l.split() + ["TD"])[1].upper()
        elif m := re.match(r"(\S+)\s*-->\s*(\S+?)\s*(?::\s*(.*))?$", l):
            edges.append((nid(m[1], 0), nid(m[2], 1), m[3] or "", True, False))
        elif m := re.match(r'state\s+"([^"]+)"\s+as\s+(\w+)', l):
            nodes[m[2]] = ([m[1]], "round")
        elif m := re.match(r"state\s+(\w+)\s*(?:<<(\w+)>>)?", l):
            kind = m[2] or ""
            nodes[m[1]] = (["◆"], "diamond") if kind == "choice" else (["━━━"], "rect") if kind in (
                "fork", "join") else nodes.get(m[1], ([m[1]], "round"))
        elif m := re.match(r"(\w+)\s*:\s*(.+)$", l):
            nodes[m[1]] = ([m[1], m[2]], "round")
    return draw_graph(nodes, edges, d)


REL_RE = re.compile(r'(\w+)\s*(?:"[^"]*"\s*)?(<\|--|<\|\.\.|\*--|o--|<--|<\.\.|--\|>|\.\.\|>|--\*|--o|-->|\.\.>|--|\.\.)'
                    r'\s*(?:"[^"]*"\s*)?(\w+)\s*(?::\s*(.*))?$')


def class_diagram(lines, raw):
    members, edges, cur, d = {}, [], None, "TD"

    def cls(n):
        n = n.split("~")[0]
        members.setdefault(n, [])
        return n

    for l in lines[1:]:
        if cur:
            if l.startswith("}"):
                cur = None
            else:
                members[cur].append(l)
        elif l.startswith("direction"):
            d = (l.split() + ["TD"])[1].upper()
        elif m := re.match(r"class\s+([\w~]+)\s*(\{)?", l):
            c = cls(m[1])
            cur = c if m[2] else None
        elif m := REL_RE.match(l):
            a, b, op = cls(m[1]), cls(m[3]), m[2]
            edges.append((a, b, m[4] or "", op[-1] in ">*o" and op not in ("--", ".."), op[0] in "<*o"))
        elif m := re.match(r"(\w+)\s*:\s*(.+)$", l):
            members[cls(m[1])].append(m[2])
    nodes = {c: ([c] + ([SEP] + ms if ms else []), "rect") for c, ms in members.items()}
    return draw_graph(nodes, edges, d)


def er_diagram(lines, raw):
    card = {"||": "1", "|o": "0..1", "o|": "0..1", "}|": "1..*", "|{": "1..*", "}o": "0..*", "o{": "0..*"}
    attrs, edges, cur = {}, [], None
    for l in lines[1:]:
        if cur:
            if l.startswith("}"):
                cur = None
            else:
                p = l.split()
                attrs[cur].append(f"{p[1]}: {p[0]}" + (f" {p[2]}" if len(p) > 2 and p[2] in ("PK", "FK", "UK") else "")
                                  if len(p) > 1 else l)
        elif m := re.match(r"([\w-]+)\s*\{", l):
            cur = m[1]
            attrs.setdefault(cur, [])
        elif m := re.match(r'([\w-]+)\s+([|}o][|o])(?:--|\.\.)([|o][|{o])\s+([\w-]+)\s*:\s*"?([^"]*)"?', l):
            attrs.setdefault(m[1], [])
            attrs.setdefault(m[4], [])
            edges.append((m[1], m[4], f"{m[5]} {card.get(m[2], '?')}:{card.get(m[3], '?')}".strip(), False, False))
    nodes = {e: ([e] + ([SEP] + a if a else []), "rect") for e, a in attrs.items()}
    return draw_graph(nodes, edges, "TD")


def sequence(lines, raw):
    parts, events, auto = {}, [], False

    def p(x):
        x = x.strip()
        parts.setdefault(x, x)
        return x

    for l in lines[1:]:
        if m := re.match(r"(?:participant|actor)\s+(.+?)(?:\s+as\s+(.+))?$", l):
            parts[m[1]] = m[2] or m[1]
        elif l.startswith("autonumber"):
            auto = True
        elif m := re.match(r"(.+?)\s*(<<)?(--?)(>>|>|x|\))\s*[+-]?\s*(.+?)\s*:\s*(.*)$", l):
            events.append(("msg", p(m[1]), p(m[5]), m[6], m[3] == "--", m[4], bool(m[2])))
        elif m := re.match(r"note\s+(left of|right of|over)\s+([^:]+?)\s*:\s*(.*)$", l, re.I):
            events.append(("note", m[1].lower(), [p(x) for x in m[2].split(",")], m[3]))
        elif m := re.match(r"(loop|alt|opt|par|critical|break|rect|box|else|and|option)\b\s*(.*)", l):
            events.append(("frame", m[1], m[2]))
        elif l == "end":
            events.append(("end",))
    if not parts:
        return []
    ids = list(parts)
    n, at = len(ids), {x: k for k, x in enumerate(ids)}
    w = [_cl(parts[x]) + 4 for x in ids]
    c = [w[0] // 2]
    for k in range(1, n):
        c.append(c[-1] + (w[k - 1] + 1) // 2 + w[k] // 2 + 3)
    need, num = [], 0
    for e in events:
        if e[0] == "msg":
            num += 1
            a, b = at[e[1]], at[e[2]]
            txt = (f"{num}. " if auto else "") + e[3]
            need.append((a, a + 1, _cl(txt) + 8) if a == b else (min(a, b), max(a, b), _cl(txt) + 4))
        elif e[0] == "note" and len(e[2]) > 1:
            need.append((at[e[2][0]], at[e[2][-1]], _cl(e[3]) + 2))
    extra = 0
    for lo, hi, k in sorted(need, key=lambda x: x[1]):
        if hi >= n:
            extra = max(extra, k)
        elif c[hi] - c[lo] < k:
            for j in range(hi, n):
                c[j] += k - (c[hi] - c[lo])
    W = max(c[-1] + (w[-1] + 1) // 2, c[-1] + extra)
    cv = Canvas()

    def heads(r, bottom):
        for k, x in enumerate(ids):
            x0 = c[k] - w[k] // 2
            cv.put(r, x0, "╭" + "─" * (w[k] - 2) + "╮", "edge")
            cv.put(r + 1, x0, f"│ {parts[x]} │", "node")
            cv.put(r + 1, x0, "│", "edge")
            cv.put(r + 1, x0 + w[k] - 1, "│", "edge")
            cv.put(r + 2, x0, "╰" + "─" * (w[k] - 2) + "╯", "edge")
            cv.put(r if bottom else r + 2, c[k], "┴" if bottom else "┬", "edge")

    heads(0, False)
    row, num = 3, 0
    for e in events:
        if e[0] == "msg":
            num += 1
            a, b = at[e[1]], at[e[2]]
            txt = (f"{num}. " if auto else "") + e[3]
            lc = "┄" if e[4] else "─"
            hr, hl = {">>": ("►", "◄"), "x": ("×", "×"), ")": ("›", "‹"), ">": (lc, lc)}[e[5]]
            if a == b:
                cv.put(row, c[a] + 2, txt, "label")
                cv.put(row + 1, c[a], "├" + lc * 3 + "╮", "edge")
                cv.put(row + 2, c[a] + 1, hl + lc * 2 + "╯", "edge")
                row += 3
                continue
            lo, hi = sorted((c[a], c[b]))
            cv.put(row, max(lo + 1, (lo + hi) // 2 - _cl(txt) // 2), txt, "label")
            cv.put(row + 1, lo + 1, lc * (hi - lo - 1), "edge")
            cv.put(row + 1, c[a], "├" if a < b else "┤", "edge")
            cv.put(row + 1, hi - 1 if a < b else lo + 1, hr if a < b else hl, "edge")
            if e[6]:
                cv.put(row + 1, lo + 1 if a < b else hi - 1, hl if a < b else hr, "edge")
            row += 2
        elif e[0] == "note":
            ks = [at[x] for x in e[2]]
            tw = _cl(e[3]) + 4
            if e[1] == "left of":
                x0 = c[ks[0]] - tw - 1
            elif e[1] == "right of":
                x0 = c[ks[0]] + 2
            else:
                x0 = (c[min(ks)] + c[max(ks)]) // 2 - tw // 2
                tw = max(tw, c[max(ks)] - c[min(ks)] + 4)
                x0 = min(x0, c[min(ks)] - 2)
            x0 = max(0, x0)
            cv.put(row, x0, "┌" + "─" * (tw - 2) + "┐", "note")
            cv.put(row + 1, x0, "│ " + e[3].ljust(tw - 4) + " │", "note")
            cv.put(row + 2, x0, "└" + "─" * (tw - 2) + "┘", "note")
            row += 3
        elif e[0] == "frame":
            s = f"╶─[{e[1]}] {e[2]} " if e[2] else f"╶─[{e[1]}] "
            cv.put(row, 0, s + "┄" * max(0, W - _cl(s)), "frame")
            row += 1
        else:
            cv.put(row, 0, "╶" + "┄" * (W - 1), "frame")
            row += 1
    for r in range(3, row):
        for x in c:
            if (r, x) not in cv.ch:
                cv.put(r, x, "│", "edge")
    heads(row, True)
    return cv.text()


def _rows(items):
    return [Text.assemble(*it, no_wrap=True) if isinstance(it, tuple) else Text(it, no_wrap=True)
            for it in items]


def pie(lines, raw):
    title = re.sub(r"^pie\s*(showData)?\s*(title)?\s*", "", lines[0]).strip()
    show = "showData" in lines[0]
    items = []
    for l in lines[1:]:
        if l.startswith("showData"):
            show = True
        elif l.startswith("title"):
            title = l[5:].strip()
        elif m := re.match(r'"([^"]+)"\s*:\s*([\d.]+)', l):
            items.append((m[1], float(m[2])))
    if not items:
        return []
    total, top = sum(v for _, v in items) or 1, max(v for _, v in items) or 1
    lw = max(_cl(k) for k, _ in items)
    out = [((title, "bold"),)] if title else []
    for j, (k, v) in enumerate(items):
        val = f"  {v:g}" if show else ""
        out.append((k.ljust(lw) + "  ", ("█" * max(1, round(v / top * 32)), PALETTE[j % len(PALETTE)]),
                    (" " * (32 - max(1, round(v / top * 32))), ""),
                    (f" {v / total:6.1%}{val}", STYLE["dim"])))
    return _rows(out)


def gantt(lines, raw):
    fmt, title, rows, ids, last = "%Y-%m-%d", "", [], {}, None
    conv = lambda f: re.sub("YYYY|YY|MM|DD|HH|mm|ss", lambda m: {"YYYY": "%Y", "YY": "%y", "MM": "%m", "DD": "%d",
                                                                   "HH": "%H", "mm": "%M", "ss": "%S"}[m[0]], f)

    def date(s):
        try:
            return datetime.strptime(s.strip(), fmt)
        except ValueError:
            return None

    def dur(s):
        m = re.fullmatch(r"([\d.]+)\s*([dwhm]|ms|s)", s.strip())
        k = {"d": "days", "w": "weeks", "h": "hours", "m": "minutes", "s": "seconds", "ms": "milliseconds"}
        return timedelta(**{k[m[2]]: float(m[1])}) if m else None

    for l in lines[1:]:
        if l.startswith("dateFormat"):
            fmt = conv(l.split(None, 1)[1])
        elif l.startswith("title"):
            title = l[5:].strip()
        elif l.startswith("section"):
            rows.append(("section", l[7:].strip()))
        elif ":" in l and not re.match(r"(axisFormat|excludes|todayMarker|tickInterval|weekday|includes)\b", l):
            name, spec = l.split(":", 1)
            ps = [x.strip() for x in spec.split(",")]
            tags = [x for x in ps if x in ("done", "active", "crit", "milestone")]
            rest = [x for x in ps if x not in tags]
            tid = rest.pop(0) if len(rest) == 3 else None
            s, e = (rest + [None])[:2] if len(rest) == 2 else (None, rest[0] if rest else "1d")
            start = None
            if s and s.startswith("after"):
                start = max([ids[x] for x in s.split()[1:] if x in ids] or [last or datetime.now()])
            elif s:
                start = date(s)
            start = start or last or datetime.now()
            end = date(e) if e else None
            end = end or start + (dur(e or "") or timedelta(days=1))
            rows.append(("task", name.strip(), start, end, tags))
            if tid:
                ids[tid] = end
            last = end
    tasks = [r for r in rows if r[0] == "task"]
    if not tasks:
        return []
    t0, t1 = min(r[2] for r in tasks), max(r[3] for r in tasks)
    span, W = (t1 - t0).total_seconds() or 1, 40
    nw = max(_cl(r[1]) for r in rows) + 2
    out = [((title, "bold"),)] if title else []
    out.append((" " * (nw + 2), (f"{t0:%Y-%m-%d}".ljust(W - 10) + f"{t1:%Y-%m-%d}", STYLE["dim"])))
    for r in rows:
        if r[0] == "section":
            out.append(((r[1], "bold " + STYLE["frame"]),))
            continue
        a = round((r[2] - t0).total_seconds() / span * W)
        b = max(a + 1, round((r[3] - t0).total_seconds() / span * W))
        col = "#d75f5f" if "crit" in r[4] else "#808080" if "done" in r[4] else "#5fafd7" if "active" in r[4] else "#5f87d7"
        bar = "◆" if "milestone" in r[4] else "█" * (b - a)
        out.append(("  " + r[1].ljust(nw), ("│" + " " * a, STYLE["dim"]), (bar, col),
                    (" " * max(0, W - a - _cl(bar)) + "│", STYLE["dim"])))
    return _rows(out)


def mindmap(lines, raw):
    items = []
    for l in raw[1:]:
        t = l.strip()
        if not t or t.startswith("::") or t.startswith("%%"):
            continue
        m = re.match(r"\w*\s*(?:\(\(|\)\)|\{\{|\[|\(|\))(.*?)(?:\)\)|\(\(|\}\}|\]|\)|\()$", t)
        items.append((len(l) - len(l.lstrip()), clean(m[1] if m else t)[0]))
    if not items:
        return []
    out, stack = [((items[0][1], "bold"),)], []
    levels = sorted({ind for ind, _ in items[1:]})
    flat = [(levels.index(ind), txt) for ind, txt in items[1:]]
    for j, (lv, txt) in enumerate(flat):
        last = all(l2 < lv for l2, _ in itertools.takewhile(lambda x: x[0] >= lv, flat[j + 1:])) and not any(
            l2 == lv for l2, _ in itertools.takewhile(lambda x: x[0] >= lv, flat[j + 1:]))
        del stack[lv:]
        prefix = "".join("    " if s else "│   " for s in stack)
        out.append(((prefix + ("└── " if last else "├── "), STYLE["edge"]), (txt, "")))
        stack.append(last)
    return _rows(out)


def timeline(lines, raw):
    out = []
    for l in lines[1:]:
        if l.startswith("title"):
            out.append(((l[5:].strip(), "bold"),))
        elif l.startswith("section"):
            out.append(((l[7:].strip(), "bold " + STYLE["frame"]),))
        elif l.startswith(":") and out:
            out.append(((" " * 6 + "· ", STYLE["edge"]), l[1:].strip()))
        else:
            period, *evs = [x.strip() for x in l.split(":")]
            out.append((("● ", STYLE["edge"]), (period, STYLE["label"]), ("  " + " · ".join(evs), "")))
    return _rows(out)


def journey(lines, raw):
    out = []
    for l in lines[1:]:
        if l.startswith("title"):
            out.append(((l[5:].strip(), "bold"),))
        elif l.startswith("section"):
            out.append(((l[7:].strip(), "bold " + STYLE["frame"]),))
        elif m := re.match(r"(.+?)\s*:\s*(\d+)\s*(?::\s*(.*))?$", l):
            k = min(5, int(m[2]))
            out.append(("  " + m[1].ljust(24), ("★" * k + "☆" * (5 - k), "#d7af5f"), ("  " + (m[3] or ""), STYLE["dim"])))
    return _rows(out)


def gitgraph(lines, raw):
    out, cur, n = [], "main", 0
    for l in lines[1:]:
        w = l.split()
        if w[0] == "commit":
            n += 1
            cid = re.search(r'id:\s*"([^"]+)"', l)
            tag = re.search(r'tag:\s*"([^"]+)"', l)
            out.append((("● ", PALETTE[hash(cur) % len(PALETTE)]), cid[1] if cid else f"commit {n}",
                        (f"  ({cur})", STYLE["dim"]), (f"  🏷 {tag[1]}" if tag else "", STYLE["label"])))
        elif w[0] == "branch" and len(w) > 1:
            cur = w[1]
            out.append((("├─⎇ ", STYLE["edge"]), (cur, STYLE["label"])))
        elif w[0] in ("checkout", "switch") and len(w) > 1:
            cur = w[1]
            out.append((("│ ↳ ", STYLE["dim"]), (cur, STYLE["dim"])))
        elif w[0] == "merge" and len(w) > 1:
            out.append((("◆ ", STYLE["frame"]), f"merge {w[1]} → {cur}"))
        elif w[0] == "cherry-pick":
            out.append((("◇ ", STYLE["frame"]), l))
    return _rows(out)


MERMAID = {"graph": flowchart, "flowchart": flowchart, "stateDiagram": state_diagram,
           "stateDiagram-v2": state_diagram, "classDiagram": class_diagram, "classDiagram-v2": class_diagram,
           "erDiagram": er_diagram, "sequenceDiagram": sequence, "pie": pie, "gantt": gantt, "mindmap": mindmap,
           "timeline": timeline, "journey": journey, "gitGraph": gitgraph}


def mermaid_live(src):
    import base64, json, zlib
    state = json.dumps({"code": src, "mermaid": '{"theme": "dark"}', "autoSync": True, "updateDiagram": True})
    return "https://mermaid.live/view#pako:" + base64.urlsafe_b64encode(zlib.compress(state.encode(), 9)).decode().rstrip("=")


def mermaid_parts(src, base, width):
    raw = src.split("\n")
    if raw and raw[0].strip() == "---":  # front matter (title/config)
        end = next((k for k in range(1, len(raw)) if raw[k].strip() == "---"), 0)
        raw = raw[end + 1:]
    raw = [l for l in raw if l.strip() and not l.strip().startswith("%%")]
    lines = [l.strip() for l in raw]
    kind = lines[0].split()[0] if lines else ""
    link = Text("open in mermaid.live ↗", Style(color=STYLE["dim"], italic=True, link=mermaid_live(src)))
    try:
        out = MERMAID[kind](lines, raw) if kind in MERMAID else []
    except Exception:  # malformed diagram: fall through to the image / source fallbacks
        out = []
    if out:
        return [("text", out, True), ("text", [link], True)]
    png = mmdc_png(src)
    if png:
        from mdview.media import media_parts  # media imports nothing from here; lazy to keep modules independent
        return media_parts(str(png), "mermaid diagram", base, width)
    box = [Text(f"╭─ mermaid: {kind or '?'} " + "─" * 10, STYLE["dim"])]
    box += [Text("│ " + l, STYLE["dim"], no_wrap=True) for l in src.rstrip().split("\n")]
    return [("text", box + [Text("╰" + "─" * 20, STYLE["dim"]), link], False)]


def mmdc_png(src):
    exe = shutil.which("mmdc")
    if not exe:
        return None
    out = cache_dir() / (hashlib.sha1(src.encode()).hexdigest() + ".png")
    if not out.exists():
        mmd = out.with_suffix(".mmd")
        mmd.write_text(src, encoding="utf-8")
        try:
            subprocess.run([exe, "-i", str(mmd), "-o", str(out), "-t", "dark", "-b", "transparent", "-s", "2"],
                           capture_output=True, timeout=90)
        except (OSError, subprocess.SubprocessError):
            return None
    return out if out.exists() else None
