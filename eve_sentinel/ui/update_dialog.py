"""PySide6 update notification & in-app downloader dialog."""

from __future__ import annotations

from pathlib import Path
import threading
from typing import Callable, Optional

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.updater import ReleaseInfo, download_release_asset, launch_installer_and_upgrade


def _format_mb(n_bytes: int) -> str:
    if n_bytes <= 0:
        return "未知大小"
    return f"{n_bytes / (1024 * 1024):.1f} MB"


class UpdateDialog(QDialog):
    """Presents new GitHub Release notes and runs one-click background download + upgrade."""

    progress_changed = Signal(int, int)       # downloaded_bytes, total_bytes
    status_changed = Signal(str)             # transient resume/retry status text
    download_finished = Signal(bool, str)    # ok, path_or_error

    def __init__(
        self,
        current_version: str,
        release: ReleaseInfo,
        on_skip_version: Optional[Callable[[str], None]] = None,
        on_request_app_quit: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._current_version = current_version
        self._release = release
        self._on_skip_version = on_skip_version
        self._on_request_app_quit = on_request_app_quit
        self._cancel_event = threading.Event()
        self._downloading = False

        self.setWindowTitle(f"发现新版本 v{release.version} · EVE-Sentinel")
        self.resize(560, 420)
        self.setModal(True)

        self.progress_changed.connect(self._on_progress_ui)
        self.status_changed.connect(self._on_status_ui)
        self.download_finished.connect(self._on_download_done_ui)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        title = QLabel(
            f"检测到新版本：<b>v{self._release.version}</b>"
            f"  <span style='color:#94a3b8;'>（当前版本 v{self._current_version}）</span>"
        )
        title.setStyleSheet("font-size: 15px; color: #7dd3fc;")
        layout.addWidget(title)

        meta_parts = []
        if self._release.published_at:
            meta_parts.append(f"发布时间：{self._release.published_at[:10]}")
        if self._release.installer_name:
            meta_parts.append(
                f"安装包：{self._release.installer_name}（{_format_mb(self._release.installer_size)}）"
            )
        else:
            meta_parts.append("该版本未附带 EXE 安装包，请前往 GitHub 页面手动下载")
        lbl_meta = QLabel("  ·  ".join(meta_parts))
        lbl_meta.setStyleSheet("color: #94a3b8; font-size: 12px;")
        lbl_meta.setWordWrap(True)
        layout.addWidget(lbl_meta)

        lbl_notes = QLabel("更新日志：")
        lbl_notes.setStyleSheet("font-weight: 600; color: #cbd5e1;")
        layout.addWidget(lbl_notes)

        self.notes_box = QPlainTextEdit()
        self.notes_box.setReadOnly(True)
        self.notes_box.setPlainText(self._release.body or "（此版本未填写详细更新说明）")
        layout.addWidget(self.notes_box, 1)

        self.chk_silent = QCheckBox("静默覆盖安装并自动重启（保持你已选择的安装目录与个人配置）")
        self.chk_silent.setChecked(True)
        self.chk_silent.setVisible(
            bool(self._release.installer_url and self._release.installer_name.lower().endswith(".exe"))
        )
        layout.addWidget(self.chk_silent)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setVisible(False)
        layout.addWidget(self.progress)

        self.lbl_status = QLabel("")
        self.lbl_status.setStyleSheet("color: #38bdf8;")
        self.lbl_status.setVisible(False)
        layout.addWidget(self.lbl_status)

        btn_row = QHBoxLayout()
        self.btn_skip = QPushButton("跳过此版本")
        self.btn_skip.clicked.connect(self._skip_this_version)
        self.btn_open_web = QPushButton("打开发布页")
        self.btn_open_web.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(self._release.html_url))
        )
        self.btn_local_pkg = QPushButton("📂 本地安装包")
        self.btn_local_pkg.setToolTip("若已从群里收到 EVE-Sentinel-Setup-*.exe，可直接选择一键覆盖升级")
        self.btn_local_pkg.clicked.connect(self._upgrade_from_local_installer)
        self.btn_later = QPushButton("稍后提醒")
        self.btn_later.clicked.connect(self._on_cancel_or_close)
        self.btn_update = QPushButton("立即下载并更新")
        self.btn_update.setProperty("accent", "primary")
        self.btn_update.setEnabled(bool(self._release.installer_url))
        self.btn_update.clicked.connect(self._start_download)

        btn_row.addWidget(self.btn_skip)
        btn_row.addWidget(self.btn_open_web)
        btn_row.addWidget(self.btn_local_pkg)
        btn_row.addStretch()
        btn_row.addWidget(self.btn_later)
        btn_row.addWidget(self.btn_update)
        layout.addLayout(btn_row)

    def _skip_this_version(self) -> None:
        if self._on_skip_version:
            self._on_skip_version(self._release.version)
        self.reject()

    def _on_cancel_or_close(self) -> None:
        if self._downloading:
            self._cancel_event.set()
            self.lbl_status.setText("正在取消下载...")
            return
        self.reject()

    def _start_download(self) -> None:
        if not self._release.installer_url or self._downloading:
            return
        self._downloading = True
        self._cancel_event.clear()
        self.btn_update.setEnabled(False)
        self.btn_skip.setEnabled(False)
        self.btn_later.setText("取消下载")
        self.progress.setVisible(True)
        self.progress.setValue(0)
        self.lbl_status.setVisible(True)
        self.lbl_status.setStyleSheet("color: #38bdf8;")
        self.lbl_status.setText("正在连接 GitHub 下载新版本安装包（支持断点续传）...")

        url = self._release.installer_url
        fname = self._release.installer_name or f"EVE-Sentinel-Setup-v{self._release.version}.exe"
        expected_sz = self._release.installer_size

        def _worker() -> None:
            try:
                path = download_release_asset(
                    url=url,
                    filename=fname,
                    on_progress=lambda dl, tot: self.progress_changed.emit(dl, tot),
                    cancel_event=self._cancel_event,
                    expected_size=expected_sz,
                    on_status=lambda msg: self.status_changed.emit(msg),
                )
                self.download_finished.emit(True, str(path))
            except Exception as exc:
                self.download_finished.emit(False, str(exc))

        threading.Thread(target=_worker, name="EVE-UpdateDownloader", daemon=True).start()

    def _on_status_ui(self, msg: str) -> None:
        self.lbl_status.setStyleSheet("color: #fbbf24;")
        self.lbl_status.setText(msg)

    def _upgrade_from_local_installer(self) -> None:
        if self._downloading:
            return
        chosen, _ = QFileDialog.getOpenFileName(
            self, "选择本地 EVE-Sentinel 安装包", "", "安装程序 (*.exe)"
        )
        if not chosen:
            return
        self._launch_and_close(Path(chosen))

    def _launch_and_close(self, installer_path: Path) -> None:
        try:
            launch_installer_and_upgrade(installer_path, silent=self.chk_silent.isChecked())
        except Exception as exc:
            QMessageBox.warning(self, "启动安装程序失败", f"无法启动安装包：\n{exc}")
            self.btn_update.setEnabled(True)
            self.btn_later.setText("关闭")
            return

        self.accept()
        if installer_path.suffix.lower() == ".exe" and self._on_request_app_quit:
            self._on_request_app_quit()

    def _on_progress_ui(self, downloaded: int, total: int) -> None:
        self.lbl_status.setStyleSheet("color: #38bdf8;")
        if total > 0:
            pct = max(0, min(100, int(downloaded * 100 / total)))
            self.progress.setRange(0, 100)
            self.progress.setValue(pct)
            self.lbl_status.setText(
                f"正在下载：{_format_mb(downloaded)} / {_format_mb(total)} ({pct}%)"
            )
        else:
            self.progress.setRange(0, 0)
            self.lbl_status.setText(f"正在下载：{_format_mb(downloaded)} ...")

    def _on_download_done_ui(self, ok: bool, payload: str) -> None:
        self._downloading = False
        if not ok:
            self.btn_update.setEnabled(True)
            self.btn_update.setText("重试（断点续传）")
            self.btn_skip.setEnabled(True)
            self.btn_later.setText("稍后提醒")
            self.progress.setRange(0, 100)
            self.lbl_status.setStyleSheet("color: #f87171;")
            self.lbl_status.setText(f"下载中断（已保留已下进度，可直接点重试续传）：{payload}")
            return

        installer_path = Path(payload)
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        self.lbl_status.setStyleSheet("color: #4ade80;")
        self.lbl_status.setText("下载完成，正在启动安装程序更新...")
        self._launch_and_close(installer_path)
