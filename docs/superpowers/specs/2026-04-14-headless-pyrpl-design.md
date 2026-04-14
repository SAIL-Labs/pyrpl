# Headless pyrpl — design

## Goal

Let `import pyrpl` succeed and the scope acquisition path function on a machine where Qt (`qtpy`, `PyQt5`, `qasync`) is not installed. GUI users see no change.

## Scope

In scope:

- `import pyrpl` without Qt installed.
- `pyrpl.RedPitaya(hostname, gui=False)` construction.
- `rp.scope` register setters (`input1`, `trigger_source`, `threshold`, `hysteresis`, `average`, `rolling_mode`, `decimation`).
- `rp.scope.single(timeout=N)` returning an ndarray of shape `(2, N)`.
- `rp.end()` cleanup.

Out of scope:

- The GUI top-level `Pyrpl` class in headless mode (raises a clear error instead).
- Widgets (`pyrpl/widgets/**`) — untouched.
- Lockbox, network_analyzer, spectrum_analyzer software modules — may or may not work headlessly; not verified.
- Upstreaming a PR to `pyrpl-fpga/pyrpl` — separate effort after local validation.
- A `PYRPL_HEADLESS=1` env override. Detection is pure auto via `try/except ImportError`.

## Detection mechanism

Auto-detect only. At import time, `pyrpl._qt_compat` attempts `from qtpy import QtCore, QtWidgets`. Success ⇒ re-export real Qt, `HAS_QT = True`. `ImportError` ⇒ install stubs and `HAS_QT = False`. No flags, no env vars, no user action required beyond uninstalling Qt.

## Architecture

One new module `pyrpl/_qt_compat.py` owns the Qt/no-Qt decision. Every site in pyrpl core that currently does `from qtpy import QtCore, QtWidgets` is rewritten to `from pyrpl._qt_compat import QtCore, QtWidgets, HAS_QT`. Qt-API-shaped code elsewhere (`class Foo(QtCore.QObject)`, `QtCore.Signal(...)`, `QTimer().timeout.connect(...)`) is unchanged — it operates on real Qt or on stubs depending on what `_qt_compat` loaded.

### Stub surface

Only the symbols pyrpl actually references:

| Symbol | Stub behavior |
|---|---|
| `QtCore.QObject` | Plain base class. `__init__` accepts and ignores `parent`. |
| `QtCore.Signal` | Class-level descriptor. On instance access, returns a per-instance bound signal with no-op `.emit(*args)`, `.connect(fn)`, `.disconnect()`. |
| `QtCore.SignalInstance` / `QtCore.pyqtBoundSignal` | Types that `isinstance()` checks in `modules.py` look for. Set both to the same class so existing checks pass. |
| `QtCore.QTimer` | Wrapper around `threading.Timer`. Exposes `.timeout.connect(fn)`, `.start(ms)`, `.stop()`, `.setInterval(ms)`, `.setSingleShot(bool)`. |
| `QtCore.QEventLoop` | Stub; `.exec_()` / `.exec()` / `.quit()` / `.processEvents()` raise `RuntimeError`. Never called in the headless path. |
| `QtCore.QCoreApplication.instance()` | Returns `None`. |
| `QtWidgets.QApplication.instance()` | Returns `None`. |
| `QtWidgets.QApplication.__init__` | Raises `RuntimeError("QApplication unavailable; install pyrpl[gui]")`. Any accidental GUI code path fails loud, not silent. |
| `QtWidgets.QFileDialog` | Attribute access raises `RuntimeError` with a "install pyrpl[gui]" hint. Referenced only in `Pyrpl.__init__`, guarded. |

Anything outside this list is not stubbed; accessing an un-stubbed attribute raises `AttributeError` naturally. If pyrpl grows new Qt usages upstream, those sites will fail loudly in headless mode — a visible signal to extend the stub, not a silent bug.

## File-by-file changes

| File | Change |
|---|---|
| `pyrpl/_qt_compat.py` *(new)* | Implements the try/except and stub classes above. ~120 LOC. |
| `pyrpl/__init__.py` | Swap `from qtpy import QtCore, QtWidgets` (L30) to `from pyrpl._qt_compat import QtCore, QtWidgets, HAS_QT`. Wrap `QApplication` creation (L58-61) and the IPython `%gui qt` magic (L50-54) in `if HAS_QT:`. |
| `pyrpl/async_utils.py` | Swap import. Skip the `QApplication` creation (L50-53) when `HAS_QT=False`. Replace `LOOP = qasync.QEventLoop(...)` (L55) with `LOOP = asyncio.new_event_loop()` when `HAS_QT=False` — don't import `qasync` at all in that branch. Modify `wait()` (L140-203): when `HAS_QT=False`, take the pure-asyncio pump path (already roughly present at L173-203), skipping the `app.processEvents()` call since `app is None`. |
| `pyrpl/modules.py` | Swap import. `SignalLauncher(QtCore.QObject)`, `QtCore.Signal(...)` class attrs, and `isinstance(val, QtCore.SignalInstance)` checks continue to work unchanged against stubs. |
| `pyrpl/memory.py` | Swap import. `QtCore.QTimer()` auto-save debounce (L510) works transparently against the stub `QTimer`. |
| `pyrpl/hardware_modules/pid.py` | Swap import. `QTimer` for integrator polling (L142) works against stub. Not used by the FBG acquisition path but kept consistent. |
| `pyrpl/hardware_modules/iir/iir.py` | Swap import. |
| `pyrpl/pyrpl.py` | Swap import. Guard the `QFileDialog.getSaveFileName()` call (L264): if `HAS_QT=False` and no `config=` passed, raise `RuntimeError("headless pyrpl requires an explicit config path; pass config= or install pyrpl[gui]")`. |
| `pyrpl/widgets/**` | **Unchanged.** Widgets are not imported on the headless path. Trying to import a widget without Qt will fail — correct behavior. |
| `setup.py` / `pyproject.toml` | Move `qtpy`, `PyQt5`, `qasync`, `pyqtgraph` from required dependencies into an optional extras group `gui`. Core install has no Qt deps. Keep the existing `qt-pyqt5` extra as an alias of `gui` so existing users' `pyrpl[qt-pyqt5]` installs keep working unchanged. |

