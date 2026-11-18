"""Held-out test boundary for the Profile 5 ML rebuild (decision D-003).

Every step before s08 must read development rows only. The ``require_*``
guards raise before anything after the boundary can be read.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable

# Start of the signal bar of the first test candidate. Frozen: changing it
# needs a change request in research/p5_ml/CHANGELOG.md.
TEST_START = datetime(2024, 5, 2, 13, 0, tzinfo=timezone.utc)

TimeLike = datetime | str


def to_utc(value: TimeLike) -> datetime:
    """Parse a timezone-aware datetime or an OANDA/ISO-8601 timestamp."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValueError("naive datetime: give an explicit UTC timezone")
        return value.astimezone(timezone.utc)
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    # OANDA sends nanoseconds; Python parses at most microseconds.
    if "." in text:
        head, rest = text.split(".", 1)
        width = len(rest) - len(rest.lstrip("0123456789"))
        digits, zone = rest[:width], rest[width:]
        text = f"{head}.{digits[:6]}{zone}"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError(f"timestamp has no timezone: {value!r}")
    return parsed.astimezone(timezone.utc)


def is_test(signal_time: TimeLike) -> bool:
    """True when the candidate belongs to the held-out test set."""
    return to_utc(signal_time) >= TEST_START


def is_development(signal_time: TimeLike, label_end_time: TimeLike) -> bool:
    """True when both the signal and its whole outcome window precede the test.

    ``label_end_time`` is the close of the last future bar the label may use.
    Candidates whose window crosses the boundary are purged, not truncated.
    """
    return to_utc(signal_time) < TEST_START and to_utc(label_end_time) <= TEST_START


def require_development(
    signal_times: Iterable[TimeLike],
    label_end_times: Iterable[TimeLike] | None = None,
) -> None:
    """Raise if any row is a test row or has an outcome window reaching the test."""
    signals = list(signal_times)
    ends = list(label_end_times) if label_end_times is not None else None
    if ends is not None and len(ends) != len(signals):
        raise ValueError("signal_times and label_end_times differ in length")
    for index, signal in enumerate(signals):
        if is_test(signal):
            raise LeakageError(f"row {index} is a test row (signal {signal})")
        if ends is not None and to_utc(ends[index]) > TEST_START:
            raise LeakageError(
                f"row {index} has an outcome window reaching the test period (ends {ends[index]})"
            )


def require_bars_before_test(bar_times: Iterable[TimeLike]) -> None:
    """Raise if raw market data used for development reaches the test period.

    A bar is allowed only if it closes by TEST_START. Pass bar open times
    with the bar length already added, i.e. close times.
    """
    for index, closed_at in enumerate(bar_times):
        if to_utc(closed_at) > TEST_START:
            raise LeakageError(f"bar {index} closes after the test start ({closed_at})")


class LeakageError(RuntimeError):
    """Development code tried to read the held-out test period."""
