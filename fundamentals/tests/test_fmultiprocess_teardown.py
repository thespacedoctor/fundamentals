"""Tests that ``fmultiprocess`` tears its worker pool down however the map ends.

The tests are plain pytest functions and need no settings file or database.

Each test finds the pool's workers through the ``pool_workers`` fixture, which records every
``multiprocess`` pool created during the test. Other child processes of the test run (for
example under pytest-xdist) are never counted, so the file is safe to run in parallel.
"""

import contextlib
import gc
import importlib
import logging
import os
import signal
import subprocess
import sys
import textwrap
import threading
import time
from types import SimpleNamespace

import multiprocess
import multiprocess.pool as pool_module
import pytest

fmultiprocess_module = importlib.import_module("fundamentals.fmultiprocess")

# HOW LONG A POOL WORKER GETS TO EXIT ON ITS OWN BEFORE IT COUNTS AS LEAKED
WORKER_EXIT_GRACE_SECONDS = 5.0
# THE ONE INPUT ON WHICH THE TASK RAISES, SO THE MAP FAILS PART-WAY THROUGH
FAILING_TASK_INPUT = 3
# A TASK THAT OUTLASTS ANY TIMEOUT USED HERE
LONG_TASK_SECONDS = 60
# HOW LONG A BLOCKED terminate IS HELD IN THE TEST THAT BLOCKS IT, BEFORE A WATCHDOG FREES IT
BLOCKED_TERMINATE_WATCHDOG_SECONDS = 10
# HARD LIMIT FOR THE SUBPROCESS TESTS, SO A HANG FAILS THE TEST RATHER THAN THE SUITE
SUBPROCESS_HARD_TIMEOUT_SECONDS = 60

PACKAGE_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)


def task_that_fails_once(value, log):
    if value == FAILING_TASK_INPUT:
        raise ValueError("synthetic task failure")
    return value


def task_that_sleeps(value):
    time.sleep(LONG_TASK_SECONDS)
    return value


def task_that_doubles(value):
    return value * 2


def communicate_or_fail(process, timeout, failMessage):
    """Return ``(stdout, stderr)`` of a script, or kill its process group, reap it and fail."""
    try:
        return process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        pytest.fail(failMessage)
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)


@pytest.fixture
def log():
    return logging.getLogger("test_fmultiprocess_teardown")


@pytest.fixture
def cyclic_gc_disabled():
    """Turn the cyclic garbage collector off, so only explicit teardown frees the pool."""
    gc.collect()
    wasEnabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if wasEnabled:
            gc.enable()
        gc.collect()


class PoolWorkerTracker:
    """Records the pools created during a test and reports their workers that still run."""

    def __init__(self):
        self.pools = []

    def alive(self):
        return [
            worker
            for pool in self.pools
            for worker in list(getattr(pool, "_pool", []))
            if worker.is_alive()
        ]

    def alive_after_grace(self):
        deadline = time.time() + WORKER_EXIT_GRACE_SECONDS
        while self.alive() and time.time() < deadline:
            time.sleep(0.05)
        return self.alive()

    def kill_all(self):
        """Stop every worker this test started, so none outlives a failing test."""
        gc.collect()
        for worker in self.alive():
            with contextlib.suppress(Exception):
                worker.kill()
        self.alive_after_grace()


@pytest.fixture
def pool_workers(monkeypatch):
    tracker = PoolWorkerTracker()
    originalInit = pool_module.Pool.__init__

    def recordingInit(self, *args, **kwargs):
        # RECORD BEFORE CONSTRUCTION SO A POOL THAT FAILS PART-WAY IS STILL TRACKED
        tracker.pools.append(self)
        originalInit(self, *args, **kwargs)

    monkeypatch.setattr(pool_module.Pool, "__init__", recordingInit)
    try:
        yield tracker
    finally:
        tracker.kill_all()


