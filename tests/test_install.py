"""Installer end-to-end on Linux/macOS (pip needs network, so it is opt-in):
    MDVIEW_INSTALL_TEST=1 python -m pytest tests/test_install.py
Serves this checkout as a GitHub-style tarball to test `curl | sh`, then drives the cat hook in every shell found,
checks mdterm's launcher and menu entry, and that the default terminal is left alone (GSettings keyfile backend,
never your real one)."""
import functools
import http.server
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
from pathlib import Path

from test_mdview import QuietHandler, pty_run

ROOT = Path(__file__).resolve().parents[1]


def serve(directory):
    handler = functools.partial(QuietHandler, directory=str(directory))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_install_curl_pipe_shell_hooks_and_terminal(tmp_path):
    if os.environ.get("MDVIEW_INSTALL_TEST") != "1" or sys.platform == "win32":
        print("skipped (set MDVIEW_INSTALL_TEST=1)")
        return
    site = tmp_path / "site"
    (site / "archive/refs/heads").mkdir(parents=True)
    skip = lambda t: None if "__pycache__" in t.name or ".pytest_cache" in t.name else t
    with tarfile.open(site / "archive/refs/heads/main.tar.gz", "w:gz") as tar:
        for name in ("mdview", "mdterm", "install.sh", "requirements.txt"):
            tar.add(ROOT / name, f"mdview-main/{name}", filter=skip)
    shutil.copy(ROOT / "install.sh", site / "install.sh")
    home = tmp_path / "home"
    home.mkdir()
    (home / ".bashrc").write_text("# user rc\n")
    for quiet in (".sudo_as_admin_successful", ".hushlogin"):  # keep distro login banners out of the output
        (home / quiet).touch()
    srv = serve(site)
    url = f"http://127.0.0.1:{srv.server_port}"
    env = {"HOME": str(home), "PATH": os.environ["PATH"], "SHELL": "/bin/bash", "MDVIEW_REPO": url, "LANG": "C.UTF-8",
           "XDG_CONFIG_HOME": str(home / ".config"), "XDG_DATA_HOME": str(home / ".local/share"),
           "GSETTINGS_BACKEND": "keyfile"}
    try:
        r = subprocess.run(["sh", "-c", f"curl -fsSL {url}/install.sh | sh"], cwd=tmp_path, env=env,
                           capture_output=True, text=True, timeout=900)
        assert r.returncode == 0, r.stdout + r.stderr
        assert "Downloading" in r.stdout and "Installed mdview" in r.stdout and "mdterm" in r.stdout
    finally:
        srv.shutdown()
    # re-run from the checkout: upgrades in place and, like every run, leaves the default terminal alone
    dock = "['firefox.desktop', 'org.gnome.Terminal.desktop', 'files.desktop']"
    has_shell = shutil.which("gsettings") and subprocess.run(["gsettings", "list-keys", "org.gnome.shell"], env=env,
                                                             capture_output=True).returncode == 0
    if has_shell:
        subprocess.run(["gsettings", "set", "org.gnome.shell", "favorite-apps", dock], env=env, check=True)
    r = subprocess.run(["sh", str(ROOT / "install.sh")], env=env, capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (home / ".bashrc").read_text().count("# mdview") == 1
    for exe in ("mdview", "mdterm"):
        out = subprocess.run([str(home / ".local/bin" / exe), "--version"], capture_output=True, text=True, cwd="/")
        assert out.returncode == 0 and out.stdout.strip(), exe
    if sys.platform.startswith("linux"):
        desktop = (home / ".local/share/applications/mdterm.desktop").read_text()
        assert f"Exec={home}/.local/bin/mdterm" in desktop and "TerminalEmulator" in desktop
        assert (home / ".local/share/icons/hicolor/256x256/apps/mdterm.png").stat().st_size > 1000
        assert "default terminal" not in r.stdout
        assert not (home / ".config/xdg-terminals.list").exists()
        assert not (home / ".local/share/mdview/previous-terminal.json").exists()
        if shutil.which("gsettings"):
            get = subprocess.run(["gsettings", "get", "org.gnome.desktop.default-applications.terminal", "exec"],
                                 env=env, capture_output=True, text=True).stdout
            assert "mdterm" not in get, get
            if has_shell:  # the dock's Terminal icon is still GNOME Terminal's
                favs = subprocess.run(["gsettings", "get", "org.gnome.shell", "favorite-apps"], env=env,
                                      capture_output=True, text=True).stdout.strip()
                assert favs == dock, favs

    work = tmp_path / "work"
    work.mkdir()
    (work / "doc.md").write_text("# Hooked\n\nInline $\\beta$ here.\n", encoding="utf-8")
    (work / "notes.txt").write_text("plain notes\n")
    shells = {"bash": ["bash", "-ic"], "zsh": ["zsh", "-ic"], "fish": ["fish", "-c"]}
    for name, cmd in shells.items():
        exe = shutil.which(cmd[0])
        if not exe:
            print(f"{name} not installed; skipped")
            continue
        if name == "zsh":
            (home / ".zshrc").touch()
            subprocess.run(["sh", str(ROOT / "install.sh")], env={**env, "SHELL": exe}, capture_output=True, timeout=900)
        run = lambda c, keys=b"", wait=60: pty_run([], argv=[exe, *cmd[1:], f"cd {work} && {c}"], env=env, keys=keys,
                                                   wait=wait)
        code, out = run("cat doc.md")  # markdown: printed rendered, inline (no full-screen viewer)
        assert code == 0 and "β".encode() in out and b"$\\beta$" not in out and b"\x1b[?1049h" not in out, \
            (name, out[-400:])
        code, out = run("cat notes.txt")
        assert code == 0 and b"plain notes" in out and b"\x1b[?1049h" not in out, (name, out[-200:])
        code, out = run("cat doc.md notes.txt")  # mixed: the real cat
        assert b"# Hooked" in out and b"plain notes" in out and b"\x1b[?1049h" not in out, name
        code, out = run("cat -n doc.md")
        assert b"1\t# Hooked" in out.replace(b"\r", b""), (name, out[-200:])
        piped = subprocess.run([exe, *cmd[1:], f"cat {work}/doc.md | cat"], env=env, capture_output=True, timeout=60)
        assert piped.stdout.endswith((work / "doc.md").read_bytes()), (name, piped.stdout[:200])


if __name__ == "__main__":
    test_install_curl_pipe_shell_hooks_and_terminal(Path(tempfile.mkdtemp(prefix="mdview-install-")))
    print("ok")
