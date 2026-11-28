"""LaTeX math → Unicode: one line for inline math, a 2-D layout for display math."""
import re
import unicodedata

from rich.cells import cell_len as _cl

SUP = dict(zip("0123456789+-−=()abcdefghijklmnoprstuvwxyzABDEGHIJKLMNOPRTUVWβγδθιφχ*",
               "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁼⁽⁾ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖʳˢᵗᵘᵛʷˣʸᶻᴬᴮᴰᴱᴳᴴᴵᴶᴷᴸᴹᴺᴼᴾᴿᵀᵁⱽᵂᵝᵞᵟᶿᶥᵠᵡ*"))
SUB = dict(zip("0123456789+-−=()aehijklmnoprstuvxβγρφχ,", "₀₁₂₃₄₅₆₇₈₉₊₋₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓᵦᵧᵨᵩᵪ,"))
SYM = dict(
    infty="∞", pm="±", mp="∓", times="×", div="÷", cdot="·", cdots="⋯", ldots="…", dots="…", vdots="⋮", ddots="⋱",
    leq="≤", le="≤", geq="≥", ge="≥", neq="≠", ne="≠", approx="≈", equiv="≡", sim="∼", simeq="≃", cong="≅",
    propto="∝", ll="≪", gg="≫", to="→", rightarrow="→", leftarrow="←", gets="←", leftrightarrow="↔",
    Rightarrow="⇒", Leftarrow="⇐", Leftrightarrow="⇔", implies="⟹", iff="⟺", mapsto="↦", uparrow="↑",
    downarrow="↓", longrightarrow="⟶", longleftarrow="⟵", partial="∂", nabla="∇", forall="∀", exists="∃",
    nexists="∄", neg="¬", lnot="¬", land="∧", wedge="∧", lor="∨", vee="∨", oplus="⊕", otimes="⊗", circ="∘",
    bullet="•", star="⋆", ast="∗", angle="∠", perp="⊥", parallel="∥", mid="∣", top="⊤", bot="⊥", vdash="⊢",
    models="⊨", hbar="ℏ", ell="ℓ", Re="ℜ", Im="ℑ", aleph="ℵ", wp="℘", prime="′", degree="°", langle="⟨",
    rangle="⟩", lceil="⌈", rceil="⌉", lfloor="⌊", rfloor="⌋", lvert="|", rvert="|", vert="|", Vert="‖",
    therefore="∴", because="∵", emptyset="∅", varnothing="∅", setminus="∖", subset="⊂", subseteq="⊆",
    supset="⊃", supseteq="⊇", cup="∪", cap="∩", sqcup="⊔", uplus="⊎", notin="∉", ni="∋", colon=":",
    varepsilon="ε", epsilon="ε", vartheta="ϑ", varphi="φ", phi="ϕ", varrho="ϱ", varsigma="ς", varpi="ϖ",
    checkmark="✓", dagger="†", ddagger="‡", square="□", triangle="△", diamond="⋄", backslash="∖",
    lbrace="{", rbrace="}", lbrack="[", rbrack="]", And="&", **{"in": "∈", "|": "‖", "{": "{", "}": "}",
    "$": "$", "%": "%", "&": "&", "#": "#", "_": "_", "\\": " ", ",": " ", ":": " ", ";": " ", " ": " ",
    "!": "", "quad": "  ", "qquad": "    ", "enspace": " ", "thinspace": " "})
BIGOP = dict(sum="∑", prod="∏", coprod="∐", int="∫", iint="∬", iiint="∭", oint="∮", bigcup="⋃", bigcap="⋂",
             bigoplus="⨁", bigotimes="⨂", bigvee="⋁", bigwedge="⋀", bigsqcup="⨆")
LIMITS = {"sum", "prod", "coprod", "bigcup", "bigcap", "bigoplus", "bigotimes", "bigvee", "bigwedge", "bigsqcup",
          "lim", "limsup", "liminf", "max", "min", "sup", "inf", "det", "gcd", "argmax", "argmin", "Pr"}
ACCENT = dict(hat="\u0302", widehat="\u0302", bar="\u0304", overline="\u0305", tilde="\u0303", widetilde="\u0303",
              vec="\u20d7", overrightarrow="\u20d7", dot="\u0307", ddot="\u0308", underline="\u0332", acute="\u0301",
              grave="\u0300", breve="\u0306", check="\u030c")
