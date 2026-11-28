"""`mdterm --selftest`: runs a program in a headless window, then checks text, colours and an image tile."""
import base64
import io
import os
import tempfile


def selftest():
    from PIL import Image

    from mdterm.screen import PUA0
    from mdterm.window import Terminal

    buf = io.BytesIO()
    Image.new("RGB", (18, 36), (255, 0, 0)).save(buf, "PNG")
    image = f"\x1b_mdterm;i=7,c=2,r=2;{base64.b64encode(buf.getvalue()).decode()}\x1b\\"
    tiles = "".join(f"\x1b[38;2;0;0;7m{chr(PUA0 + r * 256)}{chr(PUA0 + r * 256 + 1)}\x1b[0m\r\n" for r in range(2))
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        f.write("plain \x1b[32mgreen\x1b[0m 中文\r\n" + image + tiles)
    try:
        term = Terminal(["cat", f.name], 20, 6, headless=True)
        while term.alive:
            term.step()
        term.draw(force=True)
        text = term.screen.text()
        assert "plain green 中文" in text, text
        cw, ch = term.fonts.cw, term.fonts.ch
        assert term.window.get_at((4 + cw // 2, 4 + ch + ch // 2))[:3] == (255, 0, 0), "image tile not drawn"
        assert term.screen.lines[0][6][1][0] == 2  # green
    finally:
        os.unlink(f.name)
    print("ok")
    return 0
