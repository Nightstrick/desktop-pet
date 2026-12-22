"""单实例进程守卫 —— Windows 命名互斥量防多开 + QLocalServer 唤醒已有真白实例。"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import sys
from typing import Callable, Optional

from PySide6.QtNetwork import QLocalServer, QLocalSocket

from pet.core.logging import log, log_swallowed

DEFAULT_MUTEX_NAME = "Local\\DesktopPetMashiroSingleInstance_v1"
DEFAULT_IPC_NAME = "DesktopPetMashiroIPC_v1"
_ERROR_ALREADY_EXISTS = 183


class SingleInstanceGuard:
    """确保同一时刻只有一个真白桌宠进程；再次双击启动时会唤醒已运行的真白。"""

    def __init__(
        self,
        mutex_name: str = DEFAULT_MUTEX_NAME,
        ipc_name: str = DEFAULT_IPC_NAME,
    ):
        self.mutex_name = str(mutex_name)
        self.ipc_name = str(ipc_name)
        self._mutex_handle: Optional[int] = None
        self._server: Optional[QLocalServer] = None
        self._on_activate: Optional[Callable[[], None]] = None
        self._acquired = False

    def set_activate_callback(self, callback: Optional[Callable[[], None]]):
        self._on_activate = callback

    def acquire(self) -> bool:
        """尝试抢占唯一实例锁。返回 True 表示当前是首个实例，False 表示已有实例在运行。"""
        if os.environ.get("DESKTOPPET_ALLOW_MULTI") == "1":
            self._acquired = True
            return True

        if sys.platform == "win32":
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
            kernel32.CreateMutexW.restype = wt.HANDLE
            kernel32.CloseHandle.argtypes = [wt.HANDLE]
            kernel32.CloseHandle.restype = wt.BOOL

            handle = kernel32.CreateMutexW(None, False, self.mutex_name)
            last_err = ctypes.get_last_error()
            if not handle:
                log.warning("CreateMutexW 失败 err=%s", last_err)
                return True
            if last_err == _ERROR_ALREADY_EXISTS:
                kernel32.CloseHandle(handle)
                self._acquired = False
                return False
            self._mutex_handle = int(handle)
        else:
            # 非 Windows 平台通过 QLocalSocket 探活实现单实例
            probe = QLocalSocket()
            probe.connectToServer(self.ipc_name)
            if probe.waitForConnected(200):
                probe.disconnectFromServer()
                self._acquired = False
                return False

        self._acquired = True
        self._start_ipc_server()
        return True

    def _start_ipc_server(self):
        try:
            QLocalServer.removeServer(self.ipc_name)
            srv = QLocalServer()
            if srv.listen(self.ipc_name):
                srv.newConnection.connect(self._handle_ipc_connection)
                self._server = srv
            else:
                log.warning("单实例 IPC 监听失败: %s", srv.errorString())
        except Exception as exc:
            log_swallowed("single_instance.listen", exc)

    def _handle_ipc_connection(self):
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            if sock is None:
                continue
            try:
                sock.waitForReadyRead(200)
                msg = bytes(sock.readAll()).decode("utf-8", errors="ignore").strip()
                sock.disconnectFromServer()
                sock.deleteLater()
                if not msg or "ACTIVATE" in msg.upper():
                    if callable(self._on_activate):
                        self._on_activate()
            except Exception as exc:
                log_swallowed("single_instance.handle_conn", exc)

    def notify_existing(self, timeout_ms: int = 400) -> bool:
        """通知已运行的真白实例回到前台。"""
        try:
            sock = QLocalSocket()
            sock.connectToServer(self.ipc_name)
            if not sock.waitForConnected(timeout_ms):
                return False
            sock.write(b"ACTIVATE\n")
            sock.flush()
            sock.waitForBytesWritten(timeout_ms)
            sock.disconnectFromServer()
            return True
        except Exception as exc:
            log_swallowed("single_instance.notify", exc)
            return False

    def release(self):
        if self._server is not None:
            try:
                self._server.close()
                QLocalServer.removeServer(self.ipc_name)
            except Exception:
                pass
            self._server = None

        if sys.platform == "win32" and self._mutex_handle:
            try:
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.CloseHandle.argtypes = [wt.HANDLE]
                kernel32.CloseHandle.restype = wt.BOOL
                kernel32.CloseHandle(wt.HANDLE(self._mutex_handle))
            except Exception:
                pass
            self._mutex_handle = None
        self._acquired = False
