"""Small file helpers that behave the same on macOS, Linux and Windows."""

from __future__ import annotations

import os
import time

_REPLACE_ATTEMPTS = 20
_REPLACE_RETRY_SECONDS = 0.05


def replace_file(source: str | os.PathLike[str], target: str | os.PathLike[str]) -> None:
    """Atomically move ``source`` over ``target``.

    On Windows the replace fails while another handle has ``target`` open, for
    example a concurrent reader or an antivirus scan. Those holds last a few
    milliseconds, so retry briefly before giving up.
    """

    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if os.name != "nt" or attempt == _REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(_REPLACE_RETRY_SECONDS)
