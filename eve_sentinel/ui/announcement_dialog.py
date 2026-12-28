"""Announcement & GitHub Release changelog board dialog."""

from __future__ import annotations

import os
import threading
from typing import Callable, Optional

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..core.updater import (
    AnnouncementFeed,
    ReleaseInfo,
    fetch_announcement_feed,
    is_newer_version,
    normalize_version,
)
from .icons import IconLabel, refresh_icons, set_icon, set_item_icon
from .styles import set_tone


class AnnouncementDialog(QDialog):
    """Displays pinned GitHub announcements and all historical GitHub Releases changelogs."""

    feed_loaded = Signal(object)  # AnnouncementFeed

    def __init__(
        self,
        repo: str,
        current_version: str,
        initial_feed: Optional[AnnouncementFeed] = None,
        on_feed_updated: Optional[Callable[[AnnouncementFeed], None]] = None,
        on_request_upgrade: Optional[Callable[[ReleaseInfo], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._repo = (repo or "Aliww2468/eve-sentinel").strip()
        self._current_version = normalize_version(current_version)
        self._feed: Optional[AnnouncementFeed] = initial_feed
        self._on_feed_updated = on_feed_updated
        self._on_request_upgrade = on_request_upgrade
        self._fetching = False
        self._selected_release: Optional[ReleaseInfo] = None

        self.setWindowTitle("EVE-Sentinel · 更新公告栏")
        self.resize(860, 580)
        self.setMinimumSize(680, 440)
        self._build_ui()
        self.feed_loaded.connect(self._apply_feed)

        if initial_feed is not None:
            self._apply_feed(initial_feed)
        elif os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            self.refresh_from_github()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        # Header bar
        top = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        lbl_title = IconLabel("megaphone", "更新公告与历史版本日志")
        lbl_title.setStyleSheet("font-size: 16px; font-weight: 700;")
        self.lbl_status = QLabel(f"数据源：GitHub ({self._repo}) · 当前版本 v{self._current_version}")
        set_tone(self.lbl_status, "muted")
        title_box.addWidget(lbl_title)
        title_box.addWidget(self.lbl_status)
        top.addLayout(title_box, 1)

        self.btn_refresh = QPushButton("从 GitHub 刷新")
        set_icon(self.btn_refresh, "refresh")
        self.btn_refresh.setProperty("accent", "primary")
        self.btn_refresh.clicked.connect(self.refresh_from_github)
        btn_open_gh = QPushButton("GitHub Releases 页面")
        btn_open_gh.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(f"https://github.com/{self._repo}/releases"))
        )
        top.addWidget(self.btn_refresh)
        top.addWidget(btn_open_gh)
        root.addLayout(top)

        # Main split: left timeline list + right Markdown viewer
        splitter = QSplitter(Qt.Orientation.Horizontal)

        left_box = QGroupBox("公告与版本时间线")
        left_box.setMinimumWidth(240)
        ll = QVBoxLayout(left_box)
        self.entry_list = QListWidget()
        self.entry_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.entry_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.entry_list.currentRowChanged.connect(self._on_entry_selected)
        ll.addWidget(self.entry_list)
        splitter.addWidget(left_box)

        right_box = QGroupBox("详细内容")
        rl = QVBoxLayout(right_box)
        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(True)
        self.browser.setStyleSheet("border: none; background: transparent; padding: 4px;")
        rl.addWidget(self.browser, 1)
        splitter.addWidget(right_box)

        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 7)
        splitter.setSizes([260, 570])
        root.addWidget(splitter, 1)

        # Footer action bar
        bottom = QHBoxLayout()
        self.lbl_item_meta = QLabel("")
        set_tone(self.lbl_item_meta, "muted")
        bottom.addWidget(self.lbl_item_meta, 1)

        self.btn_upgrade = QPushButton("下载并更新到此版本")
        set_icon(self.btn_upgrade, "download")
        self.btn_upgrade.setProperty("accent", "primary")
        self.btn_upgrade.setVisible(False)
        self.btn_upgrade.clicked.connect(self._trigger_upgrade)
        bottom.addWidget(self.btn_upgrade)

        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.accept)
        bottom.addWidget(btn_close)
        root.addLayout(bottom)
        refresh_icons(self)

    def refresh_from_github(self) -> None:
        if self._fetching:
            return
        self._fetching = True
        self.btn_refresh.setEnabled(False)
        self.btn_refresh.setText("正在拉取 GitHub...")
        self.lbl_status.setText(f"正在从 GitHub ({self._repo}) 同步最新公告与发布记录...")

        def _worker() -> None:
            feed = fetch_announcement_feed(self._repo)
            self.feed_loaded.emit(feed)

        threading.Thread(target=_worker, name="EVE-AnnouncementFetch", daemon=True).start()

    def _apply_feed(self, feed: AnnouncementFeed) -> None:
        self._fetching = False
        self.btn_refresh.setEnabled(True)
        self.btn_refresh.setText("从 GitHub 刷新")
        self._feed = feed
        self.lbl_status.setText(
            f"数据源：GitHub ({feed.repo}) · 当前 v{self._current_version} · {feed.message}"
        )
        if self._on_feed_updated is not None:
            self._on_feed_updated(feed)

        self.entry_list.blockSignals(True)
        self.entry_list.clear()

        if feed.pinned_markdown.strip():
            item = QListWidgetItem("置顶公告 & 更新总览")
            set_item_icon(item, "pin", "info")
            item.setData(Qt.ItemDataRole.UserRole, ("pinned", None))
            self.entry_list.addItem(item)

        for idx, rel in enumerate(feed.releases):
            date_txt = rel.published_at[:10] if rel.published_at else ""
            is_cur = normalize_version(rel.version) == self._current_version
            is_new = is_newer_version(rel.version, self._current_version)
            if idx == 0 and is_new:
                badge, icon, tone = "新版", "star", "success"
            elif is_cur:
                badge, icon, tone = "当前", "check-circle", "info"
            elif idx == 0:
                badge, icon, tone = "最新", "star", "info"
            else:
                badge, icon, tone = "历史", "clock", "muted"
            label = f"{badge}  v{rel.version}" + (f"  ({date_txt})" if date_txt else "")
            item = QListWidgetItem(label)
            set_item_icon(item, icon, tone)
            item.setData(Qt.ItemDataRole.UserRole, ("release", rel))
            self.entry_list.addItem(item)

        self.entry_list.blockSignals(False)

        if self.entry_list.count() > 0:
            self.entry_list.setCurrentRow(0)
            self._on_entry_selected(0)
        else:
            self._selected_release = None
            self.btn_upgrade.setVisible(False)
            self.browser.setMarkdown(
                "### 暂无可显示的公告或版本日志\n\n"
                "请检查网络连接后点击右上角 **「从 GitHub 刷新」**，或在 GitHub 仓库发布 Release / 添加 `ANNOUNCEMENTS.md`。"
            )

    def _on_entry_selected(self, row: int) -> None:
        if row < 0 or self._feed is None:
            return
        item = self.entry_list.item(row)
        if item is None:
            return
        kind, payload = item.data(Qt.ItemDataRole.UserRole)
        if kind == "pinned":
            self._selected_release = None
            self.btn_upgrade.setVisible(False)
            self.lbl_item_meta.setText(f"来源：GitHub 仓库 ANNOUNCEMENTS.md（{self._feed.repo}）")
            self.browser.setMarkdown(self._feed.pinned_markdown)
            return

        rel: ReleaseInfo = payload
        self._selected_release = rel
        date_txt = rel.published_at.replace("T", " ").replace("Z", " UTC") if rel.published_at else "未知"
        body = rel.body or "该版本未填写详细更新说明。"
        md = f"## {rel.name or rel.tag_name}\n\n"
        md += f"**版本标签**：`{rel.tag_name}`　｜　**发布时间**：{date_txt}　｜　[在 GitHub 查看]({rel.html_url})\n\n---\n\n"
        md += body
        self.browser.setMarkdown(md)

        newer = is_newer_version(rel.version, self._current_version)
        self.btn_upgrade.setVisible(newer and self._on_request_upgrade is not None)
        if newer:
            self.lbl_item_meta.setText(f"发现比当前 v{self._current_version} 更新的版本：v{rel.version}")
        elif normalize_version(rel.version) == self._current_version:
            self.lbl_item_meta.setText(f"你当前正在运行此版本（v{rel.version}）")
        else:
            self.lbl_item_meta.setText(f"历史归档版本（v{rel.version}）")

    def _trigger_upgrade(self) -> None:
        if self._selected_release is not None and self._on_request_upgrade is not None:
            rel = self._selected_release
            self.accept()
            self._on_request_upgrade(rel)