def test_fmultiprocess_returns_results_in_input_order(log):
    from fundamentals import fmultiprocess

    # ARRANGE
    inputArray = list(range(10))

    # ACT
    results = fmultiprocess(
        log=log, function=task_that_doubles, inputArray=inputArray, poolSize=2
    )

    # ASSERT
    assert results == [value * 2 for value in inputArray]


def test_fmultiprocess_stops_its_workers_when_a_task_raises(
    log, cyclic_gc_disabled, pool_workers
):
    from fundamentals import fmultiprocess

    # ACT
    with pytest.raises(ValueError, match="synthetic task failure"):
        fmultiprocess(
            log=log,
            function=task_that_fails_once,
            inputArray=list(range(8)),
            poolSize=2,
        )

    # ASSERT: THE CALL REALLY STARTED A POOL, AND NONE OF ITS WORKERS STILL RUNS
    assert len(pool_workers.pools) == 1
    assert pool_workers.alive_after_grace() == []


def test_fmultiprocess_stops_its_workers_when_three_calls_fail(
    log, cyclic_gc_disabled, pool_workers
):
    from fundamentals import fmultiprocess

    # ACT
    for _ in range(3):
        with pytest.raises(ValueError, match="synthetic task failure"):
            fmultiprocess(
                log=log,
                function=task_that_fails_once,
                inputArray=list(range(8)),
                poolSize=2,
            )

    # ASSERT
    assert len(pool_workers.pools) == 3
    assert pool_workers.alive_after_grace() == []


def test_fmultiprocess_stops_its_workers_when_the_progress_bar_times_out(
    log, cyclic_gc_disabled, pool_workers
):
    from fundamentals import fmultiprocess

    # ARRANGE
    startTime = time.time()

    # ACT
    with pytest.raises(TimeoutError, match="timeout limit"):
        fmultiprocess(
            log=log,
            function=task_that_sleeps,
            inputArray=[1, 2],
            poolSize=2,
            timeout=1,
            progressBar=True,
        )
    elapsed = time.time() - startTime

    # ASSERT: THE TEARDOWN RETURNED PROMPTLY AND LEFT NO WORKER BEHIND
    assert len(pool_workers.pools) == 1
    assert elapsed < LONG_TASK_SECONDS / 2
    assert pool_workers.alive_after_grace() == []


def test_fmultiprocess_stops_its_workers_when_get_times_out(
    log, cyclic_gc_disabled, pool_workers
):
    from fundamentals import fmultiprocess

    # ARRANGE
    startTime = time.time()

    # ACT
    with pytest.raises(multiprocess.TimeoutError):
        fmultiprocess(
            log=log,
            function=task_that_sleeps,
            inputArray=[1, 2],
            poolSize=2,
            timeout=1,
        )
    elapsed = time.time() - startTime

    # ASSERT: THE TEARDOWN RETURNED PROMPTLY AND LEFT NO WORKER BEHIND
    assert len(pool_workers.pools) == 1
    assert elapsed < LONG_TASK_SECONDS / 2
    assert pool_workers.alive_after_grace() == []


def test_fmultiprocess_stops_its_workers_when_map_async_fails(
    log, cyclic_gc_disabled, pool_workers, monkeypatch
):
    from fundamentals import fmultiprocess

    # ARRANGE
    def failingMapAsync(self, *args, **kwargs):
        raise RuntimeError("synthetic map_async failure")

    monkeypatch.setattr(pool_module.Pool, "map_async", failingMapAsync)

    # ACT
    with pytest.raises(RuntimeError, match="synthetic map_async failure"):
        fmultiprocess(
            log=log, function=task_that_doubles, inputArray=[1, 2], poolSize=2
        )

    # ASSERT
    assert len(pool_workers.pools) == 1
    assert pool_workers.alive_after_grace() == []


