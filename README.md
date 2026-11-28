# mdview

**Markdown, fully rendered, in your terminal.** Type `cat README.md` and the file prints fully rendered, right
where you are. `mdview README.md` opens it full-screen in the terminal you're in (the way btop does), with
section jumping, clickable contents and links that open other files, typeset formulas, Mermaid diagrams and
**full-resolution pictures** in:
- kitty, Ghostty, foot, WezTerm, iTerm2 and xterm
- GNOME Terminal and other X11 terminals with no image support
- **mdterm**, a terminal emulator that ships with this project

Terminals that can't show pixels at all (a Linux console, tmux, SSH) get detailed character art instead.

![The viewer in mdterm: formatted text, a clickable contents list, callouts and formulas](docs/screenshots/viewer.png)

## Contents

- [Install](#install)
- [Usage](#usage)
- [The viewer](#the-viewer)
- [What it renders](#what-it-renders)
  - [Formulas](#formulas)
  - [Mermaid diagrams](#mermaid-diagrams)
  - [Images, video and audio](#images-video-and-audio)
  - [Links and files](#links-and-files)
  - [Tables, lists and GitHub extras](#tables-lists-and-github-extras)
- [mdterm, the terminal](#mdterm-the-terminal)
- [Terminals and shells](#terminals-and-shells)
- [How it works](#how-it-works)
- [Project layout](#project-layout)
- [Testing](#testing)
- [Troubleshooting](#troubleshooting)
- [Uninstall](#uninstall)
- [License](#license)

## Install

One command sets up everything. It needs Python 3.9 or newer, and the installer tells you how to get Python if
it's missing.

**Linux and macOS** (bash, zsh, fish):

```sh
curl -fsSL https://raw.githubusercontent.com/OWNER/mdview/main/install.sh | sh
```

**Windows** (PowerShell 5.1 or 7):

```powershell
irm https://raw.githubusercontent.com/OWNER/mdview/main/install.ps1 | iex
```

From a clone or a downloaded copy, run `./install.sh`. On Windows, run
`powershell -ExecutionPolicy Bypass -File install.ps1`.

> [!NOTE]
> `OWNER` is the GitHub account the repository lives under. Replace it in the two lines above and in the
> `REPO=` / `$Repo =` line at the top of each installer. You can also set `MDVIEW_REPO` to point at a fork.

What the installer does:

1. Creates a private Python environment (`~/.local/share/mdview`, or `%LOCALAPPDATA%\mdview` on Windows) with
   the only dependencies: [rich](https://github.com/Textualize/rich),
   [Textual](https://github.com/Textualize/textual), Pillow, and [pygame-ce](https://pyga.me) for mdterm.
2. Puts `mdview` and `mdterm` on your `PATH`.
3. Hooks `cat` for markdown files in bash, zsh, fish and PowerShell (see [Usage](#usage)).
4. On Linux, adds **mdterm** to the app menu, with an icon. Your default terminal is never changed.
5. Runs both self-tests.

Running it again upgrades in place. Nothing outside the paths above is touched.

## Usage

```sh
cat notes.md              # prints it rendered, inline like cat (stays in the scrollback)
cat notes.md other.md     # several markdown files, one after the other
mdview notes.md           # opens the full-screen viewer
mdview notes.md other.md  # several markdown files in one view
mdview -p notes.md        # what the cat hook runs
mdview --selftest         # check the install
```

The `cat` hook is strict: it only takes over when **every** argument is an existing `.md` / `.markdown` file
(any capitalisation) and you are at a terminal. Everything else is the normal `cat`, untouched:

| You type | You get |
|----------|---------|
| `cat notes.md` | printed rendered, inline (`mdview -p`); a table too wide to print opens the viewer |
| `cat notes.txt` | the real cat |
| `cat notes.md notes.txt` | the real cat (a mixed list is never intercepted) |
| `cat -n notes.md`, any flag | the real cat |
| `cat missing.md`, `cat folder.md/` | the real cat and its usual error |
| `cat notes.md \| grep x`, `cat notes.md > copy.md` | the real cat (raw bytes) |
| `echo hi \| cat` | the real cat |

## The viewer

| Key | Action |
|-----|--------|
| click a line of the document's contents | scroll to that section |
| `]` / `[` | next / previous section |
| `1` … `9` | jump straight to section 1 … 9 |
| click a link | `#heading` scrolls, `other.md` opens here, anything else opens in its app |
| `Backspace` | back to the previous file |
| `↑` `↓` `PgUp` `PgDn` `Space` `b` `j` `k`, mouse wheel | scroll |
| `g` / `G` | top / bottom |
| `←` `→` | scroll wide tables and diagrams sideways |
| **`Ctrl+C`**, `q`, `Esc` | quit |

The page uses the whole width. A document's own contents list (the `- [Title](#title)` lines near the top of
most READMEs) is the table of contents: click a line to jump there.

## What it renders

### Formulas

`$…$` inline math becomes Unicode in the text: `$e^{i\pi} + 1 = 0$` shows as *e^(iπ) + 1 = 0*, and
`$x \in \mathbb{R}^n$` as *x ∈ ℝⁿ*. Display math in `$$…$$` or a ```` ```math ```` fence is laid out in two
dimensions: stacked fractions, roots with overbars, sums and limits with their bounds, and matrices,
`cases` and `aligned` blocks with tall brackets.

It understands Greek letters, operators, relations and arrows, `\mathbb` `\mathcal` `\mathfrak`, accents,
`\text`, `\left…\right`, `\binom`, `\boxed` and `\not`. Prices like `$5 and $10`, `\$`, and anything inside
code are left alone.

![Display formulas](docs/screenshots/formulas.png)

### Mermaid diagrams

```` ```mermaid ```` blocks are drawn with box-drawing characters, so they work in every terminal and over SSH:

| Diagram | Drawn as |
|---------|----------|
| `flowchart` / `graph` (TD, LR, BT, RL) | boxes, rounded and decision shapes, arrows, edge labels, loops, `&` fan-out |
| `sequenceDiagram` | participants, lifelines, solid and dashed messages, self-calls, notes, `loop` / `alt` / `opt` / `par`, `autonumber` |
| `classDiagram` | classes with members, inheritance and association arrows |
| `stateDiagram` | states, start ● and end ◉, labelled transitions, choice and fork |
| `erDiagram` | entities with attributes, relations with cardinality |
| `pie` | bar chart with percentages |
| `gantt` | sections and task bars on a date axis |
| `mindmap` | tree |
| `timeline`, `journey`, `gitGraph` | annotated lists |

Any other type is rendered as an image by [mermaid-cli](https://github.com/mermaid-js/mermaid-cli) (`mmdc`)
if you have it, or else shown as source. Every diagram has an **open in mermaid.live ↗** link, and nothing is
sent anywhere unless you click it.

![Flowchart and sequence diagram](docs/screenshots/mermaid-flow.png)
![Pie chart and class diagram](docs/screenshots/mermaid-more.png)

### Images, video and audio

- **Images**: PNG, JPEG, GIF, WebP, BMP and TIFF, local files or `http(s)` URLs. They're scaled to the
  window, sit on the page's black background (transparent areas included), and remote images are cached.
  mdview picks the best way the terminal offers, drawing at the screen's full resolution:

  | Terminal | How the picture is drawn |
  |----------|--------------------------|
  | mdterm | its own image protocol |
  | kitty, Ghostty | kitty graphics, anchored to text cells |
  | WezTerm, iTerm2, mintty | iTerm2 inline images |
  | foot, Konsole, xterm `-ti vt340`, mlterm, Contour | sixel, in strips of one text row |
  | GNOME Terminal, xterm, Terminator, Tilix… on X11 | a borderless child window laid over the terminal |
  | Linux console, tmux, SSH, GNOME on Wayland, Windows | sextant art: 2×3 sub-pixels per character, or half blocks |

  In the viewer, pictures follow scrolling and are clipped at the edges. `mdview -p` prints them into the
  scrollback (the X11 overlay is viewer-only, so `-p` there uses character art).
- **Video** shows its first frame (with `ffmpeg` installed) plus a **▶ Play video** link.
- **Audio** shows a **🔊 Play audio** link.
- **SVG** shows its caption, which opens the file.
- Both markdown `![alt](src)` and HTML `<img>`, `<video>` and `<audio>` work, including `<p align="center">`
  wrappers, linked images and reference-style images.

![An image, a video's first frame and an audio link, drawn by mdterm](docs/screenshots/media.png)

### Links and files

- `[text](#heading)` scrolls to that heading, using GitHub's anchor rules.
- `[text](other.md)` opens that file in the viewer, and **Backspace** brings you back. `other.md#section`
  opens it at that section.
- Any other link (web pages, PDFs, images, folders) opens in your system's default app.

![Following a link to another markdown file](docs/screenshots/files.png)

### Tables, lists and GitHub extras

Boxed tables with right-aligned number columns, headings, nested lists, quotes and syntax-highlighted code.
Also task lists ☐ ☑, footnotes numbered like on GitHub, `> [!NOTE]` / `[!TIP]` / `[!WARNING]` callouts,
`:emoji:` codes and bare URLs. Common README HTML is understood: `<details>`, `<summary>`, `<kbd>`, `<sup>`,
`<sub>`, `<pre>` and centred blocks. YAML front matter is shown too. It copes with Windows line endings,
byte-order marks, broken encodings and very deep nesting.

![Tables and lists](docs/screenshots/tables.png)

## mdterm, the terminal

mdterm ([`mdterm/`](mdterm/README.md)) is a terminal emulator written from scratch for this project. Many
terminals, Ubuntu's GNOME Terminal included, can't show pictures at all. mdterm can, through a small
protocol of its own that mdview speaks. Otherwise it is an everyday xterm-compatible terminal that runs your
shell and the usual tools:
- bash, zsh, fish
- vim / nano, less
- tmux, git
- Python's REPL
- full-screen apps (including Textual ones like the viewer)

![`mdview -p` in mdterm: text, diagrams and a real picture in the scrollback](docs/screenshots/cat.png)

- **Selection and clipboard**: select by dragging, or double-click (word) / triple-click (line);
  Ctrl+Shift+C / Ctrl+Shift+V copy and paste.
- **Scrollback**: wheel or Shift+PgUp/PgDn.
- **Links**: Ctrl+click opens them.
- **Window**: Ctrl+= / Ctrl+- / Ctrl+0 zoom, Ctrl+Shift+N opens a new window.

## Terminals and shells

Tested for this release, on Ubuntu 24.04 with real windows on a separate X display, scripted scrolling and
section jumps, and screenshots:

| Terminal | Text, diagrams, viewer | Pictures |
|----------|------------------------|----------|
| **mdterm** | ✓ | full resolution (mdterm protocol) |
| kitty 0.32 | ✓ | full resolution (kitty graphics) |
| foot 1.16 (Omarchy's terminal; Wayland, run inside weston) | ✓ | full resolution (sixel) |
| xterm 390 `-ti vt340` | ✓ (24-bit colour) | full resolution (sixel, 16 or 256 colour registers) |
| xterm 390 | ✓ (24-bit colour) | full resolution (X11 overlay) |
| GNOME Terminal (VTE 0.76, X11) | ✓ | full resolution (X11 overlay) |

| Shell | `cat` hook | Inside mdterm |
|-------|------------|---------------|
| bash | ✓ | ✓ |
| zsh | ✓ | ✓ |
| fish | ✓ | ✓ |
| PowerShell 5.1 / 7 (Windows) | ✓ (by review; not run here) | — (mdterm needs a POSIX pty) |

mdview also runs on macOS (iTerm2 and WezTerm: full pictures; Terminal.app: half blocks) and in Windows Terminal (sextant art).
mdterm runs on Linux and macOS.

## How it works

1. **Preprocess.** GitHub-only syntax that rich doesn't know is rewritten into plain markdown:
   - math becomes Unicode
   - HTML becomes markdown
   - task lists, callouts, footnotes, emoji and bare URLs are converted
   - standalone images become media blocks

   Code spans and fences are never touched.
2. **Render.** The document is split into blocks. Text goes through rich's markdown renderer with custom
   headings, tables and fences. Tables and diagrams keep their natural width, and images stay images.
3. **Show.** The viewer (Textual) stacks the blocks full width and makes the links clickable. `mdview -p`
   prints them instead.
4. **Images.** Before the viewer starts, mdview asks the terminal about itself in one round trip: kitty
   graphics, XTVERSION, the primary device attributes (sixel), the cell size in pixels and the sixel limits.
   Then it picks an engine (`graphics.py`):
   - **mdterm** and **kitty**: each picture is sent once. The page then holds ordinary text cells marked
     with the picture's id (mdterm: private-use characters `U+100000 + row·256 + col`; kitty: its Unicode
     placeholders). Because the picture is "just text", it scrolls, clips and redraws with the page.
   - **sixel** and **iTerm2**: the viewer leaves a black area and draws the visible part of the picture at
     that screen position after each repaint. Sixels go out one text row at a time, which keeps each one far
     below xterm's 600 KB limit and lets scrolling redraw cached strips.
   - **X11 overlay** (`overlay.py`): for terminals with no image support. mdview finds the terminal's
     window, measures where the text grid sits by drawing two coloured marker blocks and reading them back,
     and shows each picture in a child window of the terminal. Each picture is uploaded to the X server
     once; scrolling only moves its window (and the clip window around it) on every frame, so it keeps up
     with the text. It hides when the terminal loses focus and is gone on exit.
   - Anything else gets sextant art where the terminal draws those characters, otherwise half blocks.

   `MDVIEW_GRAPHICS=mdterm|kitty|iterm|sixel|overlay|sextants|blocks|off` overrides the choice.
5. **Outside a terminal** (pipes, redirects), mdview writes the file's raw bytes, so scripts keep working.

## Project layout

```text
mdview/
├── install.sh, install.ps1    # one-command installers (Linux/macOS, Windows)
├── requirements.txt           # rich, textual, pillow
├── LICENSE                    # MIT
├── mdview/                    # the markdown viewer
│   ├── cli.py                 # arguments, raw passthrough, viewer vs print
│   ├── preprocess.py          # GitHub extras → plain markdown
│   ├── mathtex.py             # LaTeX → Unicode (inline) and 2-D layout (display)
│   ├── mermaid.py             # Mermaid → text diagrams
│   ├── media.py               # images, sextant / half-block art, remote fetch + cache, video frames
│   ├── graphics.py            # terminal detection; mdterm, kitty, iTerm2 and sixel encoders
│   ├── overlay.py             # X11 picture windows for terminals without image support
│   ├── render.py              # rich elements, blocks, inline printer
│   ├── viewer.py              # Textual viewer: section keys, links, history, picture placement
│   └── selftest.py
├── mdterm/                    # the terminal (sub-project, own README and tests)
│   ├── requirements.txt       # pygame-ce, pillow
│   ├── mdterm/                # screen.py (VT parser + grid), window.py, fonts.py, desktop.py
│   └── tests/
├── tests/                     # mdview: features, robustness, image engine, installer
└── docs/                      # demo.md, guide.md, assets/, screenshots/, screenshots.py
```

## Testing

```sh
python -m pytest tests mdterm/tests                           # or: python tests/test_mdview.py, …
MDVIEW_INSTALL_TEST=1 python -m pytest tests/test_install.py   # installer: curl | sh, hooks in bash/zsh/fish
MDVIEW_CORPUS=/usr/share/doc python -m pytest tests/test_robustness.py -k corpus
```

What the suites cover:
- **Rendering**: every renderer, plus fuzzing of the math, Mermaid and markdown parsers and thousands of
  real-world markdown files.
- **Viewer**: driven by Textual's pilot. Quitting with Ctrl+C / q / Esc, section keys, clicking a contents
  line, links and Back, resizing, pictures following the scroll.
- **Image engines**: every encoder decoded back to pixels (mdterm's own parser, a sixel decoder, kitty and
  iTerm2 payloads), sixel strips inside xterm's limits, and detection against fake terminals that answer
  like mdterm, kitty, Ghostty, WezTerm, iTerm2, foot, xterm, GNOME Terminal, tmux and the Linux console.
- **mdterm, VT behaviour**: wrapping, scroll regions, erase/insert, wide and combining characters, colours,
  alternate screen, queries, a garbage fuzz, throughput.
- **mdterm, end to end**: headless windows running real programs, checked down to the pixel:
  - the `mdview -p` images
  - the viewer with keys, mouse clicks on the contents, and Ctrl+C
  - every `cat` hook case
  - keyboard and mouse escape sequences, bracketed paste, resize signals, scrollback and selection
  - bash, zsh, fish, less, nano, the Python REPL, git
- **Installer**: `curl | sh` from a served tarball, re-runs, the menu entry, and that the default terminal
  is left alone (checked in a sandboxed settings backend).

## Troubleshooting

- **`cat` prints raw markdown**: open a new terminal so the hook loads. Check `type cat` (bash/zsh) or
  `functions cat` (fish). In PowerShell, `Get-Command cat` should report a Function; if it doesn't, run
  `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.
- **Images are character art, not photos**: the terminal gave mdview no way to draw pixels. Inside tmux,
  over SSH and in GNOME Terminal on Wayland that's expected. Use mdterm, kitty, foot or WezTerm, or set
  `MDVIEW_GRAPHICS` to the engine your terminal supports (for example `sixel`).
- **A diagram type shows its source**: install mermaid-cli (`npm i -g @mermaid-js/mermaid-cli`).
- **`python3 -m venv` fails on Debian/Ubuntu**: run `sudo apt install python3-venv`.
- **Anything else**: run `mdview --selftest` and `mdterm --selftest`.

## Uninstall

Linux and macOS:

```sh
mdterm --restore-default-terminal
rm -rf ~/.local/share/mdview ~/.local/bin/mdview ~/.local/bin/mdterm ~/.config/fish/conf.d/mdview.fish \
       ~/.local/share/applications/mdterm.desktop ~/.local/share/icons/hicolor/256x256/apps/mdterm.png
# then delete the line ending in "# mdview" from ~/.bashrc / ~/.zshrc / ~/.bash_profile
```

Windows (PowerShell):

```powershell
Remove-Item -Recurse -Force "$env:LOCALAPPDATA\mdview"
# then delete the line ending in "# mdview" from your profile.ps1 files and remove the PATH entry
```

## License

[MIT](LICENSE) © 2026 Rohit Sinha. This covers mdview and mdterm.
