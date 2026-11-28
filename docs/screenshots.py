"""Regenerate docs/assets (sample media) and docs/screenshots/*.png: real captures of mdterm showing docs/demo.md.
Run from the repo: python docs/screenshots.py   (needs ffmpeg for the sample video)."""
import math
import os
import shutil
import struct
import subprocess
import sys
import time
import wave
from pathlib import Path

DOCS = Path(__file__).resolve().parent
ROOT = DOCS.parent
sys.path[:0] = [str(ROOT), str(ROOT / "mdterm")]
os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["PYTHONPATH"] = os.pathsep.join([str(ROOT), str(ROOT / "mdterm")])

import pygame  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from mdterm.screen import PUA0  # noqa: E402
from mdterm.window import Terminal  # noqa: E402

ASSETS, SHOTS = DOCS / "assets", DOCS / "screenshots"
MDVIEW = [sys.executable, "-m", "mdview"]


def assets():
    ASSETS.mkdir(exist_ok=True)
    w, h = 480, 220
    im = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(im)
    for y in range(h):  # sky gradient
        t = y / h
        d.line([(0, y), (w, y)], fill=(int(40 + 215 * t), int(30 + 110 * t), int(90 - 40 * t)))
    d.ellipse([w * 0.55, h * 0.35, w * 0.55 + 90, h * 0.35 + 90], fill=(255, 210, 90))
    for k, (shade, amp, base) in enumerate(((60, 30, 150), (35, 22, 175), (20, 14, 195))):
        pts = [(x, base + amp * math.sin(x / (40 + 25 * k) + k)) for x in range(0, w + 8, 8)]
        d.polygon(pts + [(w, h), (0, h)], fill=(shade, shade // 2 + 10, shade + 25))
    im.save(ASSETS / "sunset.png")
    if shutil.which("ffmpeg") and not (ASSETS / "clip.mp4").exists():
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:d=2",
                        "-pix_fmt", "yuv420p", str(ASSETS / "clip.mp4")], check=True)
    with wave.open(str(ASSETS / "chime.wav"), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(8000)
        f.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 880 * i / 8000) * (1 - i / 4000)))
                               for i in range(4000)))


def run(term, seconds, until=None):
    end = time.time() + seconds
    while term.alive and time.time() < end:
        term.step(0.005)
        if until and until():
            break


def save(term, name):
    term.draw(force=True)
    pygame.image.save(term.window, str(SHOTS / f"{name}.png"))


def viewer_shots():
    term = Terminal(MDVIEW + ["demo.md"], 118, 40, cwd=DOCS, headless=True)
    run(term, 20, lambda: term.screen.in_alt and "mdview demo" in term.screen.text())
    run(term, 1)
    save(term, "viewer")
    for name, keys in (("formulas", "1"), ("mermaid-flow", "2"), ("mermaid-more", "\x1b[6~\x1b[6~"),
                       ("media", "3"), ("tables", "4")):
        term.send(keys)
        run(term, 1.2)
        save(term, name)
    term.send("\x03")
    run(term, 5)
    term.close()
    term = Terminal(MDVIEW + ["guide.md"], 118, 30, cwd=DOCS, headless=True)
    run(term, 20, lambda: term.screen.in_alt and "Keys in the viewer" in term.screen.text())
    run(term, 1)
    save(term, "files")
    term.send("\x03")
    run(term, 5)
    term.close()


def cat_shot():
    term = Terminal(MDVIEW + ["-p", "demo.md"], 118, 40, cwd=DOCS, headless=True)
    run(term, 30)
    lines = list(term.screen.scrollback) + term.screen.lines
    first = next(i for i, l in enumerate(lines) if any(c and ord(c[0]) >= PUA0 for c, _ in l))
    start = max(0, first - 30)  # a little text above the first picture
    term.scroll = max(0, len(term.screen.scrollback) - start)
    save(term, "cat")
    term.close()


if __name__ == "__main__":
    assets()
    SHOTS.mkdir(exist_ok=True)
    for old in SHOTS.glob("*.svg"):
        old.unlink()
    viewer_shots()
    cat_shot()
    print("wrote", ", ".join(sorted(p.name for p in SHOTS.glob("*.png"))))