def test_fmultiprocess_terminates_the_pool_when_interrupted_during_clean_shutdown(
    log, cyclic_gc_disabled, pool_workers, monkeypatch
):
    from fundamentals import fmultiprocess

    # ARRANGE: THE MAP SUCCEEDS, THEN CTRL-C ARRIVES DURING THE FIRST join()
    originalJoin = pool_module.Pool.join
    originalTerminate = pool_module.Pool.terminate
    joinCalls = []
    terminateCalls = []

    def interruptedJoin(self):
        joinCalls.append(self)
        if len(joinCalls) == 1:
            raise KeyboardInterrupt
        originalJoin(self)

    def recordingTerminate(self):
        terminateCalls.append(self)
        originalTerminate(self)

    monkeypatch.setattr(pool_module.Pool, "join", interruptedJoin)
    monkeypatch.setattr(pool_module.Pool, "terminate", recordingTerminate)

    # ACT
    with pytest.raises(KeyboardInterrupt):
        fmultiprocess(
            log=log, function=task_that_doubles, inputArray=[1, 2], poolSize=2
        )

    # ASSERT: THE POOL WAS TERMINATED AND JOINED, AND NO WORKER SURVIVED
    assert len(terminateCalls) >= 1
    assert len(joinCalls) >= 2
    assert pool_workers.alive_after_grace() == []


# THIS BLOCK STANDS IN FOR EVERY WEDGE, INCLUDING THE RESULT-HANDLER ONE (A WORKER STOPPED HALFWAY
# THROUGH SENDING A LARGE RESULT). THAT ONE WAS REPRODUCED BY HAND WITH SIX WORKERS AND 150 MB
# RESULTS, BUT IT DEPENDS ON TIMING AND NEEDS GIGABYTES, SO NO TEST PROVOKES IT FOR REAL
def test_fmultiprocess_kills_the_workers_and_returns_when_terminate_does_not_return(
    log, cyclic_gc_disabled, pool_workers, monkeypatch, caplog
):
    from fundamentals import fmultiprocess

    # ARRANGE: Pool.terminate BLOCKS BEFORE IT STOPS THE WORKERS, AS IT DOES WHEN THE POOL'S
    # TASK HANDLER IS WEDGED ON A FULL PIPE
    releaseTerminate = threading.Event()
    originalHelp = pool_module.Pool._help_stuff_finish

    def blockedHelp(*args):
        releaseTerminate.wait()
        originalHelp(*args)

    monkeypatch.setattr(
        pool_module.Pool, "_help_stuff_finish", staticmethod(blockedHelp)
    )
    monkeypatch.setattr(
        sys.modules["fundamentals.fmultiprocess"], "POOL_TEARDOWN_TIMEOUT", 0.5
    )
    # A WATCHDOG FREES terminate, SO A REGRESSION FAILS THE TEST INSTEAD OF HANGING IT
    watchdog = threading.Timer(BLOCKED_TERMINATE_WATCHDOG_SECONDS, releaseTerminate.set)
    watchdog.daemon = True
    watchdog.start()
    startTime = time.time()

    # ACT
    try:
        with pytest.raises(multiprocess.TimeoutError):
            fmultiprocess(
                log=log,
                function=task_that_sleeps,
                inputArray=[1, 2],
                poolSize=2,
                timeout=1,
            )
        elapsed = time.time() - startTime
        workersAlive = pool_workers.alive_after_grace()
    finally:
        watchdog.cancel()
        releaseTerminate.set()

    # ASSERT: THE CALL RETURNED WHILE terminate WAS STILL BLOCKED, AND THE WORKERS WERE KILLED
    assert any("until the interpreter exits" in r.getMessage() for r in caplog.records)
    assert len(pool_workers.pools) == 1
    assert elapsed < BLOCKED_TERMINATE_WATCHDOG_SECONDS / 2
    assert workersAlive == []


# ---------------------------------------------------------------------------------------------
# _stop_pool ON A FAKE POOL: THE TIME BOUND, THE KILL PASS AND THE REPLACEMENT RACE
# ---------------------------------------------------------------------------------------------