## Data flow

**Startup (headless):**

```
import pyrpl
 ├─ pyrpl/_qt_compat.py:  try import qtpy → ImportError → install stubs, HAS_QT=False
 ├─ pyrpl/__init__.py:    HAS_QT=False → skip QApplication, skip %gui qt
 ├─ MemoryTree("global_config"):  QTimer inside = stub (threading.Timer-backed)
 └─ main imports:  redpitaya, hardware_modules, attributes, modules
     └─ modules.py:  SignalLauncher(QtCore.QObject) inherits stub; Signal attrs are no-op descriptors
```

**Acquisition (headless):**

```
rp = pyrpl.RedPitaya(hostname=..., gui=False)
 └─ redpitaya_client.py connects via SSH + socket (Qt-free already)
 └─ scope / asg / iq modules instantiated; SignalLaunchers have stub QObject base

scope.input1 = "in1"; scope.trigger_source = "ext_positive_edge"; ...
 └─ attribute setters may call SignalLauncher.emit_signal_by_name(...)
     └─ stub Signal.emit() is a no-op; module state still updates correctly

data = scope.single(timeout=1.5)
 └─ returns a future via existing async plumbing
 └─ async_utils.wait(future, timeout=1.5)
     └─ HAS_QT=False branch:
        loop = asyncio.new_event_loop()
        while not future.done():
            pump one asyncio step
            check deadline
        return future.result()
 └─ returns ndarray shape (2, N)
```

No Qt event loop is started. No `qasync` import. `threading.Timer` only fires on config auto-save debounce, which is idle during the acquire hot loop.

## Error handling

- **User calls a GUI-only path in headless mode** (e.g. `Pyrpl()` with no config, or imports a widget): raises `RuntimeError("<operation> requires Qt; install with `pip install pyrpl[gui]`")`. Clear and actionable.
- **Stub `QApplication()` constructor invoked**: raises `RuntimeError` instead of silently returning a dud object. Surfaces accidental GUI paths loudly.
- **`async_utils.wait()` timeout**: preserves the existing `TimeoutError`. `acquire.py` already catches it.
- **Qt present but broken** (e.g. server with Qt installed but no display): same behavior as today. Addressing that is out of scope.

## Testing

One new file `pyrpl/test/test_headless.py`, run in an environment with `qtpy`, `PyQt5`, and `qasync` uninstalled:

1. **Import-only**: `import pyrpl` succeeds; `pyrpl._qt_compat.HAS_QT is False`. Detects any new Qt import that sneaks in.
2. **Stubs behave**: `SignalLauncher(None)`, `.emit_signal_by_name('change_options', 'foo', [])`, `.connect_widget(None)`, `._clear()` — all no-crash.
3. **Scope path with mocked client**: monkeypatch `RedPitayaClient` and the scope's `_curve_async` to return `np.zeros((2, 16384))`; call `scope.single(timeout=0.5)`; assert returned array shape and dtype. Exercises the headless `async_utils.wait()` branch end-to-end without hardware.
4. **GUI-only path blocked clearly**: `Pyrpl()` with no config raises `RuntimeError` whose message mentions "requires Qt" — not a cryptic `NameError: QFileDialog`.

**Manual verification** (not automated): run `fbg-rp-aquistion/run-dev.sh` against real Red Pitaya hardware once. Success ⇒ sweeps produced, `frame_count` increments, no `QT_QPA_PLATFORM=offscreen` workaround needed.

**Success criterion:**

```bash
conda activate fbg-acquisition
pip uninstall -y qtpy PyQt5 qasync
pytest pyrpl/test/test_headless.py -v   # passes
./run-dev.sh                             # produces sweeps on real hardware
```

## Non-goals / follow-ups

- A `PYRPL_HEADLESS=1` env override — not needed if auto-detect works in practice; can be added later.
- Upstreaming a PR to `pyrpl-fpga/pyrpl` — reasonable to do after local validation; this spec is structured to be PR-friendly.
- Making the software modules (lockbox, network_analyzer, spectrum_analyzer) functionally work headlessly — out of scope; they'll import fine but are untested in that mode.
