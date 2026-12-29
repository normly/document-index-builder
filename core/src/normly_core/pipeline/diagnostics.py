# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 normly contributors
"""Report failures without repeating what the sources say.

Error messages quote their subject: a database error lists the row it
rejected, a parser error the line it could not read. Logs are kept longer and
read by more people than the sources, so they name the error, never its text.
"""

from __future__ import annotations

import traceback
from pathlib import Path


class BuildRefused(ValueError):
    """A build stopped for a reason whose message holds no source text."""


def describe_error(error: BaseException) -> str:
    """Return the error's type and origin, e.g. `KeyError at runner.py:93`."""
    frames = traceback.extract_tb(error.__traceback__)
    if not frames:
        return type(error).__name__
    # The last frame of our own code says more than one inside a library.
    own = [frame for frame in frames if "normly_core" in Path(frame.filename).parts]
    frame = (own or frames)[-1]
    return f"{type(error).__name__} at {Path(frame.filename).name}:{frame.lineno}"
