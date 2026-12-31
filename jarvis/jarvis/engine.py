"""Takes a request, runs it, and says what happened."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

from .actions import Action
from .intents import parse
from .safety import reason_to_confirm

log = logging.getLogger("jarvis.actions")

# Actions that bring up a window the next step may need.
_OPENS_WINDOW = {"open_app", "open_url", "open_path", "web_search", "compose_email"}


class ActionError(Exception):
    """An action could not be done. The message is shown to the user."""


class Stopped(Exception):
    """The user stopped the job."""


class Declined(Exception):
    """The user said no to a question."""


class Brain(Protocol):
    def run(self, text: str, execute: Callable[[Action], str], stopped: threading.Event) -> str: ...
    def cancel(self) -> None: ...


class Engine:
    def __init__(
        self,
        desktop: Any,
        brain: Brain | None,
        ask: Callable[[str], bool],
        status: Callable[[str], None] = lambda _: None,
    ) -> None:
        self.desktop = desktop
        self.brain = brain
        self.ask = ask
        self.status = status
        self.stopped = threading.Event()
        self._busy = threading.Lock()

    def stop(self) -> None:
        self.stopped.set()
        if self.brain:
            self.brain.cancel()
        self.desktop.cancel()

    def handle(self, text: str) -> str:
        """Run one request to the end and return the reply.

        The caller clears `stopped` when it accepts a request, not here, so a
        stop pressed before the work begins still counts.
        """
        if not self._busy.acquire(blocking=False):
            return "I'm still working. Press Esc twice to stop me."
        start = time.perf_counter()
        lane = "fast"
        try:
            actions = parse(text)
            if actions is not None:
                return self._fast(actions)
            lane = "smart"
            if self.brain is None:
                return "I don't know that command."
            self.status("Thinking")
            reply = self.brain.run(text, lambda a: self._run(a, from_model=True, more=True), self.stopped)
            self._check()
            return reply
        except Stopped:
            log.info("stopped")
            return "Stopped."
        except Declined:
            return "Okay, I left it."
        except ActionError as error:
            log.info("could not do it: %s", error)
            return str(error)
        except Exception:
            log.exception("Request failed")
            return "Something went wrong. The details are in the log."
        finally:
            # The words themselves may be private, so only their number is kept.
            log.info("%s lane, %d words, %.1f s", lane, len(text.split()), time.perf_counter() - start)
            self._busy.release()

    def _fast(self, actions: list[Action]) -> str:
        reply = ""
        for i, action in enumerate(actions):
            reply = self._run(action, from_model=False, more=i < len(actions) - 1)
        return reply

    def _run(self, action: Action, from_model: bool, more: bool) -> str:
        self._check()
        opens = more and action.name in _OPENS_WINDOW
        needs_title = from_model and action.name in ("press_keys", "type_text")
        title = self.desktop.window_title() if needs_title else ""
        if question := reason_to_confirm(action, title, from_model):
            agreed = self.ask(question)
            self._check()
            if not agreed:
                log.info("declined %s", _describe(action))
                raise Declined
        self.status(_describe(action))
        before = self.desktop.window_id() if opens else None
        before_title = self.desktop.window_title() if opens else ""
        start = time.perf_counter()
        try:
            result = getattr(self.desktop, action.name)(**action.args)
        except ActionError as error:
            log.info("failed %s: %s", _describe(action), error)
            raise
        log.info("did %s in %.0f ms", _describe(action), (time.perf_counter() - start) * 1000)
        if opens:
            self.desktop.wait_for_window(before, self.stopped, before_title)
        self._check()
        return result

    def _check(self) -> None:
        if self.stopped.is_set():
            raise Stopped


def _describe(action: Action) -> str:
    # What the user types or writes may be private, so only its length is kept.
    private = {"text", "body"}
    args = ", ".join(f"{k}={f'({len(v)} characters)' if k in private else v}" for k, v in action.args.items())
    return f"{action.name}({args})"
