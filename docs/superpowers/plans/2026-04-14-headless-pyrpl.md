# Headless pyrpl Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `import pyrpl` succeed and the scope acquisition path function when Qt (`qtpy`, `PyQt5`, `qasync`) is not installed. GUI users see zero behavioral change.

**Architecture:** Introduce a single `pyrpl/_qt_compat.py` module that auto-detects Qt at import time and, when absent, substitutes a minimal set of duck-typed stub classes (`QObject`, `Signal`, `QTimer`, `QApplication`, etc.). Every site in pyrpl core that currently does `from qtpy import QtCore, QtWidgets` is redirected to `from pyrpl._qt_compat import QtCore, QtWidgets, HAS_QT`. Qt-API-shaped code elsewhere stays untouched — it operates on stubs when Qt is missing.

**Tech Stack:** Python 3.8+, pytest, numpy, asyncio, threading. Optional: qtpy/PyQt5/qasync (existing Qt deps, now moved to an extras group).

---

## File Structure

New:
- `pyrpl/_qt_compat.py` — Qt auto-detect + stub classes (~180 LOC)
- `pyrpl/test/test_headless.py` — smoke tests for headless path (~180 LOC)

Modified:
- `pyrpl/__init__.py` — swap import, guard `QApplication` + `%gui qt`
- `pyrpl/async_utils.py` — swap import, conditional `LOOP`, conditional `wait()` branch
- `pyrpl/modules.py` — swap import
- `pyrpl/memory.py` — swap import
- `pyrpl/pyrpl.py` — swap import, guard `QFileDialog`
- `pyrpl/hardware_modules/pid.py` — swap import
- `pyrpl/hardware_modules/iir/iir.py` — swap import
- `pyrpl/software_modules/loop.py` — swap import
- `pyrpl/software_modules/lockbox/lockbox.py` — swap import
- `pyrpl/software_modules/lockbox/stage.py` — swap import
- `pyrpl/software_modules/lockbox/gainoptimizer.py` — swap import
- `pyproject.toml` — move `qtpy`, `PyQt5`, `qasync`, `pyqtgraph` into an optional `gui` extras group; alias existing `qt-pyqt5` to `gui`

Each file has one clear responsibility: `_qt_compat.py` owns the Qt/no-Qt decision and stub surface; every other modification is a mechanical import swap plus, where relevant, a `HAS_QT` guard around an actually-GUI-only code path.

---

## Task 1: Create `pyrpl/_qt_compat.py` with TDD — stub classes

**Files:**
- Create: `pyrpl/_qt_compat.py`
- Create: `pyrpl/test/test_headless.py`

This task builds the compatibility shim and its unit tests. The tests force `force_stub=True` so they run correctly whether or not the dev environment has Qt installed.

- [ ] **Step 1.1: Write the failing test for `HAS_QT` and namespace shape**

Create `pyrpl/test/test_headless.py`:

```python
"""
Smoke tests for headless (no-Qt) pyrpl import and scope path.

Most tests call `_qt_compat._make_namespaces(force_stub=True)` to exercise the
stub surface regardless of the dev environment's Qt availability. A few tests
(marked) only run when Qt is actually absent.
"""
import asyncio
import importlib
import sys
import time

import numpy as np
import pytest


# --- Stub behavior tests (run always) -----------------------------------------

def _stub_namespaces():
    from pyrpl import _qt_compat
    QtCore, QtWidgets, has_qt = _qt_compat._make_namespaces(force_stub=True)
    assert has_qt is False
    return QtCore, QtWidgets


def test_make_namespaces_returns_booleans():
    from pyrpl import _qt_compat
    _, _, has_qt = _qt_compat._make_namespaces(force_stub=False)
    assert isinstance(has_qt, bool)
    _, _, has_qt_forced = _qt_compat._make_namespaces(force_stub=True)
    assert has_qt_forced is False


def test_stub_qobject_instantiates():
    QtCore, _ = _stub_namespaces()
    obj = QtCore.QObject()
    assert obj is not None


def test_stub_signal_emit_and_connect_are_noops():
    QtCore, _ = _stub_namespaces()

    class Holder(QtCore.QObject):
        changed = QtCore.Signal(str, list)

    h = Holder()
    received = []
    h.changed.connect(lambda name, args: received.append((name, args)))
    h.changed.emit("x", [1, 2])
    assert received == []  # stub is no-op, callback NOT invoked
    h.changed.disconnect()  # must not raise


def test_stub_signal_isinstance_checks_work():
    QtCore, _ = _stub_namespaces()

    class Holder(QtCore.QObject):
        s = QtCore.Signal(str)

    h = Holder()
    assert isinstance(h.s, QtCore.SignalInstance)
    assert isinstance(h.s, QtCore.pyqtBoundSignal)


def test_stub_qtimer_single_shot_fires():
    QtCore, _ = _stub_namespaces()
    t = QtCore.QTimer()
    t.setInterval(10)
    t.setSingleShot(True)
    fired = []
    t.timeout.connect(lambda: fired.append(time.time()))
    t.start()
    time.sleep(0.1)
    assert fired, "stub QTimer did not fire its callback"


def test_stub_qtimer_stop_cancels():
    QtCore, _ = _stub_namespaces()
    t = QtCore.QTimer()
    t.setInterval(100)
    t.setSingleShot(True)
    fired = []
    t.timeout.connect(lambda: fired.append(1))
    t.start()
    t.stop()
    time.sleep(0.2)
    assert not fired


def test_stub_qapplication_instance_is_none():
    _, QtWidgets = _stub_namespaces()
    assert QtWidgets.QApplication.instance() is None


def test_stub_qapplication_constructor_raises_with_clear_message():
    _, QtWidgets = _stub_namespaces()
    with pytest.raises(RuntimeError, match=r"pyrpl\[gui\]"):
        QtWidgets.QApplication(["pyrpl"])


def test_stub_qcoreapplication_instance_is_none():
    QtCore, _ = _stub_namespaces()
    assert QtCore.QCoreApplication.instance() is None


def test_stub_qfiledialog_access_raises():
    _, QtWidgets = _stub_namespaces()
    with pytest.raises(RuntimeError, match=r"pyrpl\[gui\]"):
        QtWidgets.QFileDialog.getSaveFileName()


def test_stub_qeventloop_exec_raises():
    QtCore, _ = _stub_namespaces()
    loop = QtCore.QEventLoop()
    with pytest.raises(RuntimeError):
        loop.exec_()
```

