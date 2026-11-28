"""mdterm: a terminal emulator that shows mdview's images. Usage:
  mdterm [-e COMMAND ...] [--cwd DIR] [--size COLSxROWS] [--font-size N] [--screenshot PNG]
  mdterm --set-default-terminal | --restore-default-terminal | --write-icon PNG | --selftest | --version"""
import argparse
import os
import sys

if not __package__:  # run by path (installed launcher): make the package importable
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main(argv=None):
    p = argparse.ArgumentParser(prog="mdterm", description="Terminal emulator with mdview image support.")
    p.add_argument("-e", "--exec", dest="command", nargs=argparse.REMAINDER, help="command to run instead of your shell")
    p.add_argument("--cwd", "--working-directory", dest="cwd", help="start in this directory")
    p.add_argument("--size", default="110x32", help="window size in cells, COLSxROWS")
    p.add_argument("--font-size", type=int, default=15)
    p.add_argument("--screenshot", help="save the window as PNG when the command exits")
    p.add_argument("--headless", action="store_true", help="no window (testing)")
    p.add_argument("--set-default-terminal", action="store_true")
    p.add_argument("--restore-default-terminal", action="store_true")
    p.add_argument("--write-icon", metavar="PNG")
    p.add_argument("--selftest", action="store_true")
    p.add_argument("--version", action="store_true")
    a = p.parse_args(argv)
    if a.version:
        from mdterm.screen import VERSION
        print(VERSION)
        return 0
    if a.set_default_terminal or a.restore_default_terminal:
        from mdterm.desktop import restore_default, set_default
        return set_default() if a.set_default_terminal else restore_default()
    if a.write_icon:
        os.environ["SDL_VIDEODRIVER"] = "dummy"
        import pygame
        from mdterm.window import make_icon
        pygame.display.init()
        pygame.image.save(make_icon(256), a.write_icon)
        return 0
    if a.selftest:
        from mdterm.selftest import selftest
        return selftest()
    cols, _, rows = a.size.lower().partition("x")
    from mdterm.window import Terminal
    term = Terminal(a.command or None, int(cols or 110), int(rows or 32), a.font_size, a.cwd, headless=a.headless)
    return term.run(screenshot=a.screenshot)


if __name__ == "__main__":
    sys.exit(main())
