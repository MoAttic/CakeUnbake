"""The pytest plugin that fails a test over its budget of processor time, set up and tear down included.

Wall time refuses nothing, for a busy machine only makes a test wait. A test over the budget runs again up to twice,
and its least time counts. So the first import of a module or a noisy neighbour costs a test nothing.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Generator
from typing import NamedTuple

import pytest
from _pytest.runner import runtestprotocol

from self_guard.config import load

TRIES = 3
MILLISECONDS = 1000


def processor_ms() -> float:
    """The processor time of this process and of each child it waited for."""
    children = os.times()
    return MILLISECONDS * (time.process_time() + children.children_user + children.children_system)


def run_again(item: pytest.Item, nextitem: pytest.Item | None) -> None:
    """Run a test once more without a report."""
    runtestprotocol(item, log=False, nextitem=nextitem)


class Over(NamedTuple):
    """A test over the budget and its least time."""

    test: str
    spent: float


class CpuGate:
    """Times every test and turns a green run red when one is over the budget."""

    def __init__(
        self,
        budget_ms: int,
        clock: Callable[[], float] = processor_ms,
        rerun: Callable[[pytest.Item, pytest.Item | None], None] = run_again,
    ) -> None:
        self.budget_ms = budget_ms
        self.over: list[Over] = []
        self._clock = clock
        self._rerun = rerun

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_protocol(
        self, item: pytest.Item, nextitem: pytest.Item | None
    ) -> Generator[None, object, object]:
        """Time one test, and time it again while it is over the budget."""
        start = self._clock()
        result = yield
        spent = self._clock() - start
        for _ in range(TRIES - 1):
            if spent <= self.budget_ms:
                return result
            start = self._clock()
            self._rerun(item, nextitem)
            spent = min(spent, self._clock() - start)
        if spent > self.budget_ms:
            self.over.append(Over(item.nodeid, spent))
        return result

    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        """Fail the run."""
        if self.over and exitstatus == pytest.ExitCode.OK:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED

    def pytest_terminal_summary(self, terminalreporter: pytest.TerminalReporter) -> None:
        """Name each test over the budget."""
        for test, spent in self.over:
            terminalreporter.write_line(f"test.cpu-time: {test} took {spent:.0f} ms of at most {self.budget_ms} ms")


def pytest_configure(config: pytest.Config) -> None:
    """Put the gate in every run, with the budget of the tracked config."""
    config.pluginmanager.register(CpuGate(load(config.rootpath).limits.test_cpu_ms), "self_guard_cpu_gate")