- [ ] **Step 1.2: Run tests to confirm they fail with `ImportError`/`ModuleNotFoundError`**

Run: `pytest pyrpl/test/test_headless.py -v`
Expected: every test fails with `ModuleNotFoundError: No module named 'pyrpl._qt_compat'` (or similar).

- [ ] **Step 1.3: Implement `pyrpl/_qt_compat.py` to make tests pass**

Create `pyrpl/_qt_compat.py`:

```python
"""
Qt compatibility shim for headless pyrpl.

Tries to import `qtpy`. If that succeeds, re-exports real Qt. If not, installs
minimal duck-typed stubs of the subset of QtCore / QtWidgets that pyrpl uses,
so that `import pyrpl` works without any Qt binding installed.

The stub surface is deliberately minimal. Accessing a symbol that isn't stubbed
raises AttributeError naturally — that is intentional: if pyrpl adds a new Qt
usage upstream, we want a loud failure in headless mode so the stub can be
extended, not a silent bug.
"""
from __future__ import annotations

import logging
import threading
import types
from typing import Any, Callable, List

logger = logging.getLogger(__name__)

_INSTALL_HINT = "install with `pip install pyrpl[gui]`"


# ---------------------------------------------------------------------------
# Stub classes
# ---------------------------------------------------------------------------

class _StubSignalInstance:
    """Per-instance bound signal. No-op emit/connect/disconnect."""

    def __init__(self, *types_):
        self._types = types_
        self._slots: List[Callable] = []

    def emit(self, *args, **kwargs):
        # Intentionally no-op. In GUI mode, this would invoke connected slots.
        # In headless mode, module state still updates correctly; only the
        # widget-notification side effect is skipped.
        return None

    def connect(self, slot, *args, **kwargs):
        # Retain the slot reference so GC doesn't prune closures the caller
        # may still hold; do not actually invoke it.
        self._slots.append(slot)

    def disconnect(self, *args, **kwargs):
        self._slots.clear()


class _StubSignal:
    """
    Class-level descriptor. Mirrors Qt's Signal: declared at class scope,
    becomes a bound SignalInstance per object instance.
    """

    def __init__(self, *types_):
        self._types = types_

    def __set_name__(self, owner, name):
        self._name = name

    def __get__(self, instance, owner):
        if instance is None:
            return self
        cache = instance.__dict__.setdefault("_stub_signal_cache", {})
        if self._name not in cache:
            cache[self._name] = _StubSignalInstance(*self._types)
        return cache[self._name]


class _StubQObject:
    """Minimal QObject replacement. Accepts and ignores a parent arg."""

    def __init__(self, parent=None):
        # Accept-and-ignore; Qt subclasses commonly call super().__init__().
        pass


class _StubTimerSignal(_StubSignalInstance):
    """QTimer.timeout is exposed as a SignalInstance that fires on interval."""

    def __init__(self):
        super().__init__()

    def fire(self):
        for slot in list(self._slots):
            try:
                slot()
            except Exception:
                logger.exception("stub QTimer callback raised")


class _StubQTimer:
    """
    threading.Timer-backed stub. Supports the subset used by pyrpl:
      - setInterval(ms), setSingleShot(bool)
      - timeout.connect(callback)
      - start(), start(ms), stop()
    Repeating timers are not used on pyrpl's headless path (the only uses in
    memory.py and pid.py are single-shot), but we implement repeat anyway for
    completeness.
    """

    def __init__(self, parent=None):
        self._interval_s = 0.0
        self._single_shot = False
        self._timer: threading.Timer | None = None
        self.timeout = _StubTimerSignal()

    def setInterval(self, ms: int):
        self._interval_s = max(0, int(ms)) / 1000.0

    def setSingleShot(self, flag: bool):
        self._single_shot = bool(flag)

    def isActive(self) -> bool:
        return self._timer is not None and self._timer.is_alive()

    def start(self, ms: int | None = None):
        if ms is not None:
            self.setInterval(ms)
        self.stop()
        self._timer = threading.Timer(self._interval_s, self._tick)
        self._timer.daemon = True
        self._timer.start()

    def stop(self):
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _tick(self):
        self.timeout.fire()
        if not self._single_shot:
            self.start()


class _StubQEventLoop:
    def exec_(self):
        raise RuntimeError(
            "QEventLoop is unavailable in headless pyrpl; " + _INSTALL_HINT
        )

    def exec(self):
        self.exec_()

    def quit(self):
        pass

    def processEvents(self, *args, **kwargs):
        pass


class _StubQCoreApplicationMeta(type):
    def instance(cls):
        return None


class _StubQCoreApplication(metaclass=_StubQCoreApplicationMeta):
    pass


class _StubQApplicationMeta(type):
    def instance(cls):
        return None


class _StubQApplication(metaclass=_StubQApplicationMeta):
    def __init__(self, *args, **kwargs):
        raise RuntimeError(
            "QApplication is unavailable in headless pyrpl; " + _INSTALL_HINT
        )


class _StubQFileDialogMeta(type):
    def __getattr__(cls, name):
        raise RuntimeError(
            f"QFileDialog.{name} is unavailable in headless pyrpl; " + _INSTALL_HINT
        )


class _StubQFileDialog(metaclass=_StubQFileDialogMeta):
    pass


def _make_stub_qtcore() -> types.SimpleNamespace:
    ns = types.SimpleNamespace()
    ns.QObject = _StubQObject
    ns.Signal = _StubSignal
    ns.SignalInstance = _StubSignalInstance
    ns.pyqtBoundSignal = _StubSignalInstance
    ns.QTimer = _StubQTimer
    ns.QEventLoop = _StubQEventLoop
    ns.QCoreApplication = _StubQCoreApplication
    return ns


def _make_stub_qtwidgets() -> types.SimpleNamespace:
    ns = types.SimpleNamespace()
    ns.QApplication = _StubQApplication
    ns.QFileDialog = _StubQFileDialog
    return ns


def _make_namespaces(force_stub: bool = False):
    """
    Returns (QtCore, QtWidgets, has_qt). If `force_stub` is True, returns the
    stub namespaces even if qtpy is installed. Used by tests.
    """
    if not force_stub:
        try:
            from qtpy import QtCore, QtWidgets  # type: ignore
            return QtCore, QtWidgets, True
        except ImportError:
            pass
    return _make_stub_qtcore(), _make_stub_qtwidgets(), False


QtCore, QtWidgets, HAS_QT = _make_namespaces()

if not HAS_QT:
    logger.info("pyrpl: Qt not available; running in headless mode (stubs active)")
```

