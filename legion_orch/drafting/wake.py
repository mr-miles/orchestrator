"""When to wake a stage's agent (docs/drafting-workspace/08 § When answers reach the agent).

A pure scheduler: it is told what happened and when, and says which wakes are due. Legion
(M4) feeds it events, calls :meth:`WakeScheduler.due` on a timer, and starts a drafting turn
for each wake it returns.

* One **pending wake per stage** collects reasons until it fires.
* Answers (an answer, Agree, Not sure) are debounced: the wake fires **30 s** after the last
  one, and at most **2 minutes** after the first one still waiting – however fast the person
  keeps answering.
* Leaving the Interview fires at once if answers are waiting; "That's all for now", a comment,
  *Ask the agent about this*, a mode switch, feedback, a stage opening and ``upstream_changed``
  fire at once. Firing takes everything waiting with it.
* While a turn runs nothing fires: every trigger joins the pending wake, which fires once when
  the turn finishes. A turn is never interrupted.
* Plain section edits never wake the agent; they reach it with the next wake.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

DEBOUNCE_S = 30.0
MAX_WAIT_S = 120.0

ANSWERS = ("answer", "agree", "not_sure", "out_of_scope")
IMMEDIATE = ("done_for_now", "comment", "ask_agent", "mode", "feedback", "stage_opened",
             "upstream_changed", "retry")
LEAVE = "leave"


@dataclass
class Wake:
    change: str
    stage: str
    reasons: list[str]

    def summary(self) -> str:
        """The wake message's "Why you were woken" (03 § Wake message)."""
        n = sum(r.startswith("answer") for r in self.reasons)
        rest = [r for r in self.reasons if not r.startswith("answer")]
        parts = ([f"{n} answer{'s' if n > 1 else ''}"] if n else []) + list(dict.fromkeys(rest))
        return "; ".join(parts)


@dataclass
class _Pending:
    reasons: list[str] = field(default_factory=list)
    first_answer: float | None = None
    last_answer: float | None = None
    now: bool = False                   # an immediate trigger is waiting

    def answers(self) -> bool:
        return self.first_answer is not None


class WakeScheduler:
    def __init__(self, clock: Callable[[], float] = time.monotonic,
                 debounce_s: float = DEBOUNCE_S, max_wait_s: float = MAX_WAIT_S):
        self.clock, self.debounce_s, self.max_wait_s = clock, debounce_s, max_wait_s
        self.pending: dict[tuple[str, str], _Pending] = {}
        self.running: set[tuple[str, str]] = set()

    def event(self, change: str, stage: str, kind: str, detail: str | None = None) -> list[Wake]:
        """Something happened; returns the wakes due now (at most this stage's)."""
        key, now = (change, stage), self.clock()
        p = self.pending.setdefault(key, _Pending())
        reason = kind if detail is None else f"{kind}: {detail}"
        if kind in ANSWERS:
            p.reasons.append(f"answer {detail}" if detail else "answer")
            p.first_answer = p.first_answer if p.first_answer is not None else now
            p.last_answer = now
        elif kind == LEAVE:
            if p.answers():
                p.now = True
        elif kind in IMMEDIATE:
            p.reasons.append(reason)
            p.now = True
        else:
            raise ValueError(f"unknown wake trigger {kind!r}")
        if not p.reasons and not p.answers():
            del self.pending[key]
        return self._fire([key])

    def due(self) -> list[Wake]:
        """Wakes whose debounce or maximum wait has run out (call on a timer)."""
        return self._fire(list(self.pending))

    def next_due(self) -> float | None:
        """When :meth:`due` next has something to return, for the timer."""
        times = []
        for key, p in self.pending.items():
            if key in self.running:
                continue
            if p.now:
                return self.clock()
            if p.answers():
                times.append(min(p.last_answer + self.debounce_s, p.first_answer + self.max_wait_s))
        return min(times, default=None)

    def turn_started(self, change: str, stage: str) -> None:
        self.running.add((change, stage))

    def turn_finished(self, change: str, stage: str) -> list[Wake]:
        """The turn ended (finished or failed): anything that arrived meanwhile fires now."""
        key = (change, stage)
        self.running.discard(key)
        p = self.pending.get(key)
        if p is not None and (p.reasons or p.answers()):
            p.now = True
        return self._fire([key])

    def _fire(self, keys: list[tuple[str, str]]) -> list[Wake]:
        now, out = self.clock(), []
        for key in keys:
            p = self.pending.get(key)
            if p is None or key in self.running:
                continue
            ready = p.now or (p.answers() and (now - p.last_answer >= self.debounce_s
                                               or now - p.first_answer >= self.max_wait_s))
            if ready:
                del self.pending[key]
                out.append(Wake(key[0], key[1], p.reasons))
        return out
