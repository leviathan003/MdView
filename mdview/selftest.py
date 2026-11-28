"""`mdview --selftest`: quick install check — renders each feature and opens the viewer headlessly.
The full suite lives in tests/."""
import asyncio
import shutil
import tempfile
from pathlib import Path

from mdview import graphics
from mdview.render import render
from mdview.viewer import viewer_app

DOC = """# Check

| n | v |
|---|---|
| a | 1.5 |

Inline $\\alpha^2$ and [file](other.md).

$$\\frac{a}{b}$$

```mermaid
graph TD
A --> B
```

![red](red.png)
"""


def selftest():
    tmp = Path(tempfile.mkdtemp(prefix="mdview-check-"))
    try:
        from PIL import Image
        Image.new("RGB", (8, 8), (255, 0, 0)).save(tmp / "red.png")
        (tmp / "doc.md").write_text(DOC, encoding="utf-8")
        blocks = render(DOC, 60, tmp)[0]
        text = "\n".join("".join(s.text for s in l) for b in blocks if b[0] == "lines" for l in b[1])
        for want in ("α²", "───", "▼", "╭", "🖼 red"):
            assert want in text, want
        img = next(b for b in blocks if b[0] == "img")
        assert graphics.transmit(img[1], 2, 1, 5).startswith("\x1b_mdterm;i=5,c=2,r=1;")

        async def drive():
            app = viewer_app([tmp / "doc.md"])
            async with app.run_test(size=(80, 24)) as pilot:
                await pilot.pause()
                assert app.heads and app.links

        asyncio.run(drive())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("ok")
    return 0
