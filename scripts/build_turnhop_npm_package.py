#!/usr/bin/env python3
# Modified by the Turnhop project from OpenAI Codex.
"""Build the turnhop npm package from a Turnhop release archive."""

import os
from pathlib import Path
import sys


# Some developer environments set PYTHONSAFEPATH=1, which prevents Python from
# adding the script directory to sys.path. Add it explicitly so the local helper
# package remains importable when this executable is launched from any cwd.
sys.path.insert(0, str(Path(__file__).resolve().parent))
# The helper modules read CODEX_REPO_ROOT. Point it at this checkout even if it
# is set, so that the package is built only from this checkout's code and files.
os.environ["CODEX_REPO_ROOT"] = str(Path(__file__).resolve().parents[1])

from codex_package.turnhop_npm import main

if __name__ == "__main__":
    raise SystemExit(main())
