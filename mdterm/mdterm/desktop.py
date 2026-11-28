"""Make mdterm the desktop's default terminal, and undo it. The original settings are saved once, so
re-running the installer never loses them. Covers GNOME (Ctrl+Alt+T, the dock's Terminal icon) and
xdg-terminal-exec."""
import ast
import json
import os
import shutil
import subprocess
from pathlib import Path

SCHEMA = "org.gnome.desktop.default-applications.terminal"
SHELL = "org.gnome.shell"
GNOME_TERMINAL = "org.gnome.Terminal.desktop"
DATA = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
STATE = DATA / "mdview" / "previous-terminal.json"
XDG_LIST = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "xdg-terminals.list"
LAUNCHER = Path.home() / ".local/bin/mdterm"


def gsettings(*args):
    if not shutil.which("gsettings"):
        return None
    try:
        r = subprocess.run(["gsettings", *args], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def has_schema(schema=SCHEMA):
    return gsettings("list-keys", schema) is not None


def favorites():
    raw = gsettings("get", SHELL, "favorite-apps")
    try:
        return raw, ast.literal_eval(raw.replace("@as ", "")) if raw else None
    except (ValueError, SyntaxError):
        return raw, None


def set_default():
    first = not STATE.exists()
    state = json.loads(STATE.read_text()) if not first else {}
    if has_schema():
        if "exec" not in state:
            state["exec"], state["exec-arg"] = gsettings("get", SCHEMA, "exec"), gsettings("get", SCHEMA, "exec-arg")
        gsettings("set", SCHEMA, "exec", str(LAUNCHER if LAUNCHER.exists() else "mdterm"))
        gsettings("set", SCHEMA, "exec-arg", "-e")
    if has_schema(SHELL):  # the dock: GNOME Terminal's icon becomes mdterm's, in the same place
        raw, apps = favorites()
        if apps is not None and GNOME_TERMINAL in apps:
            state.setdefault("favorite-apps", raw)
            new = [a for a in ("mdterm.desktop" if a == GNOME_TERMINAL else a for a in apps)]
            new = [a for i, a in enumerate(new) if a not in new[:i]]
            gsettings("set", SHELL, "favorite-apps", str(new))
    if "xdg-terminals.list" not in state:
        state["xdg-terminals.list"] = XDG_LIST.read_text() if XDG_LIST.exists() else None
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state))
    old = [l for l in (XDG_LIST.read_text().splitlines() if XDG_LIST.exists() else []) if l.strip() != "mdterm.desktop"]
    XDG_LIST.parent.mkdir(parents=True, exist_ok=True)
    XDG_LIST.write_text("\n".join(["mdterm.desktop"] + old) + "\n")
    print("mdterm is now the default terminal (Ctrl+Alt+T and the dock). Undo: mdterm --restore-default-terminal")
    return 0


def restore_default():
    if not STATE.exists():
        print("Nothing to restore: mdterm was not set as the default terminal.")
        return 0
    state = json.loads(STATE.read_text())
    if has_schema():
        for key in ("exec", "exec-arg"):
            if state.get(key) is not None:
                gsettings("set", SCHEMA, key, state[key])
            else:
                gsettings("reset", SCHEMA, key)
    if state.get("favorite-apps") and has_schema(SHELL):
        gsettings("set", SHELL, "favorite-apps", state["favorite-apps"])
    if state.get("xdg-terminals.list") is None:
        XDG_LIST.unlink(missing_ok=True)
    else:
        XDG_LIST.write_text(state["xdg-terminals.list"])
    STATE.unlink()
    print("Restored the previous default terminal.")
    return 0
