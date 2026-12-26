"""Launch the ProPresenter library tool."""

from __future__ import annotations

import argparse
from pathlib import Path

from pplib.sample import write_sample_library
from pplib.ui_main import run


def main() -> int:
    parser = argparse.ArgumentParser(description="Search and edit a ProPresenter song library.")
    parser.add_argument("--library", type=Path, help="Libraries folder to index")
    parser.add_argument("--playlists", type=Path, help="Playlists folder")
    parser.add_argument("--sample", type=Path, help="Write a sample library to this folder and open it")
    args = parser.parse_args()
    library = args.library
    playlists = args.playlists
    if args.sample:
        write_sample_library(args.sample)
        library = args.sample / "Libraries"
        playlists = args.sample / "Playlists"
    return run(library, playlists)


if __name__ == "__main__":
    raise SystemExit(main())
