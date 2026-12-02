#!/usr/local/bin/python
# encoding: utf-8
"""
*A function to quickly add multiprocessing to any program*

Author
: David Young
"""

import os

os.environ["TERM"] = "vt100"


# HOW LONG ``terminate`` AND ``join`` MAY TAKE BEFORE THE POOL IS ABANDONED, IN SECONDS
POOL_TEARDOWN_TIMEOUT = 2.0


def _terminate_and_join(pool):
    """Run ``terminate`` and ``join`` on a pool; the body of the teardown thread.

    An error here is not swallowed: the thread's exception hook prints it.
    """
    pool.terminate()
    pool.join()


def _stop_pool(pool):
    """Stop a pool without waiting on it for longer than ``POOL_TEARDOWN_TIMEOUT``.

    ``Pool.terminate`` can block for ever. The task handler thread of the pool may be
    pickling a task for busy workers when ``terminate`` starts: ``terminate`` finds the pipe
    empty and stops draining it, the handler then blocks writing into a pipe that nobody
    reads, and ``terminate`` waits on that thread. A worker that is stopped halfway through
    sending a result can wedge the result handler thread in the same way.

    The ``terminate`` runs on a daemon thread. If it is still running after the timeout, the
    wedged handler threads are left behind (they cannot keep the interpreter alive) and every
    worker that still runs is killed. A second Ctrl-C ends the wait at once and still kills
    the workers.
    """
    import threading

    stopper = threading.Thread(
        target=_terminate_and_join,
        args=(pool,),
        name="fmultiprocess-teardown",
        daemon=True,
    )
    try:
        stopper.start()
        stopper.join(POOL_TEARDOWN_TIMEOUT)
    finally:
        for worker in list(getattr(pool, "_pool", [])):
            if worker.is_alive():
                worker.kill()
                worker.join(POOL_TEARDOWN_TIMEOUT)


def _shut_down_pool(pool, isMapComplete):
    """Close the pool after a complete map and stop it after any other exit.

    An interrupt during the clean ``close`` and ``join`` also ends in a stop.

    Accepted residual risks: a ``KeyboardInterrupt`` while ``Pool`` is being constructed can
    still leave workers running. When the pool cannot be stopped within
    ``POOL_TEARDOWN_TIMEOUT`` (see ``_stop_pool``), the call returns and leaves two or three
    blocked daemon threads of the pool behind.

    This runs in a ``finally`` block. If the teardown itself raises while a task error or
    timeout is in flight, the new error replaces the original, which survives only as its
    ``__context__``.
    """
    if not isMapComplete:
        _stop_pool(pool)
        return
    try:
        pool.close()
        pool.join()
    except BaseException:
        _stop_pool(pool)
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

                with tqdm.tqdm(total=len(inputArray)) as pbar:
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
                _shut_down_pool(p, isMapComplete)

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
