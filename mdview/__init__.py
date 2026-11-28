"""mdview: markdown in the terminal — viewer, inline printer, math, mermaid and media."""
import tempfile
from pathlib import Path

__version__ = "2.1.0"
STYLE = {"edge": "#5f87af", "node": "bold #e8e8e8", "label": "#d7af5f", "note": "#d7d787", "frame": "#af87d7",
         "dim": "#808080"}
PALETTE = ["#5f87d7", "#d75f5f", "#5faf5f", "#d7af5f", "#af5fd7", "#5fd7d7", "#d787af", "#87af5f", "#d7875f"]


def cache_dir():
    p = Path(tempfile.gettempdir()) / "mdview-cache"
    p.mkdir(exist_ok=True)
    return p