FONTS = dict(mathbb=("DOUBLE-STRUCK", "MATHEMATICAL DOUBLE-STRUCK"), mathcal=("SCRIPT", "MATHEMATICAL SCRIPT"),
             mathscr=("SCRIPT", "MATHEMATICAL SCRIPT"), mathfrak=("BLACK-LETTER", "MATHEMATICAL FRAKTUR"))
TEXTCMD = {"text", "textrm", "textbf", "textit", "textsf", "texttt", "mbox", "emph", "textnormal", "hbox"}
STYLECMD = {"mathrm", "mathbf", "mathit", "mathsf", "mathtt", "boldsymbol", "bm", "operatorname", "mathnormal",
            "displaystyle", "textstyle", "scriptstyle", "limits", "nolimits", "nonumber", "notag", "left.", "right."}
DELIM = {"\\{": "{", "\\}": "}", "\\lbrace": "{", "\\rbrace": "}", "\\langle": "⟨", "\\rangle": "⟩", "\\|": "‖",
         "\\Vert": "‖", "\\vert": "|", "\\lvert": "|", "\\rvert": "|", "\\lfloor": "⌊", "\\rfloor": "⌋",
         "\\lceil": "⌈", "\\rceil": "⌉", ".": "", "\\lbrack": "[", "\\rbrack": "]"}
TALL = {"(": "⎛⎜⎝", ")": "⎞⎟⎠", "[": "⎡⎢⎣", "]": "⎤⎥⎦", "{": "⎧⎪⎩", "}": "⎫⎪⎭", "|": "│││", "‖": "‖‖‖",
        "⌊": "││⌊", "⌋": "││⌋", "⌈": "⌈││", "⌉": "⌉││"}
ENV_DELIM = dict(pmatrix="()", bmatrix="[]", Bmatrix="{}", vmatrix="||", Vmatrix="‖‖", cases="{", rcases=" }",
                 dcases="{", smallmatrix="", matrix="")


def symbol(name):
    if name in SYM:
        return SYM[name]
    if name.isalpha():
        case = "CAPITAL" if name[0].isupper() else "SMALL"
        for n in (name.upper(), name.upper().replace("LAMBDA", "LAMDA")):
            try:
                return unicodedata.lookup(f"GREEK {case} LETTER {n}")
            except KeyError:
                pass
    return name  # \sin, \log, unknown commands: show the name


def styled(ch, prefixes):
    case = "CAPITAL" if ch.isupper() else "SMALL"
    for p in prefixes:
        try:
            return unicodedata.lookup(f"{p} {case} {ch.upper()}")
        except KeyError:
            pass
    return ch


def script_text(s, kind="sup"):
    table = SUP if kind == "sup" else SUB
    return "".join(table[c] for c in s) if s and all(c in table for c in s) else None


def B(s=""):
    return [s], 0


def bw(b):
    return max(map(_cl, b[0]), default=0)


def padr(line, w):
    return line + " " * (w - _cl(line))


def hcat(boxes):
    boxes = [b for b in boxes if bw(b)]
    if not boxes:
        return B()
    up = max(b[1] for b in boxes)
    rows = [""] * (up + max(len(b[0]) - b[1] for b in boxes))
    for b in boxes:
        w = bw(b)
        for r in range(len(rows)):
            k = r - up + b[1]
            rows[r] += padr(b[0][k], w) if 0 <= k < len(b[0]) else " " * w
    return rows, up


def vstack(boxes, base, align="center"):
    w = max(bw(b) for b in boxes)
    out = []
    for b in boxes:
        bwid = bw(b)
        left = (w - bwid) // 2 if align == "center" else 0 if align == "left" else w - bwid
        out += [" " * left + padr(l, bwid) + " " * (w - bwid - left) for l in b[0]]
    return out, base


def trim(b):
    """Drop the blank columns around a box (TeX ignores spaces in math)."""
    rows = [l for l in b[0] if l.strip()]
    if not rows:
        return B()
    left = min(len(l) - len(l.lstrip()) for l in rows)
    return [l[left:].rstrip() for l in b[0]], b[1]


def widen(b, w, how):
    gap = w - bw(b)
    left = gap // 2 if how == "center" else 0 if how == "left" else gap
    return [" " * left + padr(l, bw(b)) + " " * (gap - left) for l in b[0]], b[1]