- [ ] **Step 1.4: Run tests to verify they pass**

Run: `pytest pyrpl/test/test_headless.py -v -k "not _integration"`
Expected: all 11 tests pass.

- [ ] **Step 1.5: Commit**

```bash
git add pyrpl/_qt_compat.py pyrpl/test/test_headless.py
git commit -m "feat: add _qt_compat shim with stub QtCore/QtWidgets (headless pyrpl)"
```

---

## Task 2: Swap qtpy import in `pyrpl/modules.py`

**Files:**
- Modify: `pyrpl/modules.py:29`

- [ ] **Step 2.1: Edit the import**

In `pyrpl/modules.py`, change line 29:

```python
# Before
from qtpy import QtCore
```

to:

```python
# After
from ._qt_compat import QtCore
```

- [ ] **Step 2.2: Verify existing tests still pass (Qt present)**

Run: `pytest pyrpl/test/test_headless.py -v`
Expected: all 11 tests pass (nothing in modules.py is exercised yet; this is a regression check that the module still loads).

Also run: `python -c "from pyrpl.modules import SignalLauncher; s = SignalLauncher(None); s.emit_signal_by_name('update_attribute_by_name', 'x', [1]); print('ok')"`
Expected: prints `ok` without error.

- [ ] **Step 2.3: Commit**

```bash
git add pyrpl/modules.py
git commit -m "refactor(modules): import QtCore via _qt_compat shim"
```

---

## Task 3: Swap qtpy import in `pyrpl/memory.py`

**Files:**
- Modify: `pyrpl/memory.py` (find the `from qtpy import QtCore` line)

- [ ] **Step 3.1: Edit the import**

Find the line:

```python
from qtpy import QtCore
```

and replace with:

