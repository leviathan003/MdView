import sys

if not __package__:  # run by path (the installed launcher): make the package importable
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mdview.cli import main  # noqa: E402

sys.exit(main(sys.argv[1:]))