# SHORT LIMITS FOR THE FAKE-POOL TESTS, PATCHED OVER THE MODULE CONSTANTS
FAKE_TEARDOWN_TIMEOUT = 0.4
FAKE_KILL_GRACE = 0.3
FAKE_BOUND_MARGIN = 0.4


class FakeWorker:
    """A pool worker that records its calls and can fail or refuse to die.

    ``aliveError`` is raised by the first ``is_alive`` call only, as an interrupt would be.
    """

    def __init__(
        self,
        name,
        events,
        isStuck=False,
        aliveError=None,
        killError=None,
        joinError=None,
    ):
        self.name = name
        self.events = events
        self.isStuck = isStuck
        self.aliveError = aliveError
        self.killError = killError
        self.joinError = joinError
        self.isKilled = False

    def is_alive(self):
        if self.aliveError is not None:
            error, self.aliveError = self.aliveError, None
            raise error
        return self.isStuck or not self.isKilled

    def kill(self):
        self.events.append(("kill", self.name))
        if self.killError is not None:
            raise self.killError
        self.isKilled = True

    def join(self, timeout=None):
        self.events.append(("join", self.name))
        if self.joinError is not None:
            error, self.joinError = self.joinError, None
            raise error
        if self.isStuck and timeout:
            time.sleep(timeout)


class FakePool:
    """A pool whose ``terminate`` blocks until released, as a wedged ``Pool.terminate`` does."""

    def __init__(self, workers, workerHandler=None, terminateError=None):
        self._pool = workers
        self._worker_handler = workerHandler
        self.release = threading.Event()
        self.terminateError = terminateError

    def terminate(self):
        if self.terminateError is not None:
            raise self.terminateError
        self.release.wait()

    def join(self):
        pass


@pytest.fixture
def stop_pool(monkeypatch):
    """Return ``_stop_pool`` with short limits, and free every fake pool it left blocked."""
    module = fmultiprocess_module
    monkeypatch.setattr(module, "POOL_TEARDOWN_TIMEOUT", FAKE_TEARDOWN_TIMEOUT)
    monkeypatch.setattr(module, "POOL_KILL_GRACE", FAKE_KILL_GRACE)
    pools = []

    def run(pool, log):
        pools.append(pool)
        return module._stop_pool(pool, log)

    yield run
    for pool in pools:
        pool.release.set()


def test_stop_pool_bounds_the_whole_teardown_when_workers_do_not_die(log, stop_pool):
    # ARRANGE: FIVE WORKERS THAT NEVER EXIT, AND A BLOCKED terminate
    events = []
    workers = [FakeWorker(f"w{i}", events, isStuck=True) for i in range(5)]
    pool = FakePool(workers)
    startTime = time.monotonic()

    # ACT
    stop_pool(pool, log)
    elapsed = time.monotonic() - startTime

    # ASSERT: ONE DEADLINE FOR ALL OF IT, NOT ONE JOIN TIMEOUT PER WORKER
    assert elapsed < FAKE_TEARDOWN_TIMEOUT + FAKE_KILL_GRACE + FAKE_BOUND_MARGIN


def test_stop_pool_kills_every_worker_before_it_joins_any(log, stop_pool):
    # ARRANGE
    events = []
    workers = [FakeWorker(f"w{i}", events) for i in range(3)]

    # ACT
    stop_pool(FakePool(workers), log)

    # ASSERT
    kinds = [kind for kind, _ in events]
    assert kinds.count("kill") == 3
    assert kinds.index("join") > max(
        i for i, kind in enumerate(kinds) if kind == "kill"
    )


