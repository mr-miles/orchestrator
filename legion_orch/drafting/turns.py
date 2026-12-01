"""Drafting turns, driven by the wake scheduler (docs/drafting-workspace 03 § 4, 08).

Events come from the browser (answers, leaving the Interview, "That's all for now", comments,
mode switches) and from the engine (a stage opening, feedback); :class:`WakeScheduler` decides
when the stage's agent is woken. Each wake becomes one drafting turn (``ChangeEngine.drafting_turn``,
a consult variant that is never an attempt), one at a time per stage; whatever arrives during a
turn joins the next. A turn that fails is retried once after ``retry_s``; ``agent_seen_rev``
moves only when a turn finishes, so the person's changes are never skipped (10).
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

from .wake import Wake, WakeScheduler

log = logging.getLogger(__name__)
RETRY_S = 30.0
TICK_S = 1.0


class DraftingTurns:
    def __init__(self, ctl: Any, clock: Callable[[], float] = time.monotonic,
                 retry_s: float = RETRY_S):
        self.ctl, self.retry_s = ctl, retry_s
        self.scheduler = WakeScheduler(clock)
        self.enabled = True                 # off: events are dropped (tests that play the agent)
        self.retried: set[tuple[str, str]] = set()
        self.turns: list[tuple[str, str, str, bool | None]] = []    # (change, stage, why, ok)
        # (change, stage, ticket, turn_id, state, message): the drafts view's turn_state (11)
        self.on_state: Callable[..., None] = lambda *a, **k: None

    def event(self, change: str, stage: str, kind: str, detail: str | None = None) -> None:
        """Something the agent should hear about happened (wake.py's triggers)."""
        if not self.enabled:
            return
        for w in self.scheduler.event(change, stage, kind, detail):
            self._start(w)

    def tick(self) -> None:
        for w in self.scheduler.due():
            self._start(w)

    async def loop(self) -> None:
        """The debounce timer, until the controller stops."""
        while not self.ctl.stopping.is_set():
            self.tick()
            await asyncio.sleep(TICK_S)

    def _start(self, w: Wake) -> None:
        self.scheduler.turn_started(w.change, w.stage)
        self.ctl.spawn(self._turn(w))

    async def _turn(self, w: Wake) -> None:
        ce = self.ctl.changes.get(w.change)
        store = self.ctl.drafts
        ok: bool | None = None
        try:
            if ce is not None:
                wake_rev = store._rev(w.change)
                self.on_state(w.change, w.stage, None, None, "waking", None)
                ok = await ce.drafting_turn(w.stage, w.summary())
                if ok:
                    store.set_stage(w.change, w.stage, agent_seen_rev=wake_rev)
                    self.retried.discard((w.change, w.stage))
        except Exception:
            log.exception("drafting turn for %s/%s failed", w.change, w.stage)
            ok = False
        finally:
            self.turns.append((w.change, w.stage, w.summary(), ok))
            if ok is not None:
                again = not ok and (w.change, w.stage) not in self.retried
                self.on_state(w.change, w.stage, None, None, "finished" if ok else "failed",
                              None if ok else "Something went wrong – retrying" if again
                              else "Something went wrong – it will try again on your next change")
            for nxt in self.scheduler.turn_finished(w.change, w.stage):
                self._start(nxt)
        if ok is False and (w.change, w.stage) not in self.retried:
            self.retried.add((w.change, w.stage))
            self.ctl.spawn(self._retry(w))

    async def _retry(self, w: Wake) -> None:
        await asyncio.sleep(self.retry_s)
        self.event(w.change, w.stage, "retry", None)
