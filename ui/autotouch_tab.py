"""
autotouch_tab.py - Tab chạy AutoTouch script hàng loạt trên nhiều iPhone
Chỉ dùng HTTP API (port 8080) — không upload, không cần SSH.
Hỗ trợ file .ate (mã hóa) lẫn .lua.
"""
from __future__ import annotations

import os
import re
from typing import Dict, List, Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from PyQt6.QtGui import QColor, QFont

from core.device_manager import DeviceManager
from core.lan_scan_worker import AutoTouchWorker

AT_SCRIPTS_DIR = "/var/mobile/Library/AutoTouch/Scripts"

# Màu trạng thái
COLOR_CHECKED   = QColor("#a6e3a1")   # xanh lá
COLOR_UNCHECKED = QColor("#6c7086")   # xám
COLOR_OK        = QColor("#a6e3a1")
COLOR_ERR       = QColor("#f38ba8")
COLOR_WAIT      = QColor("#fab387")


def _natural_device_sort_key(device: dict) -> tuple:
    label = str(device.get("name") or device.get("ip") or "")
    natural = [
        (0, int(part)) if part.isdigit() else (1, part.casefold())
        for part in re.split(r"(\d+)", label)
        if part
    ]
    return (natural, str(device.get("ip", "")).casefold())


class AutoTouchTab(QWidget):
    """Tab điều khiển AutoTouch hàng loạt qua HTTP API."""

    def __init__(self, device_manager: DeviceManager) -> None:
        super().__init__()
        from core.http_server import VideoServerWorker as _VSW
        self.dm = device_manager
        self._worker: Optional[AutoTouchWorker] = None
        self._srv_worker: Optional[_VSW] = None
        self._progress_rows: Dict[str, int] = {}   # device_id → row trong status_table
        self._dev_rows: Dict[int, str] = {}         # row trong device_table → device_id
        self._build_ui()
        self.refresh_devices()
        self._load_script_settings()
        self.edit_script_name.textChanged.connect(self._save_script_settings)

    # ──────────────────────────────────────────────────────────────────
    # Build UI
    # ──────────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(12)

        # ════════════════════════════════════════
        # LEFT — Danh sách thiết bị
        # ════════════════════════════════════════
        left = QWidget()
        left.setFixedWidth(300)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(8)

        grp_dev = QGroupBox("📱 Chọn thiết bị")
        grp_dev_layout = QVBoxLayout(grp_dev)
        grp_dev_layout.setSpacing(6)

        # Nút chọn nhanh
        sel_row = QHBoxLayout()
        self.btn_sel_all  = QPushButton("✔ Chọn tất")
        self.btn_sel_none = QPushButton("✕ Bỏ chọn")
        self.btn_sel_all.setProperty("class", "secondary")
        self.btn_sel_none.setProperty("class", "secondary")
        sel_row.addWidget(self.btn_sel_all)
        sel_row.addWidget(self.btn_sel_none)

        # Hint
        lbl_hint = QLabel("Click vào dòng để chọn / bỏ chọn")
        lbl_hint.setProperty("class", "subtitle")
        lbl_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # Bảng thiết bị — click cả dòng để toggle
        self.device_table = QTableWidget()
        self.device_table.setColumnCount(2)
        self.device_table.setHorizontalHeaderLabels(["Tên thiết bị", "IP"])
        self.device_table.verticalHeader().setVisible(False)
        self.device_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.device_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.device_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.device_table.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.device_table.setAlternatingRowColors(True)

        hdr = self.device_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)

        lbl_thr = QLabel("Luồng song song:")
        self.spin_workers = QSpinBox()
        self.spin_workers.setRange(1, 50)
        self.spin_workers.setValue(5)
        self.spin_workers.setToolTip("Số thiết bị xử lý cùng lúc")

        grp_dev_layout.addLayout(sel_row)
        grp_dev_layout.addWidget(lbl_hint)
        grp_dev_layout.addWidget(self.device_table)
        grp_dev_layout.addWidget(lbl_thr)
        grp_dev_layout.addWidget(self.spin_workers)
        left_layout.addWidget(grp_dev)

        # Bảng trạng thái kết quả
        grp_status = QGroupBox("📊 Kết quả")
        grp_status_layout = QVBoxLayout(grp_status)

        self.status_table = QTableWidget()
        self.status_table.setColumnCount(3)
        self.status_table.setHorizontalHeaderLabels(["Thiết bị", "KQ", "Chi tiết"])
        self.status_table.verticalHeader().setVisible(False)
        self.status_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.status_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.status_table.setMinimumHeight(150)
        self.status_table.setMaximumHeight(220)

        shdr = self.status_table.horizontalHeader()
        shdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        shdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        shdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)

        grp_status_layout.addWidget(self.status_table)
        left_layout.addWidget(grp_status)

        root.addWidget(left)

        # ════════════════════════════════════════
        # RIGHT — Script & điều khiển
        # ════════════════════════════════════════
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(10)

        # ---- Tính năng ----
        right_layout.addWidget(self._build_feature_group())

        # ---- Script path ----
        grp_script = QGroupBox("📁 Script trên thiết bị")
        grp_script_layout = QVBoxLayout(grp_script)
        grp_script_layout.setSpacing(8)

        path_row = QHBoxLayout()
        self.lbl_dir = QLabel(f"{AT_SCRIPTS_DIR}/")
        self.lbl_dir.setProperty("class", "subtitle")
        self.lbl_dir.setToolTip("Thư mục gốc AutoTouch Scripts")

        self.edit_script_name = QLineEdit()
        self.edit_script_name.setPlaceholderText("game.ate")

        self.btn_custom_path = QPushButton("Full path")
        self.btn_custom_path.setProperty("class", "secondary")
        self.btn_custom_path.setMaximumWidth(90)
        self.btn_custom_path.setCheckable(True)

        path_row.addWidget(self.lbl_dir)
        path_row.addWidget(self.edit_script_name, 1)
        path_row.addWidget(self.btn_custom_path)

        grp_script_layout.addLayout(path_row)
        right_layout.addWidget(grp_script)

        # ---- Điều khiển ----
        grp_ctrl = QGroupBox("🎮 Điều khiển")
        grp_ctrl_layout = QVBoxLayout(grp_ctrl)
        grp_ctrl_layout.setSpacing(8)

        btn_row1 = QHBoxLayout()
        self.btn_play = QPushButton("🚀  Chạy hàng loạt")
        self.btn_play.setMinimumHeight(46)
        self.btn_play.setProperty("class", "success")
        self.btn_play.setToolTip("GET /control/start_playing?path=... trên tất cả thiết bị đã chọn")

        self.btn_stop_all = QPushButton("⏹  Dừng tất cả")
        self.btn_stop_all.setMinimumHeight(46)
        self.btn_stop_all.setProperty("class", "danger")
        self.btn_stop_all.setToolTip("GET /control/stop_playing?path=... trên tất cả thiết bị đã chọn")

        btn_row1.addWidget(self.btn_play, 2)
        btn_row1.addWidget(self.btn_stop_all, 1)

        grp_ctrl_layout.addLayout(btn_row1)
        right_layout.addWidget(grp_ctrl)

        # ---- Output ----
        grp_out = QGroupBox("📄 Output")
        grp_out_layout = QVBoxLayout(grp_out)

        out_ctrl = QHBoxLayout()
        self.lbl_out_summary = QLabel("Sẵn sàng")
        self.lbl_out_summary.setProperty("class", "subtitle")
        self.btn_clear_out = QPushButton("🗑 Xóa")
        self.btn_clear_out.setProperty("class", "secondary")
        self.btn_clear_out.setMaximumWidth(80)
        out_ctrl.addWidget(self.lbl_out_summary, 1)
        out_ctrl.addWidget(self.btn_clear_out)

        self.output_text = QPlainTextEdit()
        self.output_text.setReadOnly(True)
        self.output_text.setPlaceholderText("Kết quả API sẽ hiện ở đây...")

        grp_out_layout.addLayout(out_ctrl)
        grp_out_layout.addWidget(self.output_text)
        right_layout.addWidget(grp_out, 1)

        root.addWidget(right, 1)

        # ── Kết nối signals ──
        self.btn_sel_all.clicked.connect(self._select_all)
        self.btn_sel_none.clicked.connect(self._deselect_all)
        self.device_table.cellClicked.connect(self._on_device_row_clicked)
        self.btn_play.clicked.connect(self._on_play)
        self.btn_stop_all.clicked.connect(self._on_stop_all)

        self.btn_clear_out.clicked.connect(self.output_text.clear)
        self.btn_custom_path.toggled.connect(self._on_toggle_custom_path)
        self.btn_custom_path.toggled.connect(self._save_script_settings)
        self.edit_script_name.textChanged.connect(self._update_path_preview)

        self._update_path_preview()

    # ──────────────────────────────────────────────────────────────────
    # Path helpers
    # ──────────────────────────────────────────────────────────────────

    def _on_toggle_custom_path(self, checked: bool) -> None:
        if checked:
            self.btn_custom_path.setText("Tên file")
            self.lbl_dir.setVisible(False)
            self.edit_script_name.setPlaceholderText(f"{AT_SCRIPTS_DIR}/game.ate")
        else:
            self.btn_custom_path.setText("Full path")
            self.lbl_dir.setVisible(True)
            self.edit_script_name.setPlaceholderText("game.ate")
        self._update_path_preview()

    def _update_path_preview(self) -> None:
        pass

    def _get_script_path(self) -> str:
        name = self.edit_script_name.text().strip()
        if not name:
            return ""
        if self.btn_custom_path.isChecked():
            return name
        return f"{AT_SCRIPTS_DIR}/{name.lstrip('/')}"

    # ──────────────────────────────────────────────────────────────────
    # Device table — toggle bằng click cả dòng
    # ──────────────────────────────────────────────────────────────────

    def refresh_devices(self) -> None:
        checked_ids = {
            self._dev_rows[row]
            for row in range(self.device_table.rowCount())
            if self._is_row_checked(row) and row in self._dev_rows
        }
        self.device_table.setRowCount(0)
        self.status_table.setRowCount(0)
        self._progress_rows.clear()
        self._dev_rows.clear()

        devices = sorted(self.dm.get_all_devices(), key=_natural_device_sort_key)
        self.device_table.setRowCount(len(devices))

        for row, dev in enumerate(devices):
            self._dev_rows[row] = dev["id"]

            # Cột 0: tên (có checkbox ẩn để lưu trạng thái)
            name_item = QTableWidgetItem(dev["name"])
            name_item.setData(Qt.ItemDataRole.UserRole, dev["id"])
            name_item.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)

            # Cột 1: IP
            ip_item = QTableWidgetItem(dev["ip"])
            ip_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            ip_item.setForeground(QColor("#89b4fa"))

            self.device_table.setItem(row, 0, name_item)
            self.device_table.setItem(row, 1, ip_item)
            self.device_table.setRowHeight(row, 32)

            # Mặc định: chọn tất
            was_checked = (dev["id"] in checked_ids) if checked_ids else True
            self._set_row_checked(row, was_checked)

    def _set_row_checked(self, row: int, checked: bool) -> None:
        """Đánh dấu / bỏ đánh dấu 1 dòng — highlight toàn dòng."""
        name_item = self.device_table.item(row, 0)
        ip_item   = self.device_table.item(row, 1)
        if not name_item:
            return

        # Lưu trạng thái vào UserRole+1
        name_item.setData(Qt.ItemDataRole.UserRole + 1, checked)

        if checked:
            prefix = "✔  "
            bg = QColor("#1e3a2f")       # nền xanh đậm nhẹ
            fg_name = QColor("#a6e3a1")  # tên xanh lá
        else:
            prefix = "○  "
            bg = QColor("#1e1e2e")       # nền mặc định
            fg_name = QColor("#6c7086")  # tên xám

        # Tên thiết bị (bỏ prefix cũ rồi thêm mới)
        raw_name = name_item.text().lstrip("✔○ ")
        name_item.setText(prefix + raw_name)
        name_item.setForeground(fg_name)
        name_item.setBackground(bg)

        if ip_item:
            ip_item.setBackground(bg)
            ip_item.setForeground(
                QColor("#89b4fa") if checked else QColor("#45475a")
            )

    def _is_row_checked(self, row: int) -> bool:
        item = self.device_table.item(row, 0)
        if not item:
            return False
        return bool(item.data(Qt.ItemDataRole.UserRole + 1))

    def _on_device_row_clicked(self, row: int, _col: int) -> None:
        """Toggle check khi click bất kỳ ô nào trên dòng."""
        self._set_row_checked(row, not self._is_row_checked(row))

    def _select_all(self) -> None:
        for row in range(self.device_table.rowCount()):
            self._set_row_checked(row, True)

    def _deselect_all(self) -> None:
        for row in range(self.device_table.rowCount()):
            self._set_row_checked(row, False)

    def _get_checked_devices(self) -> List[dict]:
        devices = []
        for row in range(self.device_table.rowCount()):
            if not self._is_row_checked(row):
                continue
            dev_id = self._dev_rows.get(row)
            if dev_id:
                dev = self.dm.get_device(dev_id)
                if dev:
                    devices.append(dev)
        return devices

    # ──────────────────────────────────────────────────────────────────
    # Status table
    # ──────────────────────────────────────────────────────────────────

    def _build_status_table(self, devices: List[dict]) -> None:
        self.status_table.setRowCount(len(devices))
        self._progress_rows.clear()

        for i, dev in enumerate(devices):
            self._progress_rows[dev["id"]] = i
            self.status_table.setRowHeight(i, 26)
            self.status_table.setItem(i, 0, QTableWidgetItem(dev["name"]))
            wait = QTableWidgetItem("⏳")
            wait.setForeground(COLOR_WAIT)
            self.status_table.setItem(i, 1, wait)
            self.status_table.setItem(i, 2, QTableWidgetItem(""))

    def _update_status_row(self, device_id: str, success: bool, msg: str) -> None:
        row = self._progress_rows.get(device_id)
        if row is None:
            return
        result = self.status_table.item(row, 1)
        detail = self.status_table.item(row, 2)
        if result:
            result.setText("✅ OK" if success else "❌ Lỗi")
            result.setForeground(COLOR_OK if success else COLOR_ERR)
        if detail:
            detail.setText((msg.splitlines()[0] if msg else "")[:100])

    # ──────────────────────────────────────────────────────────────────
    # Actions
    # ──────────────────────────────────────────────────────────────────

    def _on_play(self) -> None:
        devices = self._get_checked_devices()
        if not devices:
            QMessageBox.warning(self, "Lỗi", "Chưa chọn thiết bị!")
            return

        script_path = self._get_script_path()
        if not script_path:
            QMessageBox.warning(self, "Lỗi", "Nhập tên file script!\nVí dụ: game.ate")
            return

        fname = os.path.basename(script_path)
        names = "\n".join(f"  • {d['name']} ({d['ip']})" for d in devices)

        reply = QMessageBox.question(
            self, "⚠️ Xác nhận chạy",
            f"Chạy '{fname}' trên {len(devices)} thiết bị?\n\n{names}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        # Push config tính năng lên HTTP server trước khi script chạy
        self._push_feature_config()
        config = self._build_config()
        mode = config.get("mode", "?")

        self._build_status_table(devices)
        self._append_output(
            f"{'─'*55}\n▶  Play '{script_path}'\n"
            f"   Mode: {mode}  |  Thiết bị: {len(devices)}  |  Luồng: {self.spin_workers.value()}\n"
            f"{'─'*55}"
        )
        self.lbl_out_summary.setText(f"Đang chạy '{fname}' [{mode}] trên {len(devices)} thiết bị...")
        self._run_action(devices, "play", script_path=script_path)

    def _on_stop_all(self) -> None:
        devices = self._get_checked_devices()
        if not devices:
            QMessageBox.warning(self, "Lỗi", "Chưa chọn thiết bị!")
            return

        script_path = self._get_script_path()
        fname = os.path.basename(script_path) if script_path else "(hiện tại)"

        reply = QMessageBox.question(
            self, "Xác nhận dừng",
            f"Dừng '{fname}' trên {len(devices)} thiết bị?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self._build_status_table(devices)
        self._append_output(
            f"{'─'*55}\n⏹  Stop '{fname}' — {len(devices)} thiết bị\n{'─'*55}"
        )
        self.lbl_out_summary.setText(f"Đang dừng {len(devices)} thiết bị...")
        self._run_action(devices, "stop", script_path=script_path)

    def _on_status(self) -> None:
        devices = self._get_checked_devices()
        if not devices:
            QMessageBox.warning(self, "Lỗi", "Chưa chọn thiết bị!")
            return

        self._build_status_table(devices)
        self._append_output(
            f"{'─'*55}\n📊  Status — {len(devices)} thiết bị\n{'─'*55}"
        )
        self.lbl_out_summary.setText(f"Đang kiểm tra {len(devices)} thiết bị...")
        self._run_action(devices, "status")

    def _on_worker_stop(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.request_stop()
            self._append_output("[STOP] Đang dừng worker...")

    # ──────────────────────────────────────────────────────────────────
    # Worker
    # ──────────────────────────────────────────────────────────────────

    def _run_action(self, devices: List[dict], action: str, **kwargs) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.request_stop()
            self._worker.wait(2000)

        self._set_btns_enabled(False)

        self._worker = AutoTouchWorker(
            devices=devices,
            action=action,
            max_workers=self.spin_workers.value(),
            **kwargs,
        )
        self._worker.log_signal.connect(self._append_output)
        self._worker.device_result_signal.connect(self._on_device_result)
        self._worker.finished_signal.connect(self._on_done)
        self._worker.start()

    def _on_device_result(self, device_id: str, success: bool, msg: str) -> None:
        dev = self.dm.get_device(device_id)
        dev_name = dev["name"] if dev else device_id
        icon = "✅" if success else "❌"
        self._append_output(f"  {icon} [{dev_name}]  {msg[:300]}")
        self._update_status_row(device_id, success, msg)

    def _on_done(self, success: bool, msg: str) -> None:
        self._set_btns_enabled(True)
        self._append_output(f"\n✔  {msg}\n")
        self.lbl_out_summary.setText(msg)

    def _append_output(self, msg: str) -> None:
        self.output_text.appendPlainText(msg)
        self.output_text.verticalScrollBar().setValue(
            self.output_text.verticalScrollBar().maximum()
        )

    def _set_btns_enabled(self, enabled: bool) -> None:
        for btn in [self.btn_play, self.btn_stop_all]:
            btn.setEnabled(enabled)

    # ──────────────────────────────────────────────────────────────────
    # Tính năng (Feature selector)
    # ──────────────────────────────────────────────────────────────────

    def _build_feature_group(self) -> QGroupBox:
        grp = QGroupBox("⚡ Tính năng")
        lay = QVBoxLayout(grp)
        lay.setSpacing(4)

        # _feat_checkboxes: list of (key, QCheckBox)
        # _feat_param_widgets: key → list of widgets to enable/disable
        self._feat_checkboxes: list[tuple[str, QCheckBox]] = []
        self._feat_param_widgets: dict[str, list] = {}

        # ── Nuôi ──────────────────────────────────────────────────────
        self.chk_feat_nuoi = QCheckBox("🌱  Nuôi")
        self.chk_feat_nuoi.setChecked(True)
        lay.addWidget(self.chk_feat_nuoi)

        nuoi_w = QWidget()
        nuoi_lay = QVBoxLayout(nuoi_w)
        nuoi_lay.setContentsMargins(28, 2, 0, 6)
        nuoi_lay.setSpacing(4)

        # Lướt Newfeed: [chk]  Min:[30s]  Max:[120s]
        r_br = QHBoxLayout()
        self.chk_browse = QCheckBox("Lướt Newfeed")
        self.chk_browse.setChecked(True)
        self.chk_browse.setMinimumWidth(140)
        self.spin_browse_min = QSpinBox()
        self.spin_browse_min.setRange(5, 3600); self.spin_browse_min.setValue(30)
        self.spin_browse_min.setSuffix(" giây"); self.spin_browse_min.setFixedWidth(95)
        self.spin_browse_max = QSpinBox()
        self.spin_browse_max.setRange(5, 3600); self.spin_browse_max.setValue(120)
        self.spin_browse_max.setSuffix(" giây"); self.spin_browse_max.setFixedWidth(95)
        lbl_min = QLabel("Min:"); lbl_max = QLabel("Max:")
        r_br.addWidget(self.chk_browse)
        r_br.addWidget(lbl_min); r_br.addWidget(self.spin_browse_min)
        r_br.addSpacing(8)
        r_br.addWidget(lbl_max); r_br.addWidget(self.spin_browse_max)
        r_br.addStretch()

        # Tym Video: [chk]  [10]
        r_lk = QHBoxLayout()
        self.chk_like = QCheckBox("Tym Video")
        self.chk_like.setChecked(True)
        self.chk_like.setMinimumWidth(140)
        self.spin_like = QSpinBox()
        self.spin_like.setRange(0, 9999); self.spin_like.setValue(10); self.spin_like.setFixedWidth(80)
        lbl_lk = QLabel("Số lượng:")
        r_lk.addWidget(self.chk_like)
        r_lk.addWidget(lbl_lk); r_lk.addWidget(self.spin_like)
        r_lk.addStretch()

        # Follow Newfeed: [chk]  [5]
        r_fw = QHBoxLayout()
        self.chk_follow = QCheckBox("Follow Newfeed")
        self.chk_follow.setChecked(True)
        self.chk_follow.setMinimumWidth(140)
        self.spin_follow = QSpinBox()
        self.spin_follow.setRange(0, 9999); self.spin_follow.setValue(5); self.spin_follow.setFixedWidth(80)
        lbl_fw = QLabel("Số lượng:")
        r_fw.addWidget(self.chk_follow)
        r_fw.addWidget(lbl_fw); r_fw.addWidget(self.spin_follow)
        r_fw.addStretch()

        nuoi_lay.addLayout(r_br)
        nuoi_lay.addLayout(r_lk)
        nuoi_lay.addLayout(r_fw)
        lay.addWidget(nuoi_w)
        self._feat_param_widgets["luot_auto"] = [nuoi_w]

        # ── Kháng ─────────────────────────────────────────────────────
        self.chk_feat_khang = QCheckBox("🛡  Kháng")
        lay.addWidget(self.chk_feat_khang)
        self._feat_param_widgets["khang"] = []

        # ── Login ──────────────────────────────────────────────────────
        self.chk_feat_login = QCheckBox("🔑  Login")
        lay.addWidget(self.chk_feat_login)
        self._feat_param_widgets["login"] = []

        # ── Up Video ───────────────────────────────────────────────────
        self.chk_feat_up_video = QCheckBox("📤  Up Video")
        lay.addWidget(self.chk_feat_up_video)

        uv_w = QWidget()
        uv_lay = QHBoxLayout(uv_w)
        uv_lay.setContentsMargins(28, 2, 0, 6)
        lbl_uv = QLabel("Số lượng video:")
        self.spin_upload = QSpinBox()
        self.spin_upload.setRange(1, 9999); self.spin_upload.setValue(3); self.spin_upload.setFixedWidth(80)
        uv_lay.addWidget(lbl_uv); uv_lay.addWidget(self.spin_upload); uv_lay.addStretch()
        lay.addWidget(uv_w)
        self._feat_param_widgets["up_video"] = [uv_w]

        # ── Đăng ký + radio behavior ───────────────────────────────────
        self._feat_checkboxes = [
            ("luot_auto", self.chk_feat_nuoi),
            ("khang",     self.chk_feat_khang),
            ("login",     self.chk_feat_login),
            ("up_video",  self.chk_feat_up_video),
        ]
        for key, chk in self._feat_checkboxes:
            chk.toggled.connect(
                lambda checked, k=key, c=chk: self._on_feature_toggled(k, c, checked)
            )
        self._update_params_enabled()

        # ── Separator + API Server ─────────────────────────────────────
        from PyQt6.QtWidgets import QFrame
        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet("color: #45475a;")
        lay.addWidget(sep)

        srv_row = QHBoxLayout()
        lbl_folder = QLabel("📁 Video:")
        lbl_folder.setFixedWidth(58)
        self.edit_srv_folder = QLineEdit()
        self.edit_srv_folder.setPlaceholderText("Thư mục video (để trống nếu không upload)...")
        self.edit_srv_folder.setReadOnly(True)
        btn_folder = QPushButton("Chọn")
        btn_folder.setProperty("class", "secondary")
        btn_folder.setFixedWidth(60)
        lbl_port = QLabel("Port:"); lbl_port.setFixedWidth(35)
        self.spin_srv_port = QSpinBox()
        self.spin_srv_port.setRange(1024, 65535); self.spin_srv_port.setValue(8765)
        self.spin_srv_port.setFixedWidth(72)
        self.btn_srv_toggle = QPushButton("▶ Bật API")
        self.btn_srv_toggle.setProperty("class", "success")
        self.btn_srv_toggle.setFixedWidth(90)
        self.lbl_srv_status = QLabel("● Chưa bật")
        self.lbl_srv_status.setStyleSheet("color: #6c7086; font-size: 12px;")
        srv_row.addWidget(lbl_folder)
        srv_row.addWidget(self.edit_srv_folder, 1)
        srv_row.addWidget(btn_folder)
        srv_row.addSpacing(8)
        srv_row.addWidget(lbl_port)
        srv_row.addWidget(self.spin_srv_port)
        srv_row.addWidget(self.btn_srv_toggle)
        srv_row.addWidget(self.lbl_srv_status)
        lay.addLayout(srv_row)

        btn_folder.clicked.connect(self._on_srv_browse_folder)
        self.btn_srv_toggle.clicked.connect(self._on_srv_toggle)

        return grp

    def _on_feature_toggled(self, key: str, source: QCheckBox, checked: bool) -> None:
        if not checked:
            # Không cho bỏ chọn nếu đang là cái duy nhất được chọn
            any_other = any(c.isChecked() for k, c in self._feat_checkboxes if k != key)
            if not any_other:
                source.blockSignals(True)
                source.setChecked(True)
                source.blockSignals(False)
            return
        # Bỏ chọn tất cả các tính năng khác
        for k, chk in self._feat_checkboxes:
            if chk is not source:
                chk.blockSignals(True)
                chk.setChecked(False)
                chk.blockSignals(False)
        self._update_params_enabled()

    def _update_params_enabled(self) -> None:
        for key, chk in self._feat_checkboxes:
            active = chk.isChecked()
            for w in self._feat_param_widgets.get(key, []):
                w.setVisible(active)

    def _build_config(self) -> dict:
        """Trả về dict config theo tính năng đang chọn."""
        mode = next(
            (k for k, chk in self._feat_checkboxes if chk.isChecked()),
            "luot_auto",
        )
        config: dict = {"mode": mode}

        if mode == "luot_auto":
            config["luot_auto"] = {
                "browse": {
                    "enabled":  self.chk_browse.isChecked(),
                    "min_time": self.spin_browse_min.value(),
                    "max_time": self.spin_browse_max.value(),
                },
                "like":   {"enabled": self.chk_like.isChecked(),   "count": self.spin_like.value()},
                "follow": {"enabled": self.chk_follow.isChecked(), "count": self.spin_follow.value()},
            }
        elif mode == "up_video":
            config["up_video"] = {"count": self.spin_upload.value()}

        return config

    def _push_feature_config(self) -> None:
        """Gửi config tính năng lên HTTP server trước khi chạy script."""
        from core.http_server import VideoServerWorker
        VideoServerWorker.push_config(self._build_config())

    # ──────────────────────────────────────────────────────────────────
    # API Server handlers
    # ──────────────────────────────────────────────────────────────────

    def _on_srv_browse_folder(self) -> None:
        from core.http_server import VideoServerWorker
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục chứa video")
        if folder:
            self.edit_srv_folder.setText(folder)
            VideoServerWorker.push_folder(folder)

    def _on_srv_toggle(self) -> None:
        if self._srv_worker and self._srv_worker.isRunning():
            self._srv_worker.stop()
        else:
            self._srv_start()

    def _srv_start(self) -> None:
        from core.http_server import VideoServerWorker
        import os

        folder = self.edit_srv_folder.text().strip()
        if folder and not os.path.isdir(folder):
            self._append_output("⚠ Thư mục video không hợp lệ!")
            folder = ""

        VideoServerWorker.push_config(self._build_config())
        if folder:
            VideoServerWorker.push_folder(folder)

        self._srv_worker = VideoServerWorker(folder or ".", self.spin_srv_port.value())
        self._srv_worker.started_signal.connect(self._on_srv_started)
        self._srv_worker.stopped_signal.connect(self._on_srv_stopped)
        self._srv_worker.error_signal.connect(self._on_srv_error)
        self._srv_worker.start()

        self.btn_srv_toggle.setEnabled(False)
        self.lbl_srv_status.setText("⏳ Khởi động...")
        self.lbl_srv_status.setStyleSheet("color: #fab387; font-size: 12px;")

    def _on_srv_started(self, host: str, port: int) -> None:
        self.lbl_srv_status.setText(f"● {host}:{port}")
        self.lbl_srv_status.setStyleSheet("color: #a6e3a1; font-size: 12px; font-weight: bold;")
        self.btn_srv_toggle.setText("⏹ Tắt API")
        self.btn_srv_toggle.setProperty("class", "danger")
        self.btn_srv_toggle.style().unpolish(self.btn_srv_toggle)
        self.btn_srv_toggle.style().polish(self.btn_srv_toggle)
        self.btn_srv_toggle.setEnabled(True)
        self.spin_srv_port.setEnabled(False)
        self._append_output(f"✅ API server: http://{host}:{port}/api/config")

    def _on_srv_stopped(self) -> None:
        self.lbl_srv_status.setText("● Chưa bật")
        self.lbl_srv_status.setStyleSheet("color: #6c7086; font-size: 12px;")
        self.btn_srv_toggle.setText("▶ Bật API")
        self.btn_srv_toggle.setProperty("class", "success")
        self.btn_srv_toggle.style().unpolish(self.btn_srv_toggle)
        self.btn_srv_toggle.style().polish(self.btn_srv_toggle)
        self.btn_srv_toggle.setEnabled(True)
        self.spin_srv_port.setEnabled(True)
        self._append_output("⏹ API server đã tắt.")

    def _on_srv_error(self, msg: str) -> None:
        self.lbl_srv_status.setText("❌ Lỗi")
        self.lbl_srv_status.setStyleSheet("color: #f38ba8; font-size: 12px;")
        self.btn_srv_toggle.setEnabled(True)
        self.spin_srv_port.setEnabled(True)
        self._append_output(f"❌ API server lỗi: {msg}")

    # ──────────────────────────────────────────────────────────────────
    # Persist script name
    # ──────────────────────────────────────────────────────────────────

    def _load_script_settings(self) -> None:
        from PyQt6.QtCore import QSettings
        s = QSettings("IphoneSSHManager", "AutoTouch")
        name = s.value("script_name", "")
        full = s.value("script_full_path", False, type=bool)
        if name:
            self.edit_script_name.setText(name)
        if full:
            self.btn_custom_path.setChecked(True)

    def _save_script_settings(self) -> None:
        from PyQt6.QtCore import QSettings
        s = QSettings("IphoneSSHManager", "AutoTouch")
        s.setValue("script_name", self.edit_script_name.text())
        s.setValue("script_full_path", self.btn_custom_path.isChecked())

    def shutdown(self) -> None:
        if self._srv_worker and self._srv_worker.isRunning():
            self._srv_worker.stop()
            self._srv_worker.wait(2000)