```python
from ._qt_compat import QtCore
```

- [ ] **Step 3.2: Verify MemoryTree still loads**

Run: `python -c "from pyrpl.memory import MemoryTree; t = MemoryTree(None); print('ok')"`
Expected: prints `ok`. (None filename uses in-memory OrderedDict; no file I/O required.)

- [ ] **Step 3.3: Commit**

```bash
git add pyrpl/memory.py
git commit -m "refactor(memory): import QtCore via _qt_compat shim"
```

---

## Task 4: Swap qtpy imports in `pyrpl/hardware_modules/pid.py` and `iir/iir.py`

**Files:**
- Modify: `pyrpl/hardware_modules/pid.py:142`
- Modify: `pyrpl/hardware_modules/iir/iir.py:20`

- [ ] **Step 4.1: Edit `hardware_modules/pid.py`**

Change line 142:

```python
# Before
from qtpy import QtCore
```

to:

```python
# After
from .._qt_compat import QtCore
```

- [ ] **Step 4.2: Edit `hardware_modules/iir/iir.py`**

Change line 20 (find the qtpy import line — it's small, may be exactly `from qtpy import QtCore` or similar):

```python
# Before
from qtpy import QtCore
```

to:

```python
# After
from ..._qt_compat import QtCore
```

Note the three dots: `iir/iir.py` is nested one level deeper than `hardware_modules/pid.py`.

- [ ] **Step 4.3: Verify the modules import cleanly**

Run: `python -c "import pyrpl.hardware_modules.pid; import pyrpl.hardware_modules.iir.iir; print('ok')"`
Expected: prints `ok`.

- [ ] **Step 4.4: Commit**

```bash
git add pyrpl/hardware_modules/pid.py pyrpl/hardware_modules/iir/iir.py
git commit -m "refactor(hardware_modules): import QtCore via _qt_compat shim"
```

---

## Task 5: Swap qtpy imports in software_modules (loop, lockbox, stage, gainoptimizer)

**Files:**
- Modify: `pyrpl/software_modules/loop.py`
- Modify: `pyrpl/software_modules/lockbox/lockbox.py`
- Modify: `pyrpl/software_modules/lockbox/stage.py`
- Modify: `pyrpl/software_modules/lockbox/gainoptimizer.py`

These software modules are pulled in by `pyrpl/__init__.py` via the `from .pyrpl import *` chain, so they must at least *import* cleanly without Qt. Their functional behavior in headless mode is out of scope.

- [ ] **Step 5.1: Find each qtpy import**

For each of the four files, find a line of the form `from qtpy import QtCore` (or `from qtpy import QtCore, QtWidgets`, etc.).

- [ ] **Step 5.2: Edit `software_modules/loop.py`**

Change `from qtpy import QtCore` (adjust if different symbols are imported) to:

```python
from .._qt_compat import QtCore
```

- [ ] **Step 5.3: Edit `software_modules/lockbox/lockbox.py`**

Change `from qtpy import QtCore` to:

```python
from ..._qt_compat import QtCore
```

- [ ] **Step 5.4: Edit `software_modules/lockbox/stage.py`**

Change `from qtpy import QtCore` to:

```python
from ..._qt_compat import QtCore
```

- [ ] **Step 5.5: Edit `software_modules/lockbox/gainoptimizer.py`**

Change `from qtpy import QtCore` to:

```python
from ..._qt_compat import QtCore
```

- [ ] **Step 5.6: Verify each imports cleanly**

Run: `python -c "import pyrpl.software_modules.loop; import pyrpl.software_modules.lockbox.lockbox; import pyrpl.software_modules.lockbox.stage; import pyrpl.software_modules.lockbox.gainoptimizer; print('ok')"`
Expected: prints `ok`.

If any import fails because it was importing something other than `QtCore` (e.g. `from qtpy import QtCore, QtWidgets`), extend the replacement to include those names:

```python
from .._qt_compat import QtCore, QtWidgets   # or as needed
```

- [ ] **Step 5.7: Commit**

```bash
git add pyrpl/software_modules/loop.py pyrpl/software_modules/lockbox/
git commit -m "refactor(software_modules): import Qt via _qt_compat shim"
```

---

## Task 6: Swap qtpy import + guard QApplication in `pyrpl/__init__.py`

**Files:**
- Modify: `pyrpl/__init__.py:30` and `pyrpl/__init__.py:48-61`

- [ ] **Step 6.1: Edit the import**

Change line 30:

```python
# Before
from qtpy import QtCore, QtWidgets
```

to:

```python
# After
from ._qt_compat import QtCore, QtWidgets, HAS_QT
```

- [ ] **Step 6.2: Guard the IPython `%gui qt` block**

Find lines ~48-54:

```python
INTERACTIVE = isnotebook()  # True if we are in an interactive IPython session

if INTERACTIVE:
    from IPython import get_ipython

    IPYTHON = get_ipython()
    IPYTHON.run_line_magic("gui", "qt")
```

Replace with:

```python
INTERACTIVE = isnotebook()  # True if we are in an interactive IPython session

if INTERACTIVE and HAS_QT:
    from IPython import get_ipython

    IPYTHON = get_ipython()
    IPYTHON.run_line_magic("gui", "qt")
```

- [ ] **Step 6.3: Guard the QApplication block**

Find lines ~56-61:

```python
# get QApplication instance

APP = QtWidgets.QApplication.instance()
if APP is None:
    logger.debug('Creating new QApplication instance "pyrpl"')
    APP = QtWidgets.QApplication(["pyrpl"])
```

Replace with:

```python
# get QApplication instance (only in GUI mode)

if HAS_QT:
    APP = QtWidgets.QApplication.instance()
    if APP is None:
        logger.debug('Creating new QApplication instance "pyrpl"')
        APP = QtWidgets.QApplication(["pyrpl"])
else:
    APP = None
```

- [ ] **Step 6.4: Verify pyrpl still imports (Qt present case)**

Run: `python -c "import pyrpl; print('HAS_QT=', pyrpl._qt_compat.HAS_QT); print('APP=', pyrpl.APP)"`
Expected (with Qt installed): `HAS_QT= True`, `APP= <QApplication object at ...>`.

- [ ] **Step 6.5: Commit**

```bash
git add pyrpl/__init__.py
git commit -m "refactor(__init__): guard QApplication creation behind HAS_QT"
```

---

## Task 7: Swap qtpy import + conditional event loop in `pyrpl/async_utils.py`

**Files:**
- Modify: `pyrpl/async_utils.py:38`, `:50-59`, `:140-203`

This is the largest change. The existing module creates a `qasync.QEventLoop` and uses it inside `wait()`. Both must be replaced with pure asyncio equivalents in headless mode.

- [ ] **Step 7.1: Edit the top imports**

Change line 38:

```python
# Before
from qtpy import QtWidgets, QtCore
```

to:

```python
# After
from ._qt_compat import QtWidgets, QtCore, HAS_QT
```

- [ ] **Step 7.2: Guard QApplication creation (lines 50-53)**

Replace:

```python
APP = QtWidgets.QApplication.instance()
if APP is None:
    # logger.debug('Creating new QApplication instance "pyrpl"')
    APP = QtWidgets.QApplication(["pyrpl"])
```

with:

```python
if HAS_QT:
    APP = QtWidgets.QApplication.instance()
    if APP is None:
        # logger.debug('Creating new QApplication instance "pyrpl"')
        APP = QtWidgets.QApplication(["pyrpl"])
else:
    APP = None
```

- [ ] **Step 7.3: Make `LOOP` conditional (line 55)**

Replace:

```python
LOOP = qasync.QEventLoop(already_running=False)  # Since tasks scheduled in this loop seem to
# fall in the standard QEventLoop, and we never explicitly ask to run this
# loop, it might seem useless to send all tasks to LOOP, however, a task
# scheduled in the default loop seem to never get executed with IPython
# kernel integration.
```

with:

```python
if HAS_QT:
    import qasync
    LOOP = qasync.QEventLoop(already_running=False)  # see comment below
else:
    LOOP = asyncio.new_event_loop()
# Historical note: we route tasks through LOOP rather than the default loop
# because the IPython Qt integration wouldn't execute them on the default loop.
# In headless mode there's no IPython Qt kernel to worry about, so a fresh
# asyncio loop suffices.
```

Also remove the top-level `import qasync` line (line 43) — it is now conditional.

- [ ] **Step 7.4: Guard the IPython `%gui qt` block (lines 66-72)**

Replace:

```python
INTERACTIVE = isnotebook()  # True if we are in an interactive IPython session

if INTERACTIVE:
    from IPython import get_ipython

    IPYTHON = get_ipython()
    IPYTHON.run_line_magic("gui", "qt")
```

with:

```python
INTERACTIVE = isnotebook()  # True if we are in an interactive IPython session

if INTERACTIVE and HAS_QT:
    from IPython import get_ipython

    IPYTHON = get_ipython()
    IPYTHON.run_line_magic("gui", "qt")
```

- [ ] **Step 7.5: Add a headless branch to `wait()`**

Find the `def wait(future, timeout=None):` function (starts ~line 140). Replace its body with:

```python
def wait(future, timeout=None):
    if not HAS_QT:
        return _wait_headless(future, timeout)
    if INTERACTIVE:
        """
           This function is used to turn async coroutines into blocking functions:
           Returns the result of the future only once it is ready. This function
           won't block the eventloop while waiting for other events.
           ex:
           def single(self):
               curve = scope.single_async()
               return wait(curve)

           BEWARE: never use wait in a coroutine (use builtin await instead)
           """
        new_future = ensure_future(asyncio_wait({future}, timeout=timeout))
        # Bridge qt eventloop and asyncio
        loop = QtCore.QEventLoop()

        def quit(*args):
            loop.quit()

        new_future.add_done_callback(quit)
        loop.exec_()
        done, pending = new_future.result()
        if future in done:
            return future.result()
    else:
        loop = asyncio.get_event_loop()
        if asyncio.iscoroutine(future):
            future = asyncio.ensure_future(future, loop=loop)

        app = QtCore.QCoreApplication.instance()
        deadline = loop.time() + timeout if timeout is not None else None

        if app is None:
            loop.run_until_complete(future)
        else:
            while not future.done():
                # pump Qt
                app.processEvents(QtCore.QEventLoop.AllEvents, 50)
                # pump asyncio
                loop.call_soon(loop.stop)
                loop.run_forever()

                if deadline is not None:
                    remaining = deadline - loop.time()
                    if remaining <= 0:
                        break

        if not future.done():
            raise TimeoutError("Timeout exceeded")

        return future.result()


def _wait_headless(future, timeout):
    """
    Pure-asyncio blocking wait for `future`, used when Qt is absent.
    Runs the pyrpl LOOP until the future completes or timeout expires.
    """
    global LOOP
    if asyncio.iscoroutine(future):
        future = asyncio.ensure_future(future, loop=LOOP)

    if timeout is None:
        LOOP.run_until_complete(future)
    else:
        try:
            LOOP.run_until_complete(asyncio.wait_for(future, timeout))
        except asyncio.TimeoutError:
            raise TimeoutError("Timeout exceeded")

    return future.result()
```

- [ ] **Step 7.6: Extend `test_headless.py` with async wait tests**

Append to `pyrpl/test/test_headless.py`:

```python
# --- async_utils headless wait tests ------------------------------------------

@pytest.fixture
def headless_async_utils(monkeypatch):
    """Reload async_utils with HAS_QT forced to False."""
    from pyrpl import _qt_compat
    QtCore, QtWidgets, _ = _qt_compat._make_namespaces(force_stub=True)
    monkeypatch.setattr(_qt_compat, "QtCore", QtCore)
    monkeypatch.setattr(_qt_compat, "QtWidgets", QtWidgets)
    monkeypatch.setattr(_qt_compat, "HAS_QT", False)
    # Reimport async_utils so its module-level branches pick up the patched
    # HAS_QT=False path.
    if "pyrpl.async_utils" in sys.modules:
        del sys.modules["pyrpl.async_utils"]
    from pyrpl import async_utils
    yield async_utils


def test_headless_wait_returns_future_result(headless_async_utils):
    async_utils = headless_async_utils

    async def produce():
        return 42

    fut = async_utils.ensure_future(produce())
    result = async_utils.wait(fut, timeout=1.0)
    assert result == 42


def test_headless_wait_raises_on_timeout(headless_async_utils):
    async_utils = headless_async_utils

    async def slow():
        await asyncio.sleep(2.0)
        return "never"

    fut = async_utils.ensure_future(slow())
    with pytest.raises(TimeoutError):
        async_utils.wait(fut, timeout=0.1)
```

- [ ] **Step 7.7: Run tests**

Run: `pytest pyrpl/test/test_headless.py -v`
Expected: all tests pass (including the two new async ones).

- [ ] **Step 7.8: Commit**

```bash
git add pyrpl/async_utils.py pyrpl/test/test_headless.py
git commit -m "feat(async_utils): conditional qasync/asyncio loop for headless mode"
```

---

## Task 8: Swap qtpy import + guard QFileDialog in `pyrpl/pyrpl.py`

**Files:**
- Modify: `pyrpl/pyrpl.py:148-158`, `:253-274`

- [ ] **Step 8.1: Edit the import + remove the Qt-binding check**

Find lines 148-158:

```python
from qtpy import QtWidgets, API_NAME

if API_NAME is None:
    raise RuntimeError(
        "No Qt binding found.\n"
        "Install one of:\n"
        "  pip install pyrpl[qt-pyqt5]"
        "  pip install pyrpl[qt-pyqt6]\n"
        "  pip install pyrpl[qt-pyside6]\n"
        "  pip install pyrpl[qt-pyside2]\n"
    )
```

Replace with:

```python
from ._qt_compat import QtWidgets, HAS_QT
```

The previous `API_NAME is None` check raised on missing Qt; headless mode handles that case gracefully now, so the raise is removed. GUI paths still fail loudly via the stub `QApplication` / `QFileDialog` when invoked.

- [ ] **Step 8.2: Guard the `QFileDialog` call in `Pyrpl.__init__`**

Find the block around lines 259-274:

```python
if config is None:
    if gui:
        self.logger.info(
            "Please select or create a configuration file in the file selector window!"
        )
        config = QtWidgets.QFileDialog.getSaveFileName(
            directory=user_config_dir,
            caption="Pick or create a configuration "
            "file, or hit 'cancel' for no "
            "file (all configuration will be "
            "discarded after restarting)!",
            options=QtWidgets.QFileDialog.DontConfirmOverwrite,
            filter="*.yml",
        )
        if not isinstance(config, basestring):
            config = config[0]
```

Replace the `if gui:` line (and add an explicit headless check) so the whole thing becomes:

```python
if config is None:
    if gui and HAS_QT:
        self.logger.info(
            "Please select or create a configuration file in the file selector window!"
        )
        config = QtWidgets.QFileDialog.getSaveFileName(
            directory=user_config_dir,
            caption="Pick or create a configuration "
            "file, or hit 'cancel' for no "
            "file (all configuration will be "
            "discarded after restarting)!",
            options=QtWidgets.QFileDialog.DontConfirmOverwrite,
            filter="*.yml",
        )
        if not isinstance(config, basestring):
            config = config[0]
    elif gui and not HAS_QT:
        raise RuntimeError(
            "headless pyrpl requires an explicit config path; "
            "pass config= or install pyrpl[gui]"
        )
```

Leave the downstream `else:  # command line` branch untouched — users explicitly passing `gui=False` still get command-line config selection.

- [ ] **Step 8.3: Add a test for the clear-error case**

Append to `pyrpl/test/test_headless.py`:

```python
# --- Pyrpl() headless-without-config raises clear error -----------------------

def test_pyrpl_no_config_headless_raises_clear_error(monkeypatch):
    """If Qt is absent and the user doesn't pass a config path, raise a
    RuntimeError whose message includes `pyrpl[gui]`."""
    from pyrpl import _qt_compat
    monkeypatch.setattr(_qt_compat, "HAS_QT", False)

    # Force pyrpl.pyrpl module to re-read HAS_QT
    if "pyrpl.pyrpl" in sys.modules:
        importlib.reload(sys.modules["pyrpl.pyrpl"])
    from pyrpl.pyrpl import Pyrpl

    with pytest.raises(RuntimeError, match=r"pyrpl\[gui\]"):
        Pyrpl(config=None, gui=True)
```

- [ ] **Step 8.4: Run tests**

Run: `pytest pyrpl/test/test_headless.py -v`
Expected: all tests pass.

- [ ] **Step 8.5: Commit**

```bash
git add pyrpl/pyrpl.py pyrpl/test/test_headless.py
git commit -m "feat(pyrpl): guard QFileDialog behind HAS_QT, clear headless error"
```

---

## Task 9: Update `pyproject.toml` to move Qt deps into extras

**Files:**
- Modify: `pyproject.toml:33-48`

- [ ] **Step 9.1: Move Qt deps out of `dependencies`**

In the `[project]` section, change:

```toml
# Core dependencies only
dependencies = [
    "scp",
    "pyyaml",
    "pyqtgraph",
    "numpy>=1.9",
    "paramiko>=2.0",
    "qtpy",
    "qasync"
]
```

to:

```toml
# Core dependencies only (Qt stack is optional — see [project.optional-dependencies].gui)
dependencies = [
    "scp",
    "pyyaml",
    "numpy>=1.9",
    "paramiko>=2.0",
]
```

- [ ] **Step 9.2: Add a `gui` extras group and alias `qt-pyqt5` to it**

In the `[project.optional-dependencies]` section, change:

```toml
qt-pyqt5 = ["PyQt5"]
qt-pyqt6 = ["PyQt6"]
qt-pyside2 = ["PySide2"]
qt-pyside6 = ["PySide6"]
```

to:

```toml
# GUI stack. All four qt-* extras pull in the same base `gui` set (qtpy, qasync,
# pyqtgraph) plus a specific Qt binding. `pip install pyrpl[gui]` gives the
# common base + PyQt5 (the default binding pyrpl has historically used).
gui       = ["qtpy", "qasync", "pyqtgraph", "PyQt5"]
qt-pyqt5  = ["qtpy", "qasync", "pyqtgraph", "PyQt5"]
qt-pyqt6  = ["qtpy", "qasync", "pyqtgraph", "PyQt6"]
qt-pyside2 = ["qtpy", "qasync", "pyqtgraph", "PySide2"]
qt-pyside6 = ["qtpy", "qasync", "pyqtgraph", "PySide6"]
```

- [ ] **Step 9.3: Verify the project still builds**

Run: `pip install -e . --dry-run`
Expected: resolves successfully; no Qt in the core dependency list.

Run: `python -c "import pyrpl; print('HAS_QT=', pyrpl._qt_compat.HAS_QT)"`
Expected (current dev env, Qt still installed): `HAS_QT= True`. Nothing should regress.

- [ ] **Step 9.4: Commit**

```bash
git add pyproject.toml
git commit -m "build: move Qt stack into optional [gui] extras group"
```

---

## Task 10: Integration smoke test — scope path via mocks

**Files:**
- Modify: `pyrpl/test/test_headless.py` (append)

- [ ] **Step 10.1: Append an integration test that exercises `scope.single()` end-to-end**

Append:

```python
# --- End-to-end scope.single() with mocked client -----------------------------

def test_scope_single_returns_array_in_headless_mode(monkeypatch):
    """
    Exercise async_utils.wait() end-to-end in headless mode by constructing a
    lightweight stand-in for the acquisition pipeline: a fake `_single_async`
    coroutine that returns a pre-canned numpy array, routed through `wait`.
    This does not require real hardware.
    """
    from pyrpl import _qt_compat
    monkeypatch.setattr(_qt_compat, "HAS_QT", False)

    # Reimport async_utils with HAS_QT patched
    if "pyrpl.async_utils" in sys.modules:
        del sys.modules["pyrpl.async_utils"]
    from pyrpl import async_utils

    expected = np.zeros((2, 16384), dtype=np.float32)

    async def fake_single_async():
        return expected

    fut = async_utils.ensure_future(fake_single_async())
    got = async_utils.wait(fut, timeout=1.0)
    assert isinstance(got, np.ndarray)
    assert got.shape == (2, 16384)
    np.testing.assert_array_equal(got, expected)
```

- [ ] **Step 10.2: Run tests**

Run: `pytest pyrpl/test/test_headless.py -v`
Expected: all tests pass, including the new scope integration test.

- [ ] **Step 10.3: Commit**

```bash
git add pyrpl/test/test_headless.py
git commit -m "test(headless): add end-to-end scope.single() mock integration"
```

---

## Task 11: Final verification — run pyrpl without Qt installed

This is the acceptance gate. We verify that a Qt-free environment can `import pyrpl`, construct a `RedPitaya`, and reach the scope path. This step is **manual** because it requires toggling the Qt install in a real environment.

- [ ] **Step 11.1: Create a fresh venv and install without Qt extras**

```bash
python -m venv /tmp/pyrpl-headless-test
source /tmp/pyrpl-headless-test/bin/activate
pip install -e /home/fbguser/pyrpl
pip install pytest numpy
```

Confirm neither qtpy nor PyQt5 is present:
```bash
pip list | grep -iE "pyqt|qtpy|qasync" || echo "NO Qt installed"
```
Expected: `NO Qt installed`.

- [ ] **Step 11.2: Run headless test file**

```bash
pytest /home/fbguser/pyrpl/pyrpl/test/test_headless.py -v
```

Expected: all tests pass. In particular, `HAS_QT` is `False` without forcing.

- [ ] **Step 11.3: Import smoke test**

```bash
python -c "import pyrpl; print('HAS_QT=', pyrpl._qt_compat.HAS_QT); print('APP=', pyrpl.APP); from pyrpl import RedPitaya; print('RedPitaya class ok')"
```

Expected:
```
HAS_QT= False
APP= None
RedPitaya class ok
```

- [ ] **Step 11.4: (Optional) Real hardware test**

On a machine with a real Red Pitaya:

```bash
cd /home/fbguser/fbg-rp-aquistion
# Remove the QT_QPA_PLATFORM=offscreen workaround from run-dev.sh first if present
./run-dev.sh --hat --sim
```

Expected: sweeps arrive at the receiver, `frame_count` increments. No `QT_QPA_PLATFORM` hack needed.

If real hardware is not available, note this in the commit message and rely on steps 11.1–11.3 for acceptance.

- [ ] **Step 11.5: Clean up and commit verification notes**

```bash
deactivate
rm -rf /tmp/pyrpl-headless-test
```

Nothing else to commit — the plan is complete.

---

## Self-Review Notes

**Spec coverage:**
- In-scope items (import, RedPitaya, scope setters, scope.single, rp.end): covered by tasks 1–10 + manual verification in 11.
- Auto-detect (no env var): centralized in `_qt_compat._make_namespaces` (Task 1).
- Stub surface matches spec exactly (Task 1).
- File-by-file table: Tasks 2–8 cover all 11 modified files; Task 9 covers packaging. Note this plan covers four software_modules files that the spec table did not enumerate individually (they fell under "transitively imported by `__init__.py`"); adding them is consistent with the spec's intent that the import path must succeed.
- Data flow — headless wait(): Task 7.
- Error handling — clear `RuntimeError` for GUI-only paths in headless mode: Tasks 1 (stubs), 8 (Pyrpl class).
- Testing — four smoke test categories from spec: covered by tests added across tasks 1, 7, 8, 10.
- Success criterion (`pip uninstall` + `pytest` passes; real hardware works): Task 11.

**Type consistency:** `HAS_QT` spelled identically across all tasks. `_qt_compat`, `_make_namespaces`, `_StubQObject`, `_StubSignal`, `_StubQTimer`, `QtCore.QObject`, `QtCore.Signal`, `QtCore.SignalInstance`, `QtCore.pyqtBoundSignal`, `QtCore.QTimer`, `QtCore.QEventLoop`, `QtCore.QCoreApplication`, `QtWidgets.QApplication`, `QtWidgets.QFileDialog` all consistent.

**Placeholders:** None — every step has concrete file paths, code, commands, and expected output.
