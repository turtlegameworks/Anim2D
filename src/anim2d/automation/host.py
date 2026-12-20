"""Running the automation server inside a Qt program: the editor window, or the headless server.

QtExecutor hands each call from the HTTP threads to the Qt main thread, where the document and the
window live, and waits for the answer. A call that starts a nested event loop (MP4 export waits on
Qt Multimedia) does not let a second call run inside it: that one is queued until the first is done.

AutomationSettings are the Settings > AI & Automation preferences.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Any, Callable

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot

from . import DEFAULT_PORT, DEV_PORT
from .mcp import McpServer
from .server import AutomationServer

log = logging.getLogger(__name__)

CALL_TIMEOUT = 15 * 60  # seconds: a long video export is fine, a hung call is not forever


def default_port() -> int:
    from ..resources import is_dev_build
    return DEV_PORT if is_dev_build() else DEFAULT_PORT


@dataclass
class AutomationSettings:
    enabled: bool = True  # start the MCP server with the app
    port: int = 0  # 0: the default port (default_port())
    allow_scripts: bool = False  # offer anim2d_python / script.python

    @property
    def effective_port(self) -> int:
        return self.port if 1024 <= self.port <= 65535 else default_port()

    @classmethod
    def load(cls, store) -> "AutomationSettings":
        s = cls()
        s.enabled = _bool(store.value("automation/enabled", s.enabled))
        s.allow_scripts = _bool(store.value("automation/allow_scripts", s.allow_scripts))
        try:
            s.port = int(store.value("automation/port", s.port))
        except (TypeError, ValueError):
            s.port = 0
        return s

    def save(self, store) -> None:
        store.setValue("automation/enabled", self.enabled)
        store.setValue("automation/allow_scripts", self.allow_scripts)
        store.setValue("automation/port", self.port)


def _bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.lower() in ("true", "1", "yes")
    return bool(value)


class _Job:
    def __init__(self, fn: Callable[[], Any]):
        self.fn = fn
        self.done = threading.Event()
        self.result: Any = None
        self.error: BaseException | None = None


class QtExecutor(QObject):
    """Runs functions on the thread this object belongs to (create it on the main thread)."""
    _submit = Signal(object)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._busy = False
        self._submit.connect(self._run)  # queued when emitted from another thread

    def call(self, fn: Callable[[], Any]) -> Any:
        if QThread.currentThread() is self.thread():
            return fn()
        job = _Job(fn)
        self._submit.emit(job)
        if not job.done.wait(CALL_TIMEOUT):
            raise TimeoutError("Anim2D did not finish the command in time (is a dialog open in the editor?)")
        if job.error is not None:
            raise job.error
        return job.result

    @Slot(object)
    def _run(self, job: _Job) -> None:
        if self._busy or _modal_open():
            # Inside another call's nested event loop, or the user has a dialog open (a file chooser after
            # "discard changes?", Settings, an export in progress): wait until it is done.
            QTimer.singleShot(50, lambda: self._run(job))
            return
        self._busy = True
        try:
            job.result = job.fn()
        except BaseException as exc:  # handed back to the waiting thread
            job.error = exc
        finally:
            self._busy = False
            job.done.set()


def _modal_open() -> bool:
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    return isinstance(app, QApplication) and app.activeModalWidget() is not None


class AutomationHost(QObject):
    """The server, its session and settings, for the editor window (window=...) or headless (state=...)."""
    status_changed = Signal(str)
    activity = Signal(str)

    def __init__(self, window=None, state=None, kind: str = "app", library=None):
        super().__init__(window)
        from .session import Session
        self.settings = AutomationSettings()
        self.session = Session(state=state, window=window, library=library)
        self.executor = QtExecutor(self)
        self.mcp = self._mcp_for([])  # the running server's (this one refuses everything)
        self.kind = kind
        self.server: AutomationServer | None = None
        self.error = ""

    @property
    def running(self) -> bool:
        return self.server is not None and self.server.running

    def _mcp_for(self, owner: list) -> McpServer:
        """The MCP handler of one server (owner holds it once made): its calls only run while that very
        server is the one running, not after it was stopped or replaced (a port change)."""
        return McpServer(lambda fn: self.executor.call(lambda: self._guarded(fn, owner[0] if owner else None)),
                         allow_scripts=lambda: self.session.allow_scripts)

    def _guarded(self, fn, server: AutomationServer | None):
        """On the main thread: a call accepted by a server that was turned off or replaced since doesn't run
        (calls wait while a dialog such as Settings is open, and Settings can move the server)."""
        if server is None or server is not self.server or not self.running:
            from .mcp import McpError
            raise McpError(-32000, "Anim2D's automation server was turned off", status=503)
        return fn(self.session)

    @property
    def url(self) -> str:
        return self.server.url if self.server else ""

    def apply(self, settings: AutomationSettings) -> None:
        """Start, stop or move the server to match the settings."""
        self.settings = settings
        self.session.allow_scripts = settings.allow_scripts
        wanted = settings.effective_port if settings.enabled else None
        if self.running and wanted == self.server.port:
            self.status_changed.emit(self.status_text())
            return
        self.stop()
        self.error = ""
        if wanted is not None:
            self.start(wanted)
        self.status_changed.emit(self.status_text())

    def start(self, port: int) -> bool:
        from .docs import llms_txt
        owner: list = []
        mcp = self._mcp_for(owner)
        server = AutomationServer(mcp, port, self.kind, docs=lambda: llms_txt(self.session.registry),
                                  status=self._status, on_request=self.activity.emit)
        try:
            server.start()
        except OSError as exc:
            self.error = (f"Port {port} is in use by another program. Choose another port in Settings > "
                          f"AI & Automation." if getattr(exc, "errno", None) in (48, 98, 10048, 10013)
                          else f"Could not start on port {port}: {exc}")
            log.warning("automation server: %s", self.error)
            self.server = None
            return False
        owner.append(server)
        self.error = ""
        self.server, self.mcp = server, mcp
        return True

    def stop(self) -> None:
        if self.server is not None:
            self.server.stop()
            self.server = None

    def status_text(self) -> str:
        if self.running:
            return f"Running at {self.url}"
        if self.error:
            return self.error
        return "Off"

    def _status(self) -> dict[str, Any]:
        """GET /: read from the HTTP thread, so only plain attributes."""
        doc = self.session.doc
        return {"project": str(doc.path) if doc.path else None, "headless": self.session.headless,
                "scripts": self.session.allow_scripts}
