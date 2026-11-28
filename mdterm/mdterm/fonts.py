"""Fonts for mdterm: a monospace family found through fontconfig, bold/italic variants, per-character
fallback fonts (CJK, symbols) and colour emoji rendered with Pillow. Glyphs are cached as surfaces."""
import bisect
import os
import shutil
import subprocess
from collections import OrderedDict

import pygame

FALLBACK_FAMILIES = "dejavusansmono,ubuntumono,liberationmono,notomono,menlo,consolas,couriernew,monospace"


def fc_match(pattern):
    if not shutil.which("fc-match"):
        return None
    try:
        out = subprocess.run(["fc-match", "-f", "%{file}", pattern], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return out if out and os.path.isfile(out) else None


def coverage(path):
    """Sorted (start, end) code point ranges a font file covers, from fontconfig; None if unknown."""
    if not shutil.which("fc-query"):
        return None
    try:
        out = subprocess.run(["fc-query", "--format=%{charset}", path], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    ranges = []
    for part in out.split():
        lo, _, hi = part.partition("-")
        try:
            ranges.append((int(lo, 16), int(hi or lo, 16)))
        except ValueError:
            continue
    return sorted(ranges) or None


class Fonts:
    def __init__(self, size=15, family="monospace"):
        self.size = size
        regular = fc_match(family) or pygame.font.match_font(FALLBACK_FAMILIES)
        paths = {"regular": regular, "bold": fc_match(f"{family}:bold"), "italic": fc_match(f"{family}:italic"),
                 "bold_italic": fc_match(f"{family}:bold:italic")}
        self.fonts = {}
        for key, path in paths.items():
            font = pygame.font.Font(path or regular, size)
            if not path:  # no separate file: let SDL fake the style
                font.bold, font.italic = "bold" in key, "italic" in key
            self.fonts[key] = font
        base = self.fonts["regular"]
        self.cw, self.ch = max(1, base.size("M")[0]), max(1, base.get_height())
        self.ranges = coverage(regular) if regular else None
        self.starts = [r[0] for r in self.ranges] if self.ranges else []
        self.fallbacks = {}
        self.emoji_path = fc_match("emoji")
        self.cache = OrderedDict()

    def covered(self, cp):
        if self.ranges is None:
            return True
        i = bisect.bisect_right(self.starts, cp) - 1
        return i >= 0 and self.ranges[i][0] <= cp <= self.ranges[i][1]

    def fallback(self, c):
        """Font for a character the main font lacks: ('font', Font) / ('emoji', path) / None."""
        if c not in self.fallbacks:
            choice = None
            path = fc_match(f":charset={ord(c):x}")
            if path and self.emoji_path and os.path.samefile(path, self.emoji_path):
                choice = ("emoji", path)
            elif path:
                try:
                    choice = ("font", pygame.font.Font(path, self.size))
                except (OSError, pygame.error):
                    choice = None
            self.fallbacks[c] = choice
        return self.fallbacks[c]

    def glyph(self, text, bold, italic, rgb, cells):
        """A transparent surface `cells` wide with `text` drawn in colour rgb (cached)."""
        key = (text, bold, italic, rgb, cells)
        surf = self.cache.get(key)
        if surf is not None:
            self.cache.move_to_end(key)
            return surf
        surf = self._render(text, bold, italic, rgb, cells)
        self.cache[key] = surf
        if len(self.cache) > 6000:
            self.cache.popitem(last=False)
        return surf

    def _render(self, text, bold, italic, rgb, cells):
        color = ((rgb >> 16) & 255, (rgb >> 8) & 255, rgb & 255)
        w, h = self.cw * cells, self.ch
        out = pygame.Surface((w, h), pygame.SRCALPHA)
        first = ord(text[0])
        font = self.fonts["bold_italic" if bold and italic else "bold" if bold else "italic" if italic else "regular"]
        if not self.covered(first) and first > 0x7F:
            fb = self.fallback(text[0])
            if fb and fb[0] == "emoji":
                return self._emoji(text, fb[1], w, h)
            if fb:
                font = fb[1]
        try:
            img = font.render(text, True, color)
        except (pygame.error, ValueError):
            return out
        if img.get_width() > w * 1.15 or img.get_height() > h * 1.15:  # oversized fallback glyph: fit the cell
            scale = min(w / img.get_width(), h / img.get_height())
            img = pygame.transform.smoothscale(img, (max(1, int(img.get_width() * scale)), max(1, int(img.get_height() * scale))))
        out.blit(img, ((w - img.get_width()) // 2 if img.get_width() < w * 0.8 else 0, (h - img.get_height()) // 2))
        return out

    def _emoji(self, text, path, w, h):
        out = pygame.Surface((w, h), pygame.SRCALPHA)
        try:
            from PIL import Image, ImageDraw, ImageFont
            font = ImageFont.truetype(path, 109)
            canvas = Image.new("RGBA", (160 * max(1, len(text)), 160), (0, 0, 0, 0))
            ImageDraw.Draw(canvas).text((0, 0), text, font=font, embedded_color=True)
            box = canvas.getbbox()
            if not box:
                return out
            canvas = canvas.crop(box)
            scale = min(w / canvas.width, h / canvas.height)
            canvas = canvas.resize((max(1, int(canvas.width * scale)), max(1, int(canvas.height * scale))), Image.LANCZOS)
            img = pygame.image.frombytes(canvas.tobytes(), canvas.size, "RGBA")
            out.blit(img, ((w - canvas.width) // 2, (h - canvas.height) // 2))
        except Exception:
            pass
        return out