def tex(src, flat=True):
    """LaTeX math → (lines, baseline). flat=True keeps it on one line (inline math)."""
    toks = re.findall(r"\\[A-Za-z]+\*?|\\.|\s+|.", src, re.S)
    i = 0

    def peek():
        return toks[i] if i < len(toks) else None

    def take():
        nonlocal i
        i += 1
        return toks[i - 1] if i <= len(toks) else ""

    def ws():
        while peek() is not None and peek().isspace():
            take()

    def raw():
        ws()
        if peek() != "{":
            return take() or ""
        take()
        depth, out = 1, []
        while peek() is not None:
            t = take()
            depth += (t == "{") - (t == "}")
            if depth == 0:
                break
            out.append(t)
        return "".join(out)

    def ft(b):
        return " ".join(l.strip() for l in b[0])

    def par(s):
        return s if re.fullmatch(r"[\w.′]+|.?", s) else f"({s})"

    def arg():
        ws()
        if peek() == "{":
            take()
            b = seq({"}"})
            take()
            return b
        return atom()[0] if peek() is not None else B()

    def seq(stops):
        items = []
        while peek() is not None and peek() not in stops:
            b, lim = atom()
            sup = sub = None
            while peek() in ("^", "_"):
                if take() == "^":
                    sup = arg()
                else:
                    sub = arg()
            items.append(scripts(b, sup, sub, lim) if sup or sub else b)
        return hcat(items)

    def scripts(b, sup, sub, lim):
        if lim and not flat:
            parts = [x for x in (sup, b, sub) if x]
            return vstack(parts, (len(sup[0]) if sup else 0) + b[1])
        us = script_text(ft(sup), "sup") if sup else ""
        ub = script_text(ft(sub), "sub") if sub else ""
        if us is not None and ub is not None and len(b[0]) == 1:
            return hcat([b, B(ub + us)])
        if flat:
            grp = lambda x: x if _cl(x) == 1 else f"({x})"
            s = ft(b) + (("_" + grp(ft(sub))) if sub else "") + (("^" + grp(ft(sup))) if sup else "")
            return B(s)
        col = (sup[0] if sup else []) + [""] + (sub[0] if sub else [])
        return hcat([b, (col, len(sup[0]) if sup else 0)])

    def frac(n, d):
        if flat:
            a, b = ft(n), ft(d)
            if a.isdigit() and b.isdigit():
                return B(script_text(a) + "⁄" + script_text(b, "sub"))
            return B(par(a) + "/" + par(b))
        bar = B("─" * (max(bw(n), bw(d)) + 2))
        return vstack([n, bar, d], len(n[0]))

    def root(b, idx):
        k = ft(idx) if idx else ""
        if flat or len(b[0]) == 1:
            pre = {"": "√", "3": "∛", "4": "∜"}.get(k) or (script_text(k) or k) + "√"
            if flat:
                return B(pre + par(ft(b)))
            return [" " * _cl(pre) + "_" * bw(b), pre + b[0][0]], 1
        w = bw(b)
        lines = [" " + "_" * w] + ["│" + padr(l, w) for l in b[0][:-1]] + ["√" + b[0][-1]]
        return lines, b[1] + 1

    def dbox(d, h, base):
        c = DELIM.get(d, d.lstrip("\\"))
        if not c:
            return B()
        if h == 1 or flat:
            return B(c)
        ext = TALL.get(c)
        if not ext:
            return [c if r == base else " " for r in range(h)], base
        if c in "{}" and h == 2:
            return ["⎰", "⎱"] if c == "{" else ["⎱", "⎰"], base
        lines = [ext[0]] + [ext[1]] * (h - 2) + [ext[2]]
        if c in "{}" and h > 2:
            lines[h // 2] = "⎨" if c == "{" else "⎬"
        return lines, base

    def delimited(left, inner, right):
        inner = trim(inner)
        h, base = len(inner[0]), inner[1]
        return hcat([dbox(left, h, base), inner, dbox(right, h, base)])

    def grid(env):
        rows, row = [], []
        while True:
            row.append(trim(seq({"&", "\\\\", "\\end"})))
            t = take() if peek() is not None else None
            if t == "&":
                continue
            rows.append(row)
            row = []
            if t != "\\\\":
                if t == "\\end":
                    raw()
                break
        rows = [r for r in rows if any(bw(c) for c in r)] or [[B()]]
        dl = ENV_DELIM.get(env.rstrip("*"), "")
        left, right = (dl[0] if dl else ""), (dl[1] if len(dl) > 1 else "")
        if len(rows) == 1 and len(rows[0]) == 1 and not dl:
            return rows[0][0]
        if flat:
            body = "; ".join(", ".join(ft(c) for c in r) for r in rows)
            return B(f"{left}{body}{right.strip()}")
        ncol = max(map(len, rows))
        widths = [max(bw(r[j]) for r in rows if j < len(r)) for j in range(ncol)]
        aligned = env.rstrip("*") in ("align", "aligned", "alignat", "split", "eqnarray", "flalign")
        out = []
        for r in rows:
            cells = []
            for j, c in enumerate(r):
                how = ("right" if j % 2 == 0 else "left") if aligned else "left" if dl in ("{", " }") else "center"
                cells.append(widen(c, widths[j], how))
                if j < len(r) - 1:
                    cells.append(B(" " if aligned else "   "))
            out.append(hcat(cells))
        mid = len(out) // 2
        body = vstack(out, sum(len(o[0]) for o in out[:mid]) + out[mid][1], "left")
        return delimited(left, body, right) if dl else body

    def delim_tok():
        ws()
        return take() or "."

    def atom():
        t = take()
        if t == "{":
            b = seq({"}"})
            take()
            return b, False
        if t.isspace():
            return B(" "), False
        if not t.startswith("\\"):
            return B({"'": "′", "-": "−", "*": "∗", "~": " "}.get(t, t)), False
        star, name = t.endswith("*"), t[1:].rstrip("*")
        if name in ("frac", "dfrac", "tfrac", "cfrac"):
            return frac(arg(), arg()), False
        if name in ("binom", "dbinom", "tbinom"):
            n, k = arg(), arg()
            return (B(f"C({ft(n)},{ft(k)})") if flat else delimited("(", vstack([n, k], len(n[0]) - 1), ")")), False
        if name == "sqrt":
            ws()
            idx = None
            if peek() == "[":
                take()
                idx = seq({"]"})
                take()
            return root(arg(), idx), False
        if name in TEXTCMD:
            return B(raw()), False
        if name in STYLECMD:
            return (arg(), star) if name in ("mathrm", "mathbf", "mathit", "mathsf", "mathtt", "boldsymbol",
                                             "bm", "operatorname", "mathnormal") else (B(), False)
        if name in FONTS:
            return B("".join(styled(c, FONTS[name]) for c in raw())), False
        if name in ACCENT:
            b = arg()
            if len(b[0]) == 1 and b[0][0]:
                s, mark = b[0][0], ACCENT[name]
                return B("".join(c + mark for c in s) if name in ("overline", "underline") else s + mark), False
            return b, False
        if name == "left":
            left = delim_tok()
            inner = seq({"\\right"})
            take()
            return delimited(left, inner, delim_tok()), False
        if name in ("right", "middle"):
            return B(DELIM.get(delim_tok(), "")), False
        if re.fullmatch(r"[bB]ig+[lrm]?", name):
            d = delim_tok()
            return B(DELIM.get(d, d.lstrip("\\"))), False
        if name == "begin":
            env = raw()
            if env in ("array", "alignat", "alignat*", "subarray"):
                raw()
            return grid(env), False
        if name in ("label", "tag", "color", "hspace", "vspace", "pagecolor", "phantom", "hphantom", "vphantom"):
            raw()
            return B(), False
        if name in ("textcolor", "colorbox"):
            raw()
            return arg(), False
        if name in ("overbrace", "underbrace", "overleftarrow"):
            return arg(), False
        if name in ("overset", "stackrel", "underset"):
            a, b = arg(), arg()
            return (b if flat else vstack([a, b] if name != "underset" else [b, a],
                                          len(a[0]) if name != "underset" else 0)), False
        if name == "boxed":
            b = arg()
            if flat:
                return B(f"[{ft(b)}]"), False
            w = bw(b)
            return (["┌" + "─" * (w + 2) + "┐"] + [f"│ {padr(l, w)} │" for l in b[0]] + ["└" + "─" * (w + 2) + "┘"],
                    b[1] + 1), False
        if name == "not":
            return B(unicodedata.normalize("NFC", ft(atom()[0]) + "\u0338")), False
        if name in BIGOP:
            return B(BIGOP[name]), name in LIMITS
        if name == "end":
            raw()
            return B(), False
        return B(symbol(name)), name in LIMITS

    result = grid("aligned") if "&" in toks or "\\\\" in toks else seq(set())
    lines = [l.rstrip() for l in result[0]]
    return (lines, result[1]) if not flat else ([" ".join(l.strip() for l in lines)], 0)


def tex_inline(src):
    return re.sub(r"\s+", " ", tex(src)[0][0]).strip()
