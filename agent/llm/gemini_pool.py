"""Free-tier Gemini pool shared by QuantBrain agents.

Rotates across API keys and models on quota errors (the same scheme as the
banking chatbot): a 429 moves to the next key; when every key is exhausted for
a model, the next model is tried from the first key (each model has its own
daily quota per key).

* Daily-quota exhaustion is remembered until the Pacific-time reset in a state
  file shared by every agent process on the machine (file-locked, merged on
  every update), so one agent never retries keys another has used up, and a
  restart does not hammer them again. Keys are recorded by a short SHA-256
  fingerprint, never in clear text.
* A per-minute 429 only cools that key down for 65 seconds, in-process.
* Calls use Gemini's REST API directly (standard library only) with native
  function calling, so no SDK is needed.

Agents depend on the ``ChatModel`` protocol, so another provider can be added
without changing them (model-agnostic runtime).
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence

API_ROOT = "https://generativelanguage.googleapis.com/v1beta/models"
# Free-tier daily quotas reset at midnight Pacific time; UTC-8 is used as a
# conservative boundary (in summer the reset is an hour earlier).
_QUOTA_DAY_OFFSET = timedelta(hours=-8)


class PoolExhausted(RuntimeError):
    """Every key is out of quota for every model until the daily reset."""


class ModelCallFailed(RuntimeError):
    """A non-quota failure (bad request, network) after retries."""


class ChatModel(Protocol):
    def generate(
        self,
        contents: Sequence[Mapping[str, Any]],
        *,
        system: str,
        tools: Sequence[Mapping[str, Any]] = (),
    ) -> Mapping[str, Any]:
        """Return the model's reply content: {"role": "model", "parts": [...]}."""


Transport = Callable[[str, bytes, Mapping[str, str], float], tuple[int, bytes]]


def _urllib_transport(url: str, body: bytes, headers: Mapping[str, str], timeout: float) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, method="POST", headers=dict(headers))
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def _is_daily_quota(raw: bytes) -> bool:
    """Tell a daily quota 429 from a short per-minute rate limit."""
    text = raw.decode("utf-8", "replace").lower()
    if "perminute" in text or "per minute" in text or "per_minute" in text:
        return False
    return "perday" in text or "per day" in text or "per_day" in text or "daily" in text


def key_fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]


@contextlib.contextmanager
def _file_lock(path: Path):
    """Exclusive lock shared by every process using the same state file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+") as handle:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)  # retries for up to 10 s
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def quota_day(now: datetime | None = None) -> str:
    moment = (now or datetime.now(timezone.utc)) + _QUOTA_DAY_OFFSET
    return moment.date().isoformat()


@dataclass
class GeminiPool:
    keys: Sequence[str]
    models: Sequence[str] = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite")
    state_path: Path | None = None
    timeout: float = 60.0
    transport: Transport = _urllib_transport
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    sleep: Callable[[float], None] = time.sleep
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _exhausted: dict[str, set[str]] = field(default_factory=dict, init=False, repr=False)
    _day: str = field(default="", init=False, repr=False)
    _cooldown: dict[tuple[str, int], float] = field(default_factory=dict, init=False, repr=False)
    monotonic: Callable[[], float] = time.monotonic
    last_used: str = field(default="", init=False)

    def __post_init__(self) -> None:
        if not self.keys:
            raise ValueError("the Gemini key pool is empty")
        self._ids = [key_fingerprint(key) for key in self.keys]
        self._sync()

    @classmethod
    def from_key_file(cls, path: Path, **kwargs: Any) -> "GeminiPool":
        keys = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.strip().startswith("#")]
        return cls(keys=keys, **kwargs)

    # --- quota bookkeeping ---------------------------------------------------

    def _roll_day(self) -> None:
        today = quota_day(self.clock())
        if today != self._day:
            self._day, self._exhausted = today, {}

    def _sync(self, mark: tuple[str, str] | None = None) -> None:
        """Merge exhaustion records with the shared state file (and add ``mark``)."""
        with self._lock:
            self._roll_day()
            if mark:
                self._exhausted.setdefault(mark[0], set()).add(mark[1])
            if not self.state_path:
                return
            with _file_lock(self.state_path.with_suffix(".lock")):
                try:
                    saved = json.loads(self.state_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    saved = {}
                if saved.get("day") == self._day:
                    for model, ids in (saved.get("exhausted") or {}).items():
                        self._exhausted.setdefault(model, set()).update(str(i) for i in ids if isinstance(i, str))
                payload = {"day": self._day, "exhausted": {m: sorted(v) for m, v in self._exhausted.items()}}
                if payload != saved:
                    temporary = self.state_path.with_suffix(".tmp")
                    temporary.write_text(json.dumps(payload), encoding="utf-8")
                    os.replace(temporary, self.state_path)

    def remaining(self) -> dict[str, int]:
        """Keys still usable today, per model (as recorded by every agent)."""
        self._sync()
        with self._lock:
            return {m: sum(1 for i in self._ids if i not in self._exhausted.get(m, set())) for m in self.models}

    # --- calls ---------------------------------------------------------------

    def generate(self, contents, *, system, tools=()) -> Mapping[str, Any]:
        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": list(contents),
            "generationConfig": {"temperature": 0.2},
        }
        if tools:
            body["tools"] = [{"functionDeclarations": list(tools)}]
        payload = json.dumps(body).encode("utf-8")
        last_error = "no attempt"
        self._sync()  # pick up keys other agents have exhausted
        for model in self.models:
            for index, key in enumerate(self.keys):
                with self._lock:
                    self._roll_day()
                    if self._ids[index] in self._exhausted.get(model, set()):
                        continue
                    if self._cooldown.get((model, index), 0.0) > self.monotonic():
                        continue
                status, raw = self._call_with_retry(model, key, payload)
                if status == 200:
                    reply = json.loads(raw.decode("utf-8"))
                    candidates = reply.get("candidates") or []
                    if not candidates or "content" not in candidates[0]:
                        reason = (candidates[0].get("finishReason") if candidates else None) or reply.get("promptFeedback")
                        raise ModelCallFailed(f"model returned no content ({reason})")
                    self.last_used = f"{model} key#{index + 1}"
                    return candidates[0]["content"]
                if status == 429:
                    daily = _is_daily_quota(raw)
                    if daily:
                        self._sync(mark=(model, self._ids[index]))
                    else:
                        with self._lock:
                            self._cooldown[(model, index)] = self.monotonic() + 65.0
                    last_error = f"{model} key#{index + 1} {'daily' if daily else 'per-minute'} quota"
                    continue
                raise ModelCallFailed(f"{model} returned HTTP {status}: {raw[:300].decode('utf-8', 'replace')}")
        raise PoolExhausted(f"all {len(self.keys)} keys exhausted for {', '.join(self.models)} ({last_error})")

    def _call_with_retry(self, model: str, key: str, payload: bytes) -> tuple[int, bytes]:
        url = f"{API_ROOT}/{model}:generateContent"
        headers = {"Content-Type": "application/json", "x-goog-api-key": key}
        for attempt in range(3):
            try:
                status, raw = self.transport(url, payload, headers, self.timeout)
            except (urllib.error.URLError, TimeoutError, OSError) as error:
                status, raw = 0, str(error).encode()
            if status in (0, 500, 502, 503, 504) and attempt < 2:
                self.sleep(2 ** attempt)
                continue
            if status == 0:
                raise ModelCallFailed(f"network error calling {model}: {raw.decode('utf-8', 'replace')[:200]}")
            return status, raw
        return status, raw
