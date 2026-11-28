# mdterm

A terminal emulator written from scratch to go with [mdview](../README.md). It shows **real pictures**
in markdown files, which many terminals (Ubuntu's GNOME Terminal among them) cannot do. Otherwise it is an
everyday xterm-compatible terminal for your shell and tools. The mdview installer sets it up and adds it to
the app menu; it never makes it your default terminal.

![mdview's viewer running in mdterm, with a real picture](../docs/screenshots/media.png)

## Run

```sh
mdterm                          # your login shell
mdterm -e htop                  # a command instead of the shell
mdterm --cwd ~/notes            # start in a folder
mdterm --size 140x45 --font-size 16
mdterm --set-default-terminal   # Ctrl+Alt+T opens mdterm (only if you run this yourself)
mdterm --restore-default-terminal
mdterm --selftest
```

Without the installer: `pip install -r requirements.txt`, then `python mdterm/__main__.py`.

## Keys and mouse

| Action | How |
|--------|-----|
| copy / paste | Ctrl+Shift+C / Ctrl+Shift+V (selecting also fills the primary selection; middle-click pastes) |
| select | drag; double-click a word; triple-click a line; Shift+drag when an app uses the mouse |
| scroll back | mouse wheel, Shift+PgUp / Shift+PgDn; typing jumps back to the bottom |
| open a link | Ctrl+click (OSC 8 links and plain URLs) |
| zoom | Ctrl+= / Ctrl+- / Ctrl+0 |
| new window | Ctrl+Shift+N (same folder) |
| drop a file | pastes its quoted path |

## What it implements

- **Text and colour:**
  - UTF-8, with wide (CJK, emoji) and combining characters
  - 16, 256 and 24-bit colour
  - bold, dim, italic, underline, strike, inverse, hidden
  - block elements drawn exactly to the cell, so bars and half blocks line up
- **Cursor and editing:** cursor movement and positioning, erase / insert / delete characters and lines,
  repeat, tab stops, scroll regions and origin mode, insert mode, autowrap with deferred wrap, DEC line
  drawing, save / restore cursor, alternate screen (47 / 1047 / 1048 / 1049), 10,000 lines of scrollback.
- **Modes and input:** cursor shapes (DECSCUSR), application cursor keys, bracketed paste, focus events,
  synchronized output (2026), mouse reporting (1000 / 1002 / 1003, SGR 1006), alternate scroll (1007).
- **OSC strings:**
  - window title and title stack
  - OSC 7 working directory (used for new windows)
  - OSC 8 hyperlinks
  - OSC 52 clipboard writes
  - palette and default colours (OSC 4 / 10 / 11 / 104 / 110 / 111)
- **Replies to queries:** DA1/DA2, DSR/CPR, DECRQM, XTVERSION (`mdterm(1.0.0)`), 14t / 16t / 18t, colour
  queries; DECRQSS and XTGETTCAP answered as unsupported.
- **Window:** resizing (the program gets the new size, including pixel size), font fallback for missing
  glyphs, colour emoji.

Environment for programs: `TERM=xterm-256color`, `COLORTERM=truecolor`, `TERM_PROGRAM=mdterm`.

## The image protocol

1. **Transmit** an image (base64 PNG, scaled for `cols` × `rows` cells):

   ```text
   ESC _ mdterm;i=<id>,c=<cols>,r=<rows>;<base64 PNG> ESC \
   ```

   `ESC _ mdterm;a=d ESC \` drops all images. At most 400 are kept; the oldest go first.
2. **Place** it by printing ordinary characters. Cell (col, row) of the image is
   `chr(0x100000 + row * 256 + col)`, written with **foreground colour = id** (24-bit, `ESC [38;2;R;G;Bm`,
   where id = R·65536 + G·256 + B).

Because a placed image is just text, it scrolls, clips, gets overwritten and is redrawn by full-screen apps,
with no cursor bookkeeping. mdview uses exactly this for both `mdview -p` and its full-screen viewer.

## Limits

- Linux and macOS only (it needs a POSIX pty).
- No tabs or splits: open more windows (Ctrl+Shift+N), or use tmux.
- No ligatures and no right-to-left shaping.
- Lines are not re-wrapped when the window is resized.
- Only its own image protocol. Sixel, kitty graphics and iTerm2 images from other programs are ignored.
- No configuration file: use the command-line options.

## Tests

```sh
python -m pytest tests     # VT behaviour, plus real programs in a headless window, checked down to the pixel
```

License: [MIT](../LICENSE).
