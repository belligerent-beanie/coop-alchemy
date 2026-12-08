"""Keeps the files a command-line option names inside folders this project works with.

Approved: the game's own folder, the folder the command was started from (not the home folder or above), ALCHEMY_DATA_DIR, the live folder
(ALCHEMY_LIVE_DIR, or coop-alchemy-live next to this one) and the system's temporary folder.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path


class OutsideFolders(OSError, ValueError):
    """A path outside the approved folders; both bases, so existing "cannot read it" handling reports it."""


def approved(path: str | Path) -> str:
    """The real path (symbolic links and ".." resolved), or OutsideFolders."""
    resolved = os.path.realpath(path)
    here = os.path.dirname(os.path.abspath(__file__))
    live = os.environ.get("ALCHEMY_LIVE_DIR") or os.path.join(os.path.dirname(here), "coop-alchemy-live")
    # started from the drive root or from a folder that holds the home folder, "the current folder" would approve everything
    cwd = os.path.realpath(os.getcwd())
    if os.path.join(os.path.realpath(os.path.expanduser("~")), "").startswith(os.path.join(cwd, "")):
        cwd = ""
    for folder in (here, cwd, os.environ.get("ALCHEMY_DATA_DIR"), live, tempfile.gettempdir()):
        if not folder:
            continue
        root = os.path.realpath(folder)
        if resolved == root or resolved.startswith(os.path.join(root, "")):
            return resolved
    raise OutsideFolders(f"{path} is outside the folders this may use: put it in the game's folder, "
                         "or set ALCHEMY_DATA_DIR to the folder that holds it")
