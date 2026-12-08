"""Tests that importing fundamentals leaves the caller's ``TERM`` alone.

Each module is imported in a fresh Python subprocess, because a module already in
``sys.modules`` does not run its import-time code a second time. The tests need no settings
file or database.
"""

import ast
import os
import pkgutil
import subprocess
import sys

import pytest

import fundamentals

# THE fundamentals PACKAGE FOLDER, AND THE FOLDER THAT HOLDS IT, SO THE SUBPROCESS IMPORTS THIS CHECKOUT
PACKAGE_ROOT = os.path.dirname(os.path.abspath(fundamentals.__file__))
REPO_ROOT = os.path.dirname(PACKAGE_ROOT)
# SUBPACKAGES LEFT OUT OF THE IMPORT TESTS: TEST CODE, AND TEST PLUGINS THAT NEED DEV-ONLY DEPENDENCIES
EXCLUDED_SUBPACKAGES = {"tests", "nose2_plugins"}
# HARD LIMIT FOR ONE IMPORT, SO A HANG FAILS THE TEST RATHER THAN THE SUITE
IMPORT_TIMEOUT_SECONDS = 60
# THE TERMINAL TYPE THE PACKAGE FALLS BACK TO WHEN THE CALLER HAS NO TERM
FALLBACK_TERM = "vt100"


def _package_modules():
    """Return the name of the package and of every module in it, except tests and test plugins."""
    names = ["fundamentals"]
    for module in pkgutil.walk_packages(fundamentals.__path__, prefix="fundamentals."):
        if EXCLUDED_SUBPACKAGES & set(module.name.split(".")):
            continue
        names.append(module.name)
    return names


def _term_after_import(moduleName, term):
    """Import a module in a fresh subprocess and return the TERM it sees afterwards.

    **Key Arguments:**

    - ``moduleName`` -- the dotted name of the module to import.
    - ``term`` -- the TERM to start the subprocess with, or *None* to start it with no TERM.

    **Return:**

    - the subprocess's TERM after the import, or *None* when it has no TERM.
    """
    env = {key: value for key, value in os.environ.items() if key != "TERM"}
    if term is not None:
        env["TERM"] = term
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [REPO_ROOT, os.environ.get("PYTHONPATH")])
    )
    script = f"import os, {moduleName}; print(repr(os.environ.get('TERM')))"
    result = subprocess.run(
        [sys.executable, "-c", script],
        check=False,
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=IMPORT_TIMEOUT_SECONDS,
    )
    assert result.returncode == 0, f"importing {moduleName} failed:\n{result.stderr}"
    return ast.literal_eval(result.stdout.strip().splitlines()[-1])


def _package_python_files():
    """Yield the path of every Python file in the package, except this test file."""
    thisFile = os.path.abspath(__file__)
    for folder, _, fileNames in os.walk(PACKAGE_ROOT):
        for fileName in fileNames:
            path = os.path.join(folder, fileName)
            if fileName.endswith(".py") and path != thisFile:
                yield path


def _is_environ_term(node):
    """Return *True* when ``node`` is the expression ``os.environ["TERM"]``."""
    return (
        isinstance(node, ast.Subscript)
        and isinstance(node.value, ast.Attribute)
        and node.value.attr == "environ"
        and isinstance(node.slice, ast.Constant)
        and node.slice.value == "TERM"
    )


def _assigns_term(node):
    """Return *True* when ``node`` assigns to ``os.environ["TERM"]``."""
    if isinstance(node, ast.Assign):
        return any(_is_environ_term(target) for target in node.targets)
    if isinstance(node, (ast.AugAssign, ast.AnnAssign)):
        return _is_environ_term(node.target)
    return False


def _sets_term_default(node):
    """Return *True* when ``node`` is a call to ``os.environ.setdefault("TERM", ...)``."""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "setdefault"
        and isinstance(node.func.value, ast.Attribute)
        and node.func.value.attr == "environ"
        and bool(node.args)
        and isinstance(node.args[0], ast.Constant)
        and node.args[0].value == "TERM"
    )


@pytest.mark.parametrize("moduleName", _package_modules())
@pytest.mark.parametrize("term", ["xterm-256color", "dumb", ""])
def test_import_leaves_existing_term_unchanged(moduleName, term):
    # ACT
    termAfter = _term_after_import(moduleName, term)

    # ASSERT
    assert termAfter == term


@pytest.mark.parametrize("moduleName", _package_modules())
def test_import_sets_fallback_term_when_term_is_missing(moduleName):
    # ACT
    termAfter = _term_after_import(moduleName, None)

    # ASSERT
    assert termAfter == FALLBACK_TERM


def test_only_the_package_init_sets_a_term_default():
    # ARRANGE
    initPath = os.path.join(PACKAGE_ROOT, "__init__.py")
    assignments = []
    defaults = []

    # ACT
    for path in _package_python_files():
        with open(path, encoding="utf-8") as sourceFile:
            tree = ast.parse(sourceFile.read(), filename=path)
        assignments.extend(path for node in ast.walk(tree) if _assigns_term(node))
        defaults.extend(path for node in ast.walk(tree) if _sets_term_default(node))

    # ASSERT
    assert assignments == []
    assert defaults == [initPath]
