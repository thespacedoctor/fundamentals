#!/usr/local/bin/python
# encoding: utf-8
"""
*A function to quickly add multiprocessing to any program*

Author
: David Young
"""

import contextlib
import os
import threading
import time

os.environ["TERM"] = "vt100"


# HOW LONG ``terminate`` AND ``join`` MAY TAKE BEFORE THE POOL IS ABANDONED, IN SECONDS
POOL_TEARDOWN_TIMEOUT = 2.0
# EXTRA TIME AFTER THAT FOR THE WORKER HANDLER TO STOP AND THE KILLED WORKERS TO BE REAPED
POOL_KILL_GRACE = 0.5


def _terminate_and_join(pool, log):
    """Run ``terminate`` and ``join`` on a pool; the body of the teardown thread.

    An error is logged, because nothing can catch it on this thread.
    """
    try:
        pool.terminate()
        pool.join()
    except Exception as error:  # noqa: BLE001
        log.error(f"Multiprocessing pool teardown failed: {error!r}")


def _wait_for_worker_handler(pool, giveUpAt, log):
    """Wait, until ``giveUpAt``, for the pool's worker handler thread to stop.

    The handler replaces any worker that exits while the pool runs. ``Pool.terminate`` tells
    it to stop before it does anything else, so it normally stops at once.
    """
    handler = getattr(pool, "_worker_handler", None)
    if handler is None:
        log.warning(
            "Multiprocessing pool has no _worker_handler: a replacement worker may start "
            "while it is stopped"
        )
        return
    with contextlib.suppress(RuntimeError):
        handler.join(max(0.0, giveUpAt - time.monotonic()))


def _kill_if_alive(worker):
    if worker.is_alive():
        worker.kill()


def _try_on_worker(action, worker, log):
    """Run ``action(worker)`` and log any error except a ``KeyboardInterrupt``.

    A closed worker (``ValueError``) or one that is already gone (``ProcessLookupError``) is
    expected and is not logged. A ``KeyboardInterrupt`` is not caught.
    """
    try:
        action(worker)
    except (ValueError, ProcessLookupError):
        return
    except Exception as error:  # noqa: BLE001
        log.warning(f"Multiprocessing pool worker could not be stopped: {error!r}")


def _kill_survivors(pool, giveUpAt, log):
    """Kill every worker of a pool that still runs, then reap them until ``giveUpAt``.

    All kills come before any join. The worker list is read twice, because a worker handler
    that has not stopped may replace a killed worker. A worker counts as handled only after
    its kill was tried to the end, and one that an interrupt hit gets a single retry after
    the pass. An error from one worker is logged and the pass goes on; only a
    ``KeyboardInterrupt`` leaves, after the pass, and the first one wins. A second Ctrl-C
    landing between two statements of this function cannot be fully closed in Python, so the
    guarantee is best effort.
    """
    workers = getattr(pool, "_pool", None)
    if workers is None:
        log.warning(
            "Multiprocessing pool has no _pool: its workers cannot be killed or reaped here"
        )
        return
    handled = []
    interrupted = []
    interrupt = None

    def kill(worker):
        nonlocal interrupt
        try:
            _try_on_worker(_kill_if_alive, worker, log)
        except KeyboardInterrupt as error:
            interrupt = interrupt or error
            interrupted.append(worker)
        else:
            handled.append(worker)

    for _ in range(2):
        for worker in list(workers):
            if not any(worker is other for other in handled + interrupted):
                kill(worker)
    for worker in interrupted:
        kill(worker)
    for worker in handled:
        try:
            _try_on_worker(
                lambda w: w.join(max(0.0, giveUpAt - time.monotonic())), worker, log
            )
        except KeyboardInterrupt as error:
            interrupt = interrupt or error
    if interrupt is not None:
        raise interrupt


