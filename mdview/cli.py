"""`mdview FILE` opens the full-screen viewer in the current terminal, `mdview -p FILE` prints inline (the
`cat` hook uses it). Output that isn't a terminal gets the raw file, like cat."""
import os
import shutil
import sys

USAGE = "usage: mdview [-p] FILE.md...   (default: interactive viewer, -p: print inline)"


def main(argv):
    if argv == ["--selftest"]:
        from mdview.selftest import selftest
        return selftest()
    if argv == ["--version"]:
        from mdview import __version__
        print(__version__)
        return 0
    printing = argv[:1] in (["-p"], ["--print"])
    files = argv[1:] if printing else argv
    if not files or any(f.startswith("-") for f in files):
        print(USAGE, file=sys.stderr)
        return 2
    for f in files:
        if not os.path.isfile(f):
            print(f"mdview: {f}: {'not a file' if os.path.exists(f) else 'No such file'}", file=sys.stderr)
            return 1
    if not sys.stdout.isatty():  # pipes and redirects get the raw bytes, before importing anything heavy
        for f in files:
            with open(f, "rb") as fh:
                shutil.copyfileobj(fh, sys.stdout.buffer)
        return 0
    if not printing and not sys.stdin.isatty():  # the viewer needs keyboard input; print instead
        printing = True
    if printing:
        from mdview.render import print_blocks, render_files
        blocks, wide = render_files(files, shutil.get_terminal_size().columns)
        if not wide:
            return print_blocks(blocks)
    from mdview.viewer import view
    view(files)
    return 0