def test_stop_pool_skips_workers_that_are_closed_or_gone(log, stop_pool, caplog):
    # ARRANGE: TWO WORKERS FAIL IN THE WAYS A CLOSED OR REAPED PROCESS DOES
    events = []
    workers = [
        FakeWorker("closed", events, aliveError=ValueError("process object is closed")),
        FakeWorker("gone", events, killError=ProcessLookupError()),
        FakeWorker("healthy", events),
    ]

    # ACT
    with caplog.at_level(logging.WARNING, logger=log.name):
        stop_pool(FakePool(workers), log)

    # ASSERT: NO ERROR ESCAPED, THE HEALTHY WORKER WAS KILLED, AND THE EXPECTED ERRORS ARE NOT LOGGED
    assert ("kill", "healthy") in events
    assert not any("closed" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize(
    "killError",
    [PermissionError("not allowed"), RuntimeError("synthetic kill failure")],
)
def test_stop_pool_logs_a_worker_that_cannot_be_killed_and_kills_the_rest(
    log, stop_pool, caplog, killError
):
    # ARRANGE
    events = []
    workers = [
        FakeWorker("failing", events, killError=killError),
        FakeWorker("healthy", events),
    ]

    # ACT
    with caplog.at_level(logging.WARNING, logger=log.name):
        stop_pool(FakePool(workers), log)

    # ASSERT: THE FAILURE IS LOGGED, DOES NOT ESCAPE, AND THE NEXT WORKER IS STILL KILLED
    assert ("kill", "healthy") in events
    assert any(str(killError) in r.getMessage() for r in caplog.records)


def test_stop_pool_retries_a_worker_that_was_interrupted_while_probed(log, stop_pool):
    # ARRANGE: A SECOND CTRL-C ARRIVES WHILE THE FIRST WORKER IS PROBED, ONCE
    events = []
    workers = [
        FakeWorker("interrupted", events, aliveError=KeyboardInterrupt()),
        FakeWorker("second", events),
        FakeWorker("third", events),
    ]

    # ACT
    with pytest.raises(KeyboardInterrupt):
        stop_pool(FakePool(workers), log)

    # ASSERT: THE INTERRUPTED WORKER WAS KILLED ON THE RETRY, AND SO WERE THE OTHERS
    assert ("kill", "interrupted") in events
    assert ("kill", "second") in events
    assert ("kill", "third") in events


def test_stop_pool_kills_the_workers_and_re_raises_an_interrupt_from_the_stopper_wait(
    log, stop_pool, monkeypatch
):
    # ARRANGE: THE WAIT FOR THE TEARDOWN THREAD IS INTERRUPTED
    class InterruptedStopper(threading.Thread):
        def join(self, timeout=None):
            raise KeyboardInterrupt

    monkeypatch.setattr(
        fmultiprocess_module, "threading", SimpleNamespace(Thread=InterruptedStopper)
    )
    events = []
    workers = [FakeWorker("first", events), FakeWorker("second", events)]

    # ACT
    with pytest.raises(KeyboardInterrupt):
        stop_pool(FakePool(workers), log)

    # ASSERT
    assert ("kill", "first") in events
    assert ("kill", "second") in events


def test_stop_pool_kills_the_workers_and_re_raises_an_interrupt_from_the_handler_wait(
    log, stop_pool
):
    # ARRANGE: THE WAIT FOR THE WORKER HANDLER IS INTERRUPTED
    class InterruptedHandler:
        def join(self, timeout=None):
            raise KeyboardInterrupt

    events = []
    workers = [FakeWorker("first", events), FakeWorker("second", events)]
    pool = FakePool(workers, workerHandler=InterruptedHandler())
    pool.release.set()

    # ACT
    with pytest.raises(KeyboardInterrupt):
        stop_pool(pool, log)

    # ASSERT
    assert ("kill", "first") in events
    assert ("kill", "second") in events


def test_stop_pool_joins_the_other_workers_and_re_raises_an_interrupt_from_a_join(
    log, stop_pool
):
    # ARRANGE: A SECOND CTRL-C ARRIVES WHILE THE FIRST KILLED WORKER IS JOINED
    events = []
    workers = [
        FakeWorker("interrupted", events, joinError=KeyboardInterrupt()),
        FakeWorker("second", events),
    ]
    pool = FakePool(workers)
    pool.release.set()

    # ACT
    with pytest.raises(KeyboardInterrupt):
        stop_pool(pool, log)

    # ASSERT
    assert ("join", "second") in events


def test_stop_pool_warns_when_the_pool_lacks_the_internals_it_relies_on(
    log, stop_pool, caplog
):
    # ARRANGE: AN OBJECT WITH NEITHER _pool NOR _worker_handler
    class BarePool:
        release = threading.Event()

        def terminate(self):
            pass

        def join(self):
            pass

    # ACT
    with caplog.at_level(logging.WARNING, logger=log.name):
        stop_pool(BarePool(), log)

    # ASSERT
    messages = [r.getMessage() for r in caplog.records]
    assert any("_pool" in message for message in messages)
    assert any("_worker_handler" in message for message in messages)


def test_a_real_multiprocess_pool_has_the_internals_the_teardown_relies_on():
    # ARRANGE
    pool = multiprocess.Pool(1)

    # ACT
    try:
        hasWorkers = isinstance(getattr(pool, "_pool", None), list)
        hasHandler = hasattr(pool._worker_handler, "join")
    finally:
        pool.terminate()
        pool.join()

    # ASSERT
    assert hasWorkers
    assert hasHandler


def test_stop_pool_waits_for_the_worker_handler_and_kills_its_replacement(
    log, stop_pool
):
    # ARRANGE: THE WORKER HANDLER STILL RUNS WHEN TEARDOWN STARTS, AND STARTS A REPLACEMENT AS IT EXITS
    events = []
    workers = [FakeWorker("original", events)]
    replacement = FakeWorker("replacement", events)

    def handlerBody():
        time.sleep(0.1)
        workers.append(replacement)

    handler = threading.Thread(target=handlerBody, daemon=True)
    handler.start()

    pool = FakePool(workers, workerHandler=handler)
    # terminate RETURNS AT ONCE, SO ONLY THE WAIT FOR THE HANDLER KEEPS THE KILL PASS BACK
    pool.release.set()

    # ACT
    stop_pool(pool, log)

    # ASSERT
    assert ("kill", "replacement") in events


def test_stop_pool_kills_a_replacement_that_appears_while_it_kills(log, stop_pool):
    # ARRANGE: THE WORKER HANDLER NEVER STOPS, AND REPLACES A WORKER AS SOON AS IT IS KILLED
    events = []
    workers = []
    replacement = FakeWorker("replacement", events)
    original = FakeWorker("original", events)

    def killAndReplace():
        events.append(("kill", "original"))
        original.isKilled = True
        workers.append(replacement)

    original.kill = killAndReplace
    workers.append(original)
    handlerRelease = threading.Event()
    handler = threading.Thread(target=handlerRelease.wait, daemon=True)
    handler.start()

    # ACT
    try:
        stop_pool(FakePool(workers, workerHandler=handler), log)
    finally:
        handlerRelease.set()

    # ASSERT
    assert ("kill", "replacement") in events


def test_stop_pool_logs_a_warning_when_it_abandons_the_pool(log, stop_pool, caplog):
    # ARRANGE
    pool = FakePool([])

    # ACT
    with caplog.at_level(logging.WARNING, logger=log.name):
        stop_pool(pool, log)

    # ASSERT
    messages = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("until the interpreter exits" in message for message in messages)


def test_stop_pool_logs_an_error_when_terminate_raises(log, stop_pool, caplog):
    # ARRANGE
    pool = FakePool([], terminateError=RuntimeError("synthetic terminate failure"))

    # ACT
    with caplog.at_level(logging.ERROR, logger=log.name):
        stop_pool(pool, log)

    # ASSERT: THE ERROR IS LOGGED AND DOES NOT ESCAPE
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert any("synthetic terminate failure" in message for message in errors)


INTERRUPT_SCRIPT = textwrap.dedent(
    """
    import logging
    import os
    import signal
    import sys
    import threading
    import time

    import psutil

    from fundamentals import fmultiprocess

    LONG_TASK_SECONDS = {longTask}
    INTERRUPT_AFTER_SECONDS = 2.0


    def sleepy(value):
        time.sleep(LONG_TASK_SECONDS)
        return value


    if __name__ == "__main__":
        log = logging.getLogger("interrupt_script")
        # RAISE KEYBOARDINTERRUPT IN THE MAIN THREAD WHILE THE MAP IS RUNNING. "GROUP" SIGNALS
        # THE WORKERS TOO, AS CTRL-C DOES; "SELF" SIGNALS ONLY THE PARENT
        if sys.argv[1] == "group":
            sendSignal = lambda: os.killpg(os.getpgrp(), signal.SIGINT)
        else:
            sendSignal = lambda: os.kill(os.getpid(), signal.SIGINT)
        threading.Timer(INTERRUPT_AFTER_SECONDS, sendSignal).start()
        try:
            fmultiprocess(
                log=log, function=sleepy, inputArray=[1, 2], poolSize=2, timeout=3600
            )
        except KeyboardInterrupt:
            print("INTERRUPTED", flush=True)
        children = [
            c for c in psutil.Process().children(recursive=True)
            if c.is_running() and c.status() != psutil.STATUS_ZOMBIE
            and not any("resource_tracker" in part for part in c.cmdline())
        ]
        print("LIVE_CHILDREN=%d" % len(children), flush=True)
    """
).format(longTask=LONG_TASK_SECONDS)


# "SELF" SIGNALS ONLY THE PARENT AND IS THE DISCRIMINATING CASE: IT FAILS ON THE OLD CODE, WHICH
# LEFT THE IDLE WORKERS RUNNING. "GROUP" SIGNALS THE WORKERS TOO, AS A REAL CTRL-C DOES; IT IS THE
# REALISTIC REGRESSION CASE AND PASSES ON BOTH THE OLD AND THE FIXED CODE
@pytest.mark.parametrize("signalTarget", ["self", "group"])
def test_fmultiprocess_tears_the_pool_down_and_returns_on_keyboard_interrupt(
    tmp_path, signalTarget
):
    # ARRANGE
    scriptPath = tmp_path / "interrupt_script.py"
    scriptPath.write_text(INTERRUPT_SCRIPT)
    env = dict(os.environ, PYTHONPATH=PACKAGE_ROOT)
    process = subprocess.Popen(
        [sys.executable, str(scriptPath), signalTarget],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )

    # ACT
    stdout, stderr = communicate_or_fail(
        process,
        SUBPROCESS_HARD_TIMEOUT_SECONDS,
        "fmultiprocess hung after KeyboardInterrupt",
    )

    # ASSERT: CONTROL RETURNED, THE INTERPRETER EXITED CLEANLY AND NO WORKER SURVIVED
    assert process.returncode == 0, stderr
    assert "INTERRUPTED" in stdout, stdout + stderr
    assert "LIVE_CHILDREN=0" in stdout, stdout + stderr


DISPATCH_INTERRUPT_SCRIPT = textwrap.dedent(
    """
    import logging
    import os
    import signal
    import threading
    import time

    import psutil

    from fundamentals import fmultiprocess

    LONG_TASK_SECONDS = {longTask}
    PICKLE_SECONDS = 0.8
    PICKLE_WINDOW_NUMBER = 3
    INTO_THE_WINDOW_SECONDS = 0.3
    PAYLOAD_BYTES = 4 * 10**6
    STATE = dict(picklings=0)


    class Dispatcher:
        # THE POOL PICKLES THIS OBJECT AGAIN FOR EVERY TASK IT SENDS, ON ITS TASK-HANDLER THREAD.
        # THE PICKLE IS SLOW AND LARGER THAN A PIPE BUFFER, AS THE OBJECT OF A REAL RECIPE IS
        def __getstate__(self):
            STATE["picklings"] += 1
            if STATE["picklings"] == 1:
                # THE POOL EXISTS AND ITS WORKERS ARE FORKED, SO THE THREAD STARTS HERE, NOT BEFORE
                threading.Thread(target=interrupt_inside_a_pickling, daemon=True).start()
            time.sleep(PICKLE_SECONDS)
            return dict(payload=bytes(PAYLOAD_BYTES))

        def run(self, value):
            time.sleep(LONG_TASK_SECONDS)
            return value


    def interrupt_inside_a_pickling():
        # BOTH WORKERS ARE BUSY BY NOW, SO THE TASK HANDLER IS PICKLING A TASK NOBODY IS READING
        while STATE["picklings"] < PICKLE_WINDOW_NUMBER:
            time.sleep(0.01)
        time.sleep(INTO_THE_WINDOW_SECONDS)
        print("SIGINT_SENT_AT=%f" % time.time(), flush=True)
        os.kill(os.getpid(), signal.SIGINT)


    if __name__ == "__main__":
        log = logging.getLogger("dispatch_interrupt_script")
        try:
            fmultiprocess(
                log=log,
                function=Dispatcher().run,
                inputArray=list(range(6)),
                poolSize=2,
                timeout=3600,
            )
        except KeyboardInterrupt:
            print("INTERRUPTED", flush=True)
        children = [
            c for c in psutil.Process().children(recursive=True)
            if c.is_running() and c.status() != psutil.STATUS_ZOMBIE
            and not any("resource_tracker" in part for part in c.cmdline())
        ]
        print("LIVE_CHILDREN=%d" % len(children), flush=True)
    """
).format(longTask=LONG_TASK_SECONDS)

# THE TIME A CTRL-C MAY TAKE, FROM THE SIGNAL TO THE EXIT OF THE INTERPRETER: THE TEARDOWN BOUND
# PLUS A MARGIN FOR THE INTERPRETER SHUTDOWN AND A BUSY CI MACHINE
INTERRUPT_EXIT_MARGIN_SECONDS = 2.0
INTERRUPT_EXIT_LIMIT_SECONDS = (
    fmultiprocess_module.POOL_TEARDOWN_TIMEOUT
    + fmultiprocess_module.POOL_KILL_GRACE
    + INTERRUPT_EXIT_MARGIN_SECONDS
)
DISPATCH_HARD_TIMEOUT_SECONDS = 30


def test_fmultiprocess_exits_promptly_on_keyboard_interrupt_while_it_is_sending_tasks(
    tmp_path,
):
    # ARRANGE: THE SIGNAL LANDS WHILE THE POOL'S TASK HANDLER IS PICKLING A TASK FOR BUSY WORKERS
    scriptPath = tmp_path / "dispatch_interrupt_script.py"
    scriptPath.write_text(DISPATCH_INTERRUPT_SCRIPT)
    env = dict(os.environ, PYTHONPATH=PACKAGE_ROOT)
    process = subprocess.Popen(
        [sys.executable, str(scriptPath)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )

    # ACT
    stdout, stderr = communicate_or_fail(
        process,
        DISPATCH_HARD_TIMEOUT_SECONDS,
        "fmultiprocess hung in pool teardown after KeyboardInterrupt",
    )
    exitedAt = time.time()

    # ASSERT: THE INTERRUPT ENDED THE CALL AND THE INTERPRETER QUICKLY, AND NO WORKER SURVIVED
    assert process.returncode == 0, stderr
    assert "INTERRUPTED" in stdout, stdout + stderr
    assert "LIVE_CHILDREN=0" in stdout, stdout + stderr
    sentAt = float(stdout.split("SIGINT_SENT_AT=")[1].split()[0])
    assert exitedAt - sentAt < INTERRUPT_EXIT_LIMIT_SECONDS
