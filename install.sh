#!/bin/sh
# Installs mdview (markdown viewer) and mdterm (terminal that shows its images) for Linux and macOS:
# private venv, `mdview` + `mdterm` commands, `cat` hook for bash/zsh/fish (markdown files only) and an app-menu
# entry. Your default terminal is never changed. Re-running upgrades in place.
# From a checkout: ./install.sh    From the web: curl -fsSL https://raw.githubusercontent.com/leviathan003/MdView/main/install.sh | sh
set -eu
REPO="${MDVIEW_REPO:-https://github.com/leviathan003/MdView}"
APP="${XDG_DATA_HOME:-$HOME/.local/share}/mdview"
BIN="$HOME/.local/bin"

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31merror:\033[0m %s\n' "$*" >&2; exit 1; }

PY=""
for c in python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
    PY=$(command -v "$c")
    break
  fi
done
[ -n "$PY" ] || die "Python 3.9+ is required. Debian/Ubuntu: sudo apt install python3 python3-venv | Fedora: sudo dnf install python3 | Arch: sudo pacman -S python | macOS: brew install python"

SRC=$(cd "$(dirname "$0")" 2>/dev/null && pwd || echo .)
if [ ! -f "$SRC/mdview/cli.py" ]; then  # piped from curl: fetch the source tarball
  TMP=$(mktemp -d)
  trap 'rm -rf "$TMP"' EXIT
  say "Downloading $REPO"
  URL="$REPO/archive/refs/heads/main.tar.gz"
  if command -v curl >/dev/null 2>&1; then curl -fsSL "$URL"; else wget -qO- "$URL"; fi | tar -xz -C "$TMP"
  SRC=$(find "$TMP" -mindepth 1 -maxdepth 1 -type d | head -n 1)
  [ -f "$SRC/mdview/cli.py" ] || die "the download did not contain mdview/"
fi

say "Setting up $APP"
mkdir -p "$APP" "$BIN"
if [ ! -x "$APP/venv/bin/python" ]; then
  "$PY" -m venv "$APP/venv" >/dev/null 2>&1 || { rm -rf "$APP/venv"; die "Python's venv module is missing. Debian/Ubuntu: sudo apt install python3-venv"; }
fi
VPY="$APP/venv/bin/python"
pip() { "$VPY" -m pip install -q --disable-pip-version-check "$@"; }
pip -r "$SRC/requirements.txt" || die "installing dependencies failed"
rm -rf "$APP/mdview"
cp -R "$SRC/mdview" "$APP/mdview"
printf '#!/bin/sh\nexec "%s" -I "%s" "$@"\n' "$VPY" "$APP/mdview/__main__.py" > "$BIN/mdview"
chmod 755 "$BIN/mdview"

TERMINAL=""
if pip -r "$SRC/mdterm/requirements.txt" >/dev/null 2>&1; then
  rm -rf "$APP/mdterm"
  cp -R "$SRC/mdterm/mdterm" "$APP/mdterm"
  printf '#!/bin/sh\nexec "%s" -I "%s" "$@"\n' "$VPY" "$APP/mdterm/__main__.py" > "$BIN/mdterm"
  chmod 755 "$BIN/mdterm"
  TERMINAL=1
else
  say "mdterm could not be installed (pygame-ce unavailable for this Python); mdview still works"
fi

cat > "$APP/cat.sh" <<'EOF'
# mdview: `cat` prints markdown files rendered, inline like cat (`mdview -p`; bash/zsh). Only when every argument
# is an existing .md/.markdown file and you're at a terminal; anything else (other files, flags, pipes) is the real cat.
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) PATH="$HOME/.local/bin:$PATH" ;; esac
function cat {
  if [ -t 1 ] && [ $# -gt 0 ]; then
    for f in "$@"; do
      case "$f" in
        -*) command cat "$@"; return ;;
        *.[mM][dD]|*.[mM][aA][rR][kK][dD][oO][wW][nN]) [ -f "$f" ] || { command cat "$@"; return; } ;;
        *) command cat "$@"; return ;;
      esac
    done
    command mdview -p "$@"
  else
    command cat "$@"
  fi
}
EOF
hook() {  # append the source line once; create the rc file only for the user's login shell
  if [ -f "$1" ] || [ "${SHELL##*/}" = "$2" ]; then
    if ! grep -qF "$APP/cat.sh" "$1" 2>/dev/null; then
      printf '\n[ -f "%s" ] && . "%s"  # mdview\n' "$APP/cat.sh" "$APP/cat.sh" >> "$1"
      say "Added the cat hook to $1"
    fi
  fi
}
hook "$HOME/.bashrc" bash
hook "$HOME/.zshrc" zsh
if [ "$(uname)" = Darwin ]; then hook "$HOME/.bash_profile" bash; fi

if command -v fish >/dev/null 2>&1 || [ -d "$HOME/.config/fish" ]; then
  mkdir -p "$HOME/.config/fish/conf.d"
  cat > "$HOME/.config/fish/conf.d/mdview.fish" <<'EOF'
# mdview: `cat` prints markdown files rendered, inline (`mdview -p`); other files, flags and pipes use the real cat.
contains -- $HOME/.local/bin $PATH; or set -gx PATH $HOME/.local/bin $PATH
function cat --description 'cat that prints markdown files rendered by mdview'
    if test -t 1; and test (count $argv) -gt 0
        for f in $argv
            if string match -q -- '-*' $f; or not string match -qri -- '\.(md|markdown)$' $f; or not test -f $f
                command cat $argv
                return $status
            end
        end
        command mdview -p $argv
    else
        command cat $argv
    end
end
EOF
  say "Added the cat hook for fish"
fi

if [ -n "$TERMINAL" ] && [ "$(uname)" = Linux ]; then
  APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  ICONS="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/256x256/apps"
  mkdir -p "$APPS" "$ICONS"
  "$BIN/mdterm" --write-icon "$ICONS/mdterm.png" >/dev/null 2>&1 || true
  cat > "$APPS/mdterm.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=mdterm
GenericName=Terminal
Comment=Terminal that shows pictures, formulas and diagrams from markdown
Exec=$BIN/mdterm
TryExec=$BIN/mdterm
Icon=mdterm
Terminal=false
Categories=System;TerminalEmulator;
Keywords=shell;prompt;command;commandline;terminal;markdown;
StartupWMClass=mdterm
StartupNotify=false
X-ExecArg=-e
Actions=new-window;

[Desktop Action new-window]
Name=New Window
Exec=$BIN/mdterm
EOF
  command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q "$APPS" 2>/dev/null || true
  say "Added mdterm to the app menu"
fi

"$BIN/mdview" --selftest >/dev/null || die "self-test failed; run: $BIN/mdview --selftest"
if [ -n "$TERMINAL" ]; then
  "$BIN/mdterm" --selftest >/dev/null || die "mdterm self-test failed; run: $BIN/mdterm --selftest"
fi
say "Installed mdview $("$BIN/mdview" --version)${TERMINAL:+ and mdterm $("$BIN/mdterm" --version)}. Open a new terminal, then:"
echo "    cat README.md       # prints markdown files rendered, right here; anything else is the usual cat"
echo "    mdview README.md    # opens the full-screen viewer"
[ -n "$TERMINAL" ] && echo "    mdterm              # the terminal that shows the real images (also in your app menu)"
exit 0