def _stop_pool(pool, log):
    """Stop a pool without waiting on it for longer than ``POOL_TEARDOWN_TIMEOUT``.

    ``Pool.terminate`` can block for ever. The task handler thread of the pool may be
    pickling a task for busy workers when ``terminate`` starts: ``terminate`` finds the pipe
    empty and stops draining it, the handler then blocks writing into a pipe that nobody
    reads, and ``terminate`` waits on that thread. A worker that is stopped halfway through
    sending a result can wedge the result handler thread in the same way.

    The ``terminate`` runs on a daemon thread, and one ``time.monotonic`` deadline bounds the
    wait for it. If it is still running then, the pool is abandoned: the wedged handler
    threads and the pool's pipes stay until the interpreter exits (daemon threads cannot keep
    it alive), a warning is logged, and every worker that still runs is killed. The kill
    waits for the worker handler to stop first, so that it cannot start a replacement. If the
    handler does not stop in ``POOL_KILL_GRACE``, a replacement started after the second look
    at the worker list can survive.

    The kill pass always runs, whatever ends the wait. Only a ``KeyboardInterrupt`` (a second
    Ctrl-C) can leave this function: it ends the wait at once and is raised after the kill
    pass. Any other error is logged. That holds on a best-effort basis, because an interrupt
    that lands between two statements outside the guarded calls cannot be handled in Python.
    """
    waitUntil = time.monotonic() + POOL_TEARDOWN_TIMEOUT
    giveUpAt = waitUntil + POOL_KILL_GRACE
    stopper = threading.Thread(
        target=_terminate_and_join,
        args=(pool, log),
        name="fmultiprocess-teardown",
        daemon=True,
    )
    interrupt = None
    try:
        stopper.start()
        stopper.join(max(0.0, waitUntil - time.monotonic()))
        _wait_for_worker_handler(pool, giveUpAt, log)
    except KeyboardInterrupt as error:
        interrupt = error
    except Exception as error:  # noqa: BLE001
        log.error(f"Multiprocessing pool teardown could not be waited for: {error!r}")
    finally:
        try:
            _kill_survivors(pool, giveUpAt, log)
        except KeyboardInterrupt as error:
            interrupt = interrupt or error
        if stopper.is_alive():
            log.warning(
                "Multiprocessing pool teardown did not finish in "
                f"{POOL_TEARDOWN_TIMEOUT} s; its workers were killed, but its handler "
                "threads and pipes stay until the interpreter exits"
            )
    if interrupt is not None:
        raise interrupt


def _shut_down_pool(pool, isMapComplete, log):
    """Close the pool after a complete map and stop it after any other exit.

    An interrupt during the clean ``close`` and ``join`` also ends in a stop.

    Accepted residual risks: a ``KeyboardInterrupt`` while ``Pool`` is being constructed can
    still leave workers running. When the pool cannot be stopped within
    ``POOL_TEARDOWN_TIMEOUT`` (see ``_stop_pool``), the call returns and leaves two or three
    blocked daemon threads of the pool behind.

    This runs in a ``finally`` block. If the teardown itself raises while a task error or
    timeout is in flight, the new error replaces the original, which survives only as its
    ``__context__``. Out of ``_stop_pool`` only a second ``KeyboardInterrupt`` can escape
    (best effort, see there).

    This relies on ``Pool`` internals (``_pool``, ``_worker_handler``) that were checked
    against ``multiprocess`` 0.70.16 on Python 3.12. A pool without them is still stopped, but
    without the replacement-worker wait or the kill pass, and a warning is logged.
    """
    if not isMapComplete:
        _stop_pool(pool, log)
        return
    try:
        pool.close()
        pool.join()
    except BaseException:
        _stop_pool(pool, log)
        raise


