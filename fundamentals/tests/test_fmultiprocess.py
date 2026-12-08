from __future__ import print_function
from builtins import str
import unittest
import unittest
import yaml
import time
import pytest
import io
import logging
import os
import subprocess
import sys
from unittest import mock

from fundamentals import fmultiprocess

# xt-setup-unit-testing-files-and-folders


def f(n, anotherKeyword="nothing"):
    result = 0
    for x in range(10000):
        result += n * n * x
    return result


@pytest.mark.usefixtures("session_attributes")
class test_multiprocess(unittest.TestCase):

    def test_multiprocess_function(self):

        from fundamentals import fmultiprocess

        # DEFINE AN INPUT ARRAY
        inputArray = list(range(1000))
        t1 = time.time()
        result = fmultiprocess(
            log=self.log, function=f, inputArray=inputArray, anotherKeyword="cheese"
        )

        took = time.time() - t1
        print("Multiprocessing took: %(took)s" % locals())

        t2 = time.time()

        result = []
        for i in inputArray:
            result.append(f(i))
        took = time.time() - t2
        print("Serial processing took: %(took)s" % locals())

    def test_multiprocess_function_exception(self):

        from fundamentals import fmultiprocess

        try:
            this = fmultiprocess(
                log=self.log, settings=self.settings, fakeKey="break the code"
            )
            this.get()
            assert False
        except Exception as e:
            assert True
            print(str(e))

        # x-print-testpage-for-pessto-marshall-web-object

    # x-class-to-test-named-worker-function


# THE PROGRESS BAR COLOUR


class _FakeStderr(io.StringIO):
    def __init__(self, isTty):
        super().__init__()
        self._isTty = isTty

    def isatty(self):
        return self._isTty


def _square(n):
    return n * n


def _progress_bar_colour(isTty, environment, **kwargs):
    log = logging.getLogger("test_fmultiprocess_progress_colour")
    tqdmMock = mock.MagicMock()
    with (
        mock.patch.dict(os.environ, environment),
        mock.patch.object(sys, "stderr", _FakeStderr(isTty)),
        mock.patch("tqdm.tqdm", tqdmMock),
    ):
        if "NO_COLOR" not in environment:
            os.environ.pop("NO_COLOR", None)
        fmultiprocess(
            log=log,
            function=_square,
            inputArray=[1, 2, 3],
            poolSize=2,
            progressBar=True,
            **kwargs,
        )
    return tqdmMock.call_args.kwargs["colour"]


def test_progress_bar_is_cyan_by_default_on_a_terminal():
    # ARRANGE / ACT
    colour = _progress_bar_colour(True, {})

    # ASSERT
    assert colour == "cyan"


def test_progress_bar_uses_the_colour_the_caller_gives_on_a_terminal():
    # ARRANGE / ACT
    colour = _progress_bar_colour(True, {}, progressColour="magenta")

    # ASSERT
    assert colour == "magenta"


def test_progress_bar_has_no_colour_off_a_terminal():
    # ARRANGE / ACT
    colour = _progress_bar_colour(False, {})

    # ASSERT
    assert colour is None


def test_progress_bar_has_no_colour_when_no_color_is_set():
    # ARRANGE / ACT
    colour = _progress_bar_colour(True, {"NO_COLOR": "1"})

    # ASSERT
    assert colour is None


def test_importing_fundamentals_does_not_load_click():
    # ARRANGE
    root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); import fundamentals; "
        "print('click' in sys.modules)"
    )

    # ACT
    completed = subprocess.run(
        [sys.executable, "-I", "-c", code, root],
        capture_output=True,
        text=True,
        check=False,
    )

    # ASSERT
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "False"
