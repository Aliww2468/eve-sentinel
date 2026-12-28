"""Mod Center tab: discover, toggle, hot-reload, import, configure and debug external Mods."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ..core.controller import SentinelController
from ..models import RectRegion
from ..mods.manager import ModRecord
from ..mods.sdk import SettingField
from .region_selector import RegionSelectorOverlay
from .icons import set_item_icon
from .styles import set_tone


class ModsTab(QWidget):
    """Interactive Mod manager with declarative auto-forms, custom Qt panels & live debug logs."""

    def __init__(
        self,
        controller: SentinelController,
        hide_parent_window: Optional[Callable[[], None]] = None,
        show_parent_window: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._controller = controller
        self._hide_parent = hide_parent_window
        self._show_parent = show_parent_window
        self._current_mod_id: Optional[str] = None
        self._field_editors: dict[str, tuple[SettingField, Any]] = {}
        self._picker: Optional[RegionSelectorOverlay] = None

        self._build_ui()
        self._controller.mods_changed.connect(self.refresh_list)
        self._controller.mod_log_appended.connect(self._on_mod_log_appended)
        self.refresh_list()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(8)
        btn_refresh = QPushButton("刷新 / 扫描目录")
        btn_refresh.clicked.connect(self._on_scan_clicked)
        btn_open_dir = QPushButton("打开 mods/ 目录")
        btn_open_dir.clicked.connect(self._open_mods_dir)
        btn_import = QPushButton("导入 .zip Mod 包")
        btn_import.setProperty("accent", "primary")
        btn_import.clicked.connect(self._import_zip_mod)
        btn_new = QPushButton("+ 新建 Mod 模板")
        btn_new.clicked.connect(self._create_template_mod)
        top.addWidget(btn_refresh)
        top.addWidget(btn_open_dir)
        top.addWidget(btn_import)
        top.addWidget(btn_new)
        top.addStretch()

        self.lbl_dir_hint = QLabel(f"扩展目录：{self._controller.mod_manager.mods_dir}")
        set_tone(self.lbl_dir_hint, "muted")
        top.addWidget(self.lbl_dir_hint)
        root.addLayout(top)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        # Left: discovered mods list
        left = QGroupBox("已发现的 Mod（放入 mods/ 目录即可被识别）")
        left.setMinimumWidth(300)
        ll = QVBoxLayout(left)
        self.mod_list = QListWidget()
        self.mod_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.mod_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.mod_list.currentRowChanged.connect(self._on_mod_selected)
        ll.addWidget(self.mod_list)
        splitter.addWidget(left)

        # Right: details + settings + logs
        right_widget = QWidget()
        rl = QVBoxLayout(right_widget)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(10)

        info_box = QGroupBox("Mod 信息与控制")
        il = QVBoxLayout(info_box)
        hdr = QHBoxLayout()
        self.lbl_mod_title = QLabel("请从左侧选择一个 Mod")
        self.lbl_mod_title.setStyleSheet("font-weight: 700; font-size: 15px;")
        self.chk_mod_enabled = QCheckBox("启用此 Mod")
        self.chk_mod_enabled.toggled.connect(self._on_toggle_enabled)
        self.btn_reload_mod = QPushButton("热重载")
        self.btn_reload_mod.clicked.connect(self._on_reload_current)
        hdr.addWidget(self.lbl_mod_title, 1)
        hdr.addWidget(self.chk_mod_enabled)
        hdr.addWidget(self.btn_reload_mod)
        il.addLayout(hdr)

        self.lbl_mod_meta = QLabel("")
        set_tone(self.lbl_mod_meta, "muted")
        self.lbl_mod_meta.setWordWrap(True)
        il.addWidget(self.lbl_mod_meta)

        self.lbl_mod_error = QLabel("")
        set_tone(self.lbl_mod_error, "danger")
        self.lbl_mod_error.setWordWrap(True)
        self.lbl_mod_error.setVisible(False)
        il.addWidget(self.lbl_mod_error)
        rl.addWidget(info_box)

        self.settings_box = QGroupBox("Mod 自定义配置")
        s_outer = QVBoxLayout(self.settings_box)
        self.settings_scroll = QScrollArea()
        self.settings_scroll.setWidgetResizable(True)
        self.settings_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.settings_container = QWidget()
        self.settings_scroll.setWidget(self.settings_container)
        s_outer.addWidget(self.settings_scroll, 1)

        s_btn_row = QHBoxLayout()
        self.btn_save_mod_cfg = QPushButton("保存此 Mod 配置")
        self.btn_save_mod_cfg.setProperty("accent", "primary")
        self.btn_save_mod_cfg.clicked.connect(self._save_current_settings)
        s_btn_row.addStretch()
        s_btn_row.addWidget(self.btn_save_mod_cfg)
        s_outer.addLayout(s_btn_row)
        rl.addWidget(self.settings_box, 3)

        log_box = QGroupBox("Mod 运行日志（异常自动隔离，不影响主程序）")
        log_l = QVBoxLayout(log_box)
        self.txt_mod_logs = QPlainTextEdit()
        self.txt_mod_logs.setReadOnly(True)
        self.txt_mod_logs.setMaximumBlockCount(300)
        self.txt_mod_logs.setMinimumHeight(110)
        log_l.addWidget(self.txt_mod_logs)
        rl.addWidget(log_box, 2)

        splitter.addWidget(right_widget)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 7)
        splitter.setSizes([360, 860])
        root.addWidget(splitter, 1)


    def _on_scan_clicked(self) -> None:
        self._controller.mod_manager.discover_mods()
        self.refresh_list()
        self._controller.status_message.emit(
            f"已扫描 mods/ 目录，发现 {len(self._controller.mod_manager.list_mods())} 个 Mod"
        )

    def _open_mods_dir(self) -> None:
        d = self._controller.mod_manager.mods_dir
        d.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

    def _import_zip_mod(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self, "选择 Mod 压缩包 (.zip)", "", "Mod 压缩包 (*.zip)"
        )
        if not chosen:
            return
        ok, msg = self._controller.mod_manager.import_zip(Path(chosen))
        self.refresh_list()
        if ok:
            QMessageBox.information(self, "导入 Mod 成功", f"{msg}\n在左侧勾选「启用此 Mod」即可生效。")
        else:
            QMessageBox.warning(self, "导入 Mod 失败", msg)

    def _create_template_mod(self) -> None:
        mod_id, ok = QInputDialog.getText(
            self, "新建 Mod 模板", "请输入英文 Mod ID（如 dscan_alert / abyss_timer）："
        )
        if not ok or not mod_id.strip():
            return
        name, ok2 = QInputDialog.getText(
            self, "新建 Mod 模板", "请输入 Mod 显示名称（如 定扫预警器）：", text=mod_id.strip()
        )
        if not ok2:
            return
        success, result = self._controller.mod_manager.create_mod_template(
            mod_id.strip(), name.strip() or mod_id.strip()
        )
        self.refresh_list()
        if success:
            QMessageBox.information(
                self,
                "Mod 模板已创建",
                f"已生成脚手架目录：\n{result}\n\n编辑其中的 main.py 后，在右侧点「启用此 Mod」或「热重载」即可运行！",
            )
        else:
            QMessageBox.warning(self, "创建失败", str(result))

    def refresh_list(self) -> None:
        prev_id = self._current_mod_id
        mods = self._controller.mod_manager.list_mods()
        self.mod_list.blockSignals(True)
        self.mod_list.clear()
        sel_row = -1
        for i, rec in enumerate(mods):
            mf = rec.manifest
            if rec.last_error and not rec.loaded:
                badge, icon, tone = "错误", "alert", "danger"
            elif rec.loaded:
                badge, icon, tone = "运行中", "check-circle", "success"
            else:
                badge, icon, tone = "未启用", "ring", "muted"
            kind = "单文件" if mf.is_single_file else "插件包"
            item = QListWidgetItem(f"{badge}  {mf.name}  v{mf.version}  [{kind}]")
            set_item_icon(item, icon, tone)
            item.setData(Qt.ItemDataRole.UserRole, mf.id)
            self.mod_list.addItem(item)
            if mf.id == prev_id:
                sel_row = i
        self.mod_list.blockSignals(False)
        if mods:
            self.mod_list.setCurrentRow(sel_row if sel_row >= 0 else 0)
            self._render_mod_detail(self.mod_list.currentItem().data(Qt.ItemDataRole.UserRole))
        else:
            self._current_mod_id = None
            self.lbl_mod_title.setText("mods/ 目录中暂无 Mod")
            self.lbl_mod_meta.setText("点击上方「+ 新建 Mod 模板」或将朋友的 .py / Mod 文件夹放入 mods/ 目录即可。")
            self.chk_mod_enabled.setEnabled(False)
            self.btn_reload_mod.setEnabled(False)
            self.btn_save_mod_cfg.setEnabled(False)

    def _on_mod_selected(self, row: int) -> None:
        if row < 0:
            return
        item = self.mod_list.item(row)
        if item is not None:
            self._render_mod_detail(str(item.data(Qt.ItemDataRole.UserRole)))

    def _on_toggle_enabled(self, checked: bool) -> None:
        if not self._current_mod_id:
            return
        ok, msg = self._controller.set_mod_enabled(self._current_mod_id, checked)
        if not ok:
            QMessageBox.warning(self, "Mod 启用失败", msg)
        self._render_mod_detail(self._current_mod_id)

    def _on_reload_current(self) -> None:
        if not self._current_mod_id:
            return
        ok, msg = self._controller.mod_manager.reload_mod(self._current_mod_id)
        self._controller.status_message.emit(f"Mod [{self._current_mod_id}] {msg}")
        if not ok:
            QMessageBox.warning(self, "热重载失败", msg)
        self._render_mod_detail(self._current_mod_id)

    def _on_mod_log_appended(self, mod_id: str, line: str) -> None:
        if mod_id == self._current_mod_id:
            self.txt_mod_logs.appendPlainText(line)


    def _render_mod_detail(self, mod_id: str) -> None:
        self._current_mod_id = mod_id
        rec = self._controller.mod_manager.get_mod(mod_id)
        if rec is None:
            return
        mf = rec.manifest
        self.lbl_mod_title.setText(f"{mf.name}  (ID: {mf.id})")
        tags_txt = f"  ·  标签：{' / '.join(mf.tags)}" if mf.tags else ""
        self.lbl_mod_meta.setText(
            f"版本：v{mf.version}  ·  作者：{mf.author}  ·  路径：{mf.source_path}{tags_txt}\n{mf.description}"
        )
        self.chk_mod_enabled.setEnabled(True)
        self.btn_reload_mod.setEnabled(True)
        self.chk_mod_enabled.blockSignals(True)
        self.chk_mod_enabled.setChecked(rec.enabled)
        self.chk_mod_enabled.blockSignals(False)

        if rec.last_error:
            self.lbl_mod_error.setText(f"最近异常：\n{rec.last_error}")
            self.lbl_mod_error.setVisible(True)
        else:
            self.lbl_mod_error.setVisible(False)

        self.txt_mod_logs.setPlainText("\n".join(rec.logs))
        self._rebuild_settings_panel(rec)

    def _rebuild_settings_panel(self, rec: ModRecord) -> None:
        self._field_editors.clear()
        container = QWidget()

        # Priority 1: Mod supplies its own arbitrary QWidget for maximum freedom
        if rec.loaded and rec.instance is not None and rec.context is not None:
            custom_w = None
            try:
                custom_w = rec.instance.create_settings_widget(rec.context, container)
            except Exception as exc:
                self._controller.mod_manager.append_mod_log(
                    rec.manifest.id, f"[UI异常已隔离] create_settings_widget: {exc}"
                )
            if isinstance(custom_w, QWidget):
                box = QVBoxLayout(container)
                box.setContentsMargins(6, 6, 6, 6)
                box.addWidget(custom_w)
                self.settings_scroll.setWidget(container)
                self.btn_save_mod_cfg.setVisible(False)
                return

        # Priority 2: Auto-generated declarative form from SETTINGS_SCHEMA
        form = QFormLayout(container)
        form.setContentsMargins(8, 8, 8, 8)
        form.setSpacing(8)
        schema = rec.settings_schema
        if not schema:
            hint = QLabel(
                "此 Mod 尚未启用，或未声明 SETTINGS_SCHEMA 配置项。"
                if not rec.loaded
                else "此 Mod 无额外配置项，启用后即可直接运行。"
            )
            set_tone(hint, "muted")
            form.addRow(hint)
            self.settings_scroll.setWidget(container)
            self.btn_save_mod_cfg.setVisible(False)
            return

        values = self._controller.mod_manager.get_mod_settings(rec.manifest.id)
        for fld in schema:
            val = values.get(fld.key, fld.default)
            editor = self._create_field_editor(fld, val)
            if fld.description:
                editor.setToolTip(fld.description)
            form.addRow(f"{fld.label}：", editor)

        self.settings_scroll.setWidget(container)
        self.btn_save_mod_cfg.setVisible(True)
        self.btn_save_mod_cfg.setEnabled(True)

    def _create_field_editor(self, fld: SettingField, val: Any) -> QWidget:
        ft = (fld.field_type or "str").lower()
        if ft == "bool":
            w = QCheckBox(fld.description or "开启")
            w.setChecked(bool(val))
            self._field_editors[fld.key] = (fld, w)
            return w
        if ft == "int":
            w = QSpinBox()
            w.setRange(int(fld.min_val), int(fld.max_val))
            if fld.suffix:
                w.setSuffix(fld.suffix)
            w.setValue(int(val if val is not None else fld.default))
            self._field_editors[fld.key] = (fld, w)
            return w
        if ft == "float":
            w = QDoubleSpinBox()
            w.setRange(float(fld.min_val), float(fld.max_val))
            w.setSingleStep(float(fld.step or 0.1))
            if fld.suffix:
                w.setSuffix(fld.suffix)
            w.setValue(float(val if val is not None else fld.default))
            self._field_editors[fld.key] = (fld, w)
            return w
        if ft == "select":
            w = QComboBox()
            for lbl, opt_v in fld.options:
                w.addItem(str(lbl), opt_v)
            idx = w.findData(val)
            if idx >= 0:
                w.setCurrentIndex(idx)
            self._field_editors[fld.key] = (fld, w)
            return w
        if ft == "text":
            w = QPlainTextEdit()
            w.setMaximumHeight(95)
            w.setPlainText(str(val or ""))
            self._field_editors[fld.key] = (fld, w)
            return w
        if ft == "rect":
            holder = QWidget()
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(0, 0, 0, 0)
            edit = QLineEdit()
            edit.setPlaceholderText("left,top,width,height（可点击右侧框选）")
            r = RectRegion.from_dict(val) if isinstance(val, dict) else None
            if r and r.is_valid():
                edit.setText(f"{r.left},{r.top},{r.width},{r.height}")
            btn = QPushButton("框选区域")
            btn.clicked.connect(lambda _=False, _e=edit, _l=fld.label: self._pick_rect_for(_e, _l))
            hl.addWidget(edit, 1)
            hl.addWidget(btn)
            self._field_editors[fld.key] = (fld, edit)
            return holder

        w = QLineEdit(str(val or ""))
        self._field_editors[fld.key] = (fld, w)
        return w

    def _pick_rect_for(self, target_edit: QLineEdit, label: str) -> None:
        if self._hide_parent:
            self._hide_parent()
        self._picker = RegionSelectorOverlay(f"拖动框选 Mod 监控区域：{label}（右键或 ESC 取消）")

        def _done(rect: Optional[RectRegion]) -> None:
            if rect and rect.is_valid():
                target_edit.setText(f"{rect.left},{rect.top},{rect.width},{rect.height}")
            if self._show_parent:
                self._show_parent()
            self._picker = None

        def _cancel() -> None:
            if self._show_parent:
                self._show_parent()
            self._picker = None

        self._picker.region_selected.connect(_done)
        self._picker.cancelled.connect(_cancel)
        self._picker.start_selection()

    def _save_current_settings(self) -> None:
        if not self._current_mod_id or not self._field_editors:
            return
        data: dict[str, Any] = {}
        for key, (fld, ed) in self._field_editors.items():
            ft = (fld.field_type or "str").lower()
            if ft == "bool":
                data[key] = ed.isChecked()
            elif ft == "int":
                data[key] = ed.value()
            elif ft == "float":
                data[key] = round(ed.value(), 4)
            elif ft == "select":
                data[key] = ed.currentData()
            elif ft == "text":
                data[key] = ed.toPlainText()
            elif ft == "rect":
                parts = [p.strip() for p in ed.text().split(",") if p.strip()]
                if len(parts) == 4 and all(p.lstrip("-").isdigit() for p in parts):
                    data[key] = {
                        "left": int(parts[0]),
                        "top": int(parts[1]),
                        "width": int(parts[2]),
                        "height": int(parts[3]),
                    }
                else:
                    data[key] = None
            else:
                data[key] = ed.text()
        self._controller.mod_manager.save_mod_settings(self._current_mod_id, data)
        self._controller.status_message.emit(f"Mod [{self._current_mod_id}] 配置已保存并生效")