def fmultiprocess(
    log,
    function,
    inputArray,
    poolSize=False,
    timeout=3600,
    turnOffMP=False,
    progressBar=False,
    mute=False,
    progressColour=None,
    **kwargs,
):
    """multiprocess pool

    **Key Arguments**

    - ``log`` -- logger
    - ``function`` -- the function to multiprocess
    - ``inputArray`` -- the array to be iterated over
    - ``poolSize`` -- limit the number of CPU that are used in multiprocess job
    - ``timeout`` -- time in sec after which to raise a timeout error if the processes have not completed
    - ``turnOffMP`` -- turn off multiprocessing. Useful for profiling and debugging. Default **False**
    - ``progressBar`` -- add a progress bar
    - ``mute`` -- mute terminal output from child processes
    - ``progressColour`` -- the colour of the progress bar, as a name tqdm accepts. Default *None*, which gives cyan. The bar has no colour when the output is not a terminal or ``NO_COLOR`` is set.


    **Return**

    - ``resultArray`` -- the array of results


    **Usage**

    ```python
    from fundamentals import multiprocess
    # DEFINE AN INPUT ARRAY
    inputArray = range(10000)
    results = multiprocess(log=log, function=functionName, poolSize=10, timeout=300,
                          inputArray=inputArray, otherFunctionKeyword="cheese")
    ```

    """
    log.debug("starting the ``multiprocess`` function")

    import multiprocess as mp
    import time
    import inspect
    from functools import partial
    import psutil
    import os
    import sys

    logFound = "log" in inspect.signature(function).parameters

    if turnOffMP == False:
        from multiprocess import Pool

        from ctypes import c_int32

        # DEFINTE POOL SIZE - NUMBER OF CPU CORES TO USE (BEST = ALL - 1)
        if not poolSize:
            poolSize = psutil.cpu_count()

        if mute:
            # MUTE STDOUT AND PRINTING TO TERMINAL
            def startFunc(log, l, c):
                global counter_lock
                global counter
                counter = c
                counter_lock = l
                import logging

                [
                    h.setLevel(logging.WARNING)
                    for h in log.handlers
                    if not isinstance(h, logging.FileHandler)
                ]
                sys.stdout = open(os.devnull, "w")

        else:

            def startFunc(log, l, c):
                global counter_lock
                global counter
                counter = c
                counter_lock = l
                pass

        # COUNTER AND LOCK FOR PROGRESS BAR
        c = mp.Value(c_int32)
        l = mp.Lock()

        cpuCount = psutil.cpu_count()
        chunksize = max(1, (len(inputArray) + 1) // (cpuCount * 3))

        if chunksize == 0:
            chunksize = 1

        def thisFunction(p):

            result = mapfunc(p)

            # WE CAN DO SOMETHING ELSE AFTER RUNNING OF SINGLE FUNCTIONS
            with counter_lock:
                counter.value += 1

            return result

        if logFound:
            mapfunc = partial(function, log=log, **kwargs)
        else:
            mapfunc = partial(function, **kwargs)

        if not timeout:
            # 1 HRS
            timeout = 60 * 60
        start_time = time.time()

        # ANY EXIT OTHER THAN A CLEAN MAP (A RAISING TASK, A TIMEOUT, CTRL-C) MUST
        # TERMINATE THE POOL, OR ITS WORKERS OUTLIVE THE CALL AND HANG THE INTERPRETER AT EXIT
        p = None
        isMapComplete = False
        try:
            if poolSize:
                p = Pool(
                    processes=poolSize, initializer=startFunc, initargs=(log, l, c)
                )
            else:
                p = Pool(initializer=startFunc, initargs=(log, l, c))

            futureArray = p.map_async(thisFunction, inputArray, chunksize=chunksize)
            if progressBar:
                import tqdm
                from .click_tools import PROGRESS_COLOUR, terminal_colour

                barColour = terminal_colour(
                    progressColour or PROGRESS_COLOUR, stream=sys.stderr
                )
                with tqdm.tqdm(total=len(inputArray), colour=barColour) as pbar:
                    while not futureArray.ready():
                        current_time = time.time()
                        if current_time > start_time + timeout:
                            raise TimeoutError(
                                f"The timeout limit of {timeout}s has been reached"
                            )
                        if c.value != 0:
                            with l:
                                increment = c.value
                                c.value = 0
                            pbar.update(n=increment)
                        time.sleep(0.5)
                    if c.value != 0:
                        with l:
                            increment = c.value
                            c.value = 0
                        pbar.update(n=increment)

            try:
                resultArray = futureArray.get(timeout=timeout)
            except Exception as e:
                log.error(f"Multiprocessing error: {e}")
                raise
            isMapComplete = True
        finally:
            if p is not None:
                _shut_down_pool(p, isMapComplete, log)

    else:
        resultArray = []

        if logFound:
            for i in inputArray:
                r = function(i, log=log, **kwargs)
                resultArray.append(r)
        else:
            for i in inputArray:
                r = function(i, **kwargs)
                resultArray.append(r)

    log.debug("completed the ``multiprocess`` function")
    return resultArray
