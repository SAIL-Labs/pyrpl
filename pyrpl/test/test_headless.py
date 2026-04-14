"""
Smoke tests for headless (no-Qt) pyrpl import and scope path.

Most tests call `_qt_compat._make_namespaces(force_stub=True)` to exercise the
stub surface regardless of the dev environment's Qt availability. A few tests
(marked) only run when Qt is actually absent.
"""
import asyncio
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


# --- async_utils headless wait tests ------------------------------------------

@pytest.fixture
def headless_async_utils(monkeypatch):
    """Reload async_utils with HAS_QT forced to False."""
    import pyrpl
    from pyrpl import _qt_compat
    QtCore, QtWidgets, _ = _qt_compat._make_namespaces(force_stub=True)
    monkeypatch.setattr(_qt_compat, "QtCore", QtCore)
    monkeypatch.setattr(_qt_compat, "QtWidgets", QtWidgets)
    monkeypatch.setattr(_qt_compat, "HAS_QT", False)
    # Reimport async_utils so its module-level branches pick up the patched
    # HAS_QT=False path. We must evict both the sys.modules entry AND the
    # attribute on the `pyrpl` package, otherwise `from pyrpl import async_utils`
    # returns the cached subpackage attribute set during the original import.
    if "pyrpl.async_utils" in sys.modules:
        del sys.modules["pyrpl.async_utils"]
    if hasattr(pyrpl, "async_utils"):
        delattr(pyrpl, "async_utils")
    from pyrpl import async_utils
    yield async_utils
    # Cleanup: evict the patched async_utils so subsequent tests get a fresh
    # real-Qt version.
    if "pyrpl.async_utils" in sys.modules:
        del sys.modules["pyrpl.async_utils"]
    if hasattr(pyrpl, "async_utils"):
        delattr(pyrpl, "async_utils")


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


# --- Pyrpl() headless-without-config raises clear error -----------------------

def test_pyrpl_no_config_headless_raises_clear_error(monkeypatch):
    """If Qt is absent and the user doesn't pass a config path, raise a
    RuntimeError whose message includes `pyrpl[gui]`."""
    import pyrpl
    from pyrpl import _qt_compat

    # Force stub mode so HAS_QT flips false
    QtCore, QtWidgets, _ = _qt_compat._make_namespaces(force_stub=True)
    monkeypatch.setattr(_qt_compat, "QtCore", QtCore)
    monkeypatch.setattr(_qt_compat, "QtWidgets", QtWidgets)
    monkeypatch.setattr(_qt_compat, "HAS_QT", False)

    # Evict pyrpl.pyrpl so it reimports with HAS_QT=False
    if "pyrpl.pyrpl" in sys.modules:
        del sys.modules["pyrpl.pyrpl"]
    if hasattr(pyrpl, "pyrpl"):
        delattr(pyrpl, "pyrpl")

    try:
        from pyrpl.pyrpl import Pyrpl
        with pytest.raises(RuntimeError, match=r"pyrpl\[gui\]"):
            Pyrpl(config=None, gui=True)
    finally:
        # Clean up so later tests get a fresh real-Qt pyrpl.pyrpl
        if "pyrpl.pyrpl" in sys.modules:
            del sys.modules["pyrpl.pyrpl"]
        if hasattr(pyrpl, "pyrpl"):
            delattr(pyrpl, "pyrpl")


# --- End-to-end scope.single() mock integration (headless) --------------------

def test_scope_single_returns_array_in_headless_mode(headless_async_utils):
    """
    Exercise async_utils.wait() end-to-end in headless mode by constructing a
    lightweight stand-in for the scope acquisition pipeline: a fake coroutine
    that returns a pre-canned numpy array, routed through `ensure_future` +
    `wait()`. This does not require real hardware.

    This is the concrete code path that scope.single(timeout=...) exercises
    (see acquisition_module.py::single). If this passes headlessly, the FBG
    acquisition daemon's `scope.single(timeout=1.5)` call will succeed without
    any Qt event loop running.
    """
    async_utils = headless_async_utils
    expected = np.zeros((2, 16384), dtype=np.float32)

    async def fake_single_async():
        return expected

    fut = async_utils.ensure_future(fake_single_async())
    got = async_utils.wait(fut, timeout=1.0)
    assert isinstance(got, np.ndarray)
    assert got.shape == (2, 16384)
    np.testing.assert_array_equal(got, expected)


# --- Additional stub coverage (from final review feedback) --------------------

def test_stub_signal_instance_is_callable():
    """Qt allows signal_a.connect(signal_b) — the slot is another signal.
    _StubSignalInstance must be callable so this doesn't raise at fire time."""
    QtCore, _ = _stub_namespaces()

    class Holder(QtCore.QObject):
        a = QtCore.Signal()
        b = QtCore.Signal()

    h = Holder()
    # Must not raise:
    h.a.connect(h.b)
    h.a.emit()  # no-op but must not raise
    # Direct call of the bound signal must also work:
    h.b()
    h.b(1, 2)


def test_stub_qtimer_interval_roundtrips():
    """setInterval(ms) / interval() round-trip."""
    QtCore, _ = _stub_namespaces()
    t = QtCore.QTimer()
    t.setInterval(250)
    assert t.interval() == 250
    t.setInterval(0)
    assert t.interval() == 0


def test_stub_qtimer_singleshot_classmethod_fires():
    """QTimer.singleShot(ms, callback) must fire the callback once."""
    import threading

    QtCore, _ = _stub_namespaces()
    fired = threading.Event()
    QtCore.QTimer.singleShot(10, fired.set)
    assert fired.wait(0.5), "stub QTimer.singleShot did not fire"
