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

from .. import RUNTIME_COMPAT
from ..core.updater import (
    ReleaseInfo,
    apply_patch_archive,
    download_release_asset,
    launch_installer_and_upgrade,
    relaunch_current_app,
)
from .icons import refresh_icons, set_icon
from .styles import set_tone


def _format_size(n_bytes: int) -> str:
    if n_bytes <= 0:
        return "未知大小"
    if n_bytes < 1024 * 1024:
        return f"{max(1, round(n_bytes / 1024))} KB"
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
        self._active_is_patch = False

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

        title_row = QHBoxLayout()
        title = QLabel(f"检测到新版本：<b>v{self._release.version}</b>")
        title.setStyleSheet("font-size: 15px;")
        set_tone(title, "info")
        lbl_current = QLabel(f"（当前版本 v{self._current_version}）")
        lbl_current.setStyleSheet("font-size: 15px;")
        set_tone(lbl_current, "muted")
        title_row.addWidget(title)
        title_row.addWidget(lbl_current, 1)
        layout.addLayout(title_row)

        meta_parts = []
        if self._release.published_at:
            meta_parts.append(f"发布时间：{self._release.published_at[:10]}")
        if self._release.patch_name:
            meta_parts.append(
                f"增量补丁：{self._release.patch_name}（{_format_size(self._release.patch_size)}）"
            )
        if self._release.installer_name:
            meta_parts.append(
                f"全量安装包：{self._release.installer_name}（{_format_size(self._release.installer_size)}）"
            )
        elif not self._release.patch_name:
            meta_parts.append("该版本未附带更新文件，请前往 GitHub 页面手动下载")
        lbl_meta = QLabel("  ·  ".join(meta_parts))
        set_tone(lbl_meta, "muted")
        lbl_meta.setStyleSheet("font-size: 12px;")
        lbl_meta.setWordWrap(True)
        layout.addWidget(lbl_meta)

        lbl_notes = QLabel("更新日志：")
        lbl_notes.setStyleSheet("font-weight: 600;")
        layout.addWidget(lbl_notes)

        self.notes_box = QPlainTextEdit()
        self.notes_box.setReadOnly(True)
        self.notes_box.setPlainText(self._release.body or "（此版本未填写详细更新说明）")
        layout.addWidget(self.notes_box, 1)

        self.chk_use_patch = QCheckBox(
            f"使用增量极速更新（仅 {_format_size(self._release.patch_size)}，秒级完成；不勾选则下载全量安装包）"
        )
        set_icon(self.chk_use_patch, "bolt")
        self.chk_use_patch.setVisible(bool(self._release.patch_url))
        self.chk_use_patch.setChecked(bool(self._release.patch_url))
        self.chk_use_patch.toggled.connect(self._sync_mode_ui)
        layout.addWidget(self.chk_use_patch)

        self.chk_silent = QCheckBox("静默覆盖安装并自动重启（保持你已选择的安装目录与个人配置）")
        self.chk_silent.setChecked(True)
        layout.addWidget(self.chk_silent)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setVisible(False)
        layout.addWidget(self.progress)

        self.lbl_status = QLabel("")
        set_tone(self.lbl_status, "info")
        self.lbl_status.setVisible(False)
        layout.addWidget(self.lbl_status)

        btn_row = QHBoxLayout()
        self.btn_skip = QPushButton("跳过此版本")
        self.btn_skip.clicked.connect(self._skip_this_version)
        self.btn_open_web = QPushButton("打开发布页")
        self.btn_open_web.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(self._release.html_url))
        )
        self.btn_local_pkg = QPushButton("本地安装包/补丁")
        set_icon(self.btn_local_pkg, "folder")
        self.btn_local_pkg.setToolTip("支持选择群里收到的增量补丁 (.zip) 或全量安装包 (.exe)")
        self.btn_local_pkg.clicked.connect(self._upgrade_from_local_installer)
        self.btn_later = QPushButton("稍后提醒")
        self.btn_later.clicked.connect(self._on_cancel_or_close)
        self.btn_update = QPushButton("增量极速更新" if self._release.patch_url else "立即下载并更新")
        self.btn_update.setProperty("accent", "primary")
        self.btn_update.setEnabled(bool(self._release.patch_url or self._release.installer_url))
        self.btn_update.clicked.connect(self._start_download)

        btn_row.addWidget(self.btn_skip)
        btn_row.addWidget(self.btn_open_web)
        btn_row.addWidget(self.btn_local_pkg)
        btn_row.addStretch()
        btn_row.addWidget(self.btn_later)
        btn_row.addWidget(self.btn_update)
        layout.addLayout(btn_row)
        self._sync_mode_ui()
        refresh_icons(self)

    def _use_patch_mode(self) -> bool:
        return bool(
            self._release.patch_url
            and (self.chk_use_patch.isChecked() or not self._release.installer_url)
        )

    def _sync_mode_ui(self) -> None:
        use_patch = self._use_patch_mode()
        self.chk_silent.setVisible(
            not use_patch
            and bool(self._release.installer_url and self._release.installer_name.lower().endswith(".exe"))
        )
        if not self._downloading:
            self.btn_update.setText("增量极速更新" if use_patch else "立即下载并更新")
            set_icon(self.btn_update, "bolt" if use_patch else "download")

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
        use_patch = self._use_patch_mode()
        url = self._release.patch_url if use_patch else self._release.installer_url
        if not url or self._downloading:
            return
        self._active_is_patch = use_patch
        self._downloading = True
        self._cancel_event.clear()
        self.btn_update.setEnabled(False)
        self.btn_skip.setEnabled(False)
        self.chk_use_patch.setEnabled(False)
        self.btn_later.setText("取消下载")
        self.progress.setVisible(True)
        self.progress.setValue(0)
        self.lbl_status.setVisible(True)
        set_tone(self.lbl_status, "info")
        self.lbl_status.setText(
            "正在下载增量补丁包..." if use_patch else "正在连接 GitHub 下载新版本安装包（支持断点续传）..."
        )

        fname = (
            (self._release.patch_name or f"EVE-Sentinel-Patch-v{self._release.version}.zip")
            if use_patch
            else (self._release.installer_name or f"EVE-Sentinel-Setup-v{self._release.version}.exe")
        )
        expected_sz = self._release.patch_size if use_patch else self._release.installer_size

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
        set_tone(self.lbl_status, "warning")
        self.lbl_status.setText(msg)

    def _upgrade_from_local_installer(self) -> None:
        if self._downloading:
            return
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "选择本地增量补丁 (.zip) 或安装包 (.exe)",
            "",
            "更新包 (*.exe *.zip);;增量补丁包 (*.zip);;安装程序 (*.exe)",
        )
        if not chosen:
            return
        p = Path(chosen)
        if p.suffix.lower() == ".zip":
            self._apply_patch_and_restart(p)
        else:
            self._launch_and_close(p)

    def _apply_patch_and_restart(self, patch_zip: Path) -> None:
        res = apply_patch_archive(patch_zip, expected_runtime_compat=RUNTIME_COMPAT)
        if res.needs_full_installer and self._release.installer_url:
            self.lbl_status.setVisible(True)
            set_tone(self.lbl_status, "warning")
            self.lbl_status.setText(f"{res.message}，正在自动切换下载全量安装包...")
            self.chk_use_patch.setChecked(False)
            self.chk_use_patch.setEnabled(False)
            self._start_download()
            return
        if not res.ok:
            QMessageBox.warning(self, "应用增量补丁失败", res.message)
            return
        self.lbl_status.setVisible(True)
        set_tone(self.lbl_status, "success")
        self.lbl_status.setText("增量补丁部署完成，正在无缝重启...")
        relaunch_current_app()
        self.accept()
        if self._on_request_app_quit:
            self._on_request_app_quit()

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
        set_tone(self.lbl_status, "info")
        if total > 0:
            pct = max(0, min(100, int(downloaded * 100 / total)))
            self.progress.setRange(0, 100)
            self.progress.setValue(pct)
            self.lbl_status.setText(
                f"正在下载：{_format_size(downloaded)} / {_format_size(total)} ({pct}%)"
            )
        else:
            self.progress.setRange(0, 0)
            self.lbl_status.setText(f"正在下载：{_format_size(downloaded)} ...")

    def _on_download_done_ui(self, ok: bool, payload: str) -> None:
        was_patch = self._active_is_patch
        self._downloading = False
        self._active_is_patch = False
        self.chk_use_patch.setEnabled(True)
        if not ok:
            self.btn_update.setEnabled(True)
            self.btn_update.setText("重试（断点续传）")
            self.btn_skip.setEnabled(True)
            self.btn_later.setText("稍后提醒")
            self.progress.setRange(0, 100)
            set_tone(self.lbl_status, "danger")
            self.lbl_status.setText(f"下载中断（已保留已下进度，可直接点重试续传）：{payload}")
            return

        pkg_path = Path(payload)
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        set_tone(self.lbl_status, "success")
        if was_patch or pkg_path.suffix.lower() == ".zip":
            self.lbl_status.setText("增量补丁下载完成，正在校验 SHA-256 并部署...")
            self._apply_patch_and_restart(pkg_path)
        else:
            self.lbl_status.setText("下载完成，正在启动安装程序更新...")
            self._launch_and_close(pkg_path)
