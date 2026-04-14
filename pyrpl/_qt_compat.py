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
from typing import Callable, List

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

    def __call__(self, *args, **kwargs):
        # Qt allows `signal_a.connect(signal_b)` which re-emits signal_b when
        # signal_a fires. Our stub implements this by making bound signals
        # callable — call dispatches to emit (which is a no-op in headless
        # mode). Without this, connecting a QTimer.timeout to another Signal
        # raises TypeError on every tick.
        return self.emit(*args, **kwargs)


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
    pyrpl's only uses in memory.py and pid.py are single-shot; repeat is
    implemented for completeness.
    """

    def __init__(self, parent=None):
        self._interval_s = 0.0
        self._single_shot = False
        self._timer: "threading.Timer | None" = None
        self.timeout = _StubTimerSignal()

    def setInterval(self, ms: int):
        self._interval_s = max(0, int(ms)) / 1000.0

    def interval(self) -> int:
        """Return the interval in milliseconds (inverse of setInterval)."""
        return int(self._interval_s * 1000)

    def setSingleShot(self, flag: bool):
        self._single_shot = bool(flag)

    def isActive(self) -> bool:
        return self._timer is not None and self._timer.is_alive()

    def start(self, ms=None):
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

    @classmethod
    def singleShot(cls, ms: int, callback):
        """
        Qt's QTimer.singleShot convenience: invoke `callback` once after `ms`
        milliseconds. Returns the timer so the caller can hold a reference
        (though Qt's version is fire-and-forget).
        """
        t = cls()
        t.setInterval(ms)
        t.setSingleShot(True)
        t.timeout.connect(callback)
        t.start()
        return t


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
