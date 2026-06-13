"""
command_tab.py - Tab lệnh nhanh: respring, reboot, userspace, lệnh tùy chỉnh
"""
from __future__ import annotations

from typing import List, Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.device_manager import DeviceManager
from core.logger import logger
from core.worker import CommandWorker, CustomCommandWorker
from ui.device_picker import DevicePicker


class CommandTab(QWidget):
    """Tab thực thi lệnh nhanh trên nhiều thiết bị."""

    log_signal = pyqtSignal(str)

    def __init__(self, device_manager: DeviceManager) -> None:
        super().__init__()
        self.dm = device_manager
        self._worker: Optional[CommandWorker | CustomCommandWorker] = None
        self._build_ui()
        self.refresh_devices()

    # ---------------------------------------------------------------
    # Build UI
    # ---------------------------------------------------------------

    def _build_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        # ---- LEFT: Device selection ----
        left = QWidget()
        left.setMaximumWidth(300)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(0)

        self.device_picker = DevicePicker(
            self.dm,
            title="📱 Chọn thiết bị",
            show_workers=True,
            workers_range=(1, 10),
            workers_default=3,
        )
        self.device_picker.spin_workers.setToolTip("Số thiết bị chạy lệnh cùng lúc")
        left_layout.addWidget(self.device_picker)
        layout.addWidget(left)

        # ---- RIGHT: Commands + Output ----
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(10)

        # --- Lệnh nhanh ---
        grp_quick = QGroupBox("⚡ Lệnh Nhanh")
        grp_quick_layout = QVBoxLayout(grp_quick)

        lbl_warning = QLabel(
            "⚠️  Các lệnh bên dưới ảnh hưởng trực tiếp đến thiết bị. Xác nhận trước khi thực thi!"
        )
        lbl_warning.setProperty("class", "warning")
        lbl_warning.setWordWrap(True)
        grp_quick_layout.addWidget(lbl_warning)

        btn_row1 = QHBoxLayout()
        self.btn_respring = QPushButton("🔄  Respring")
        self.btn_respring.setMinimumHeight(40)
        self.btn_respring.setProperty("class", "warning")
        self.btn_respring.setToolTip("Respring SpringBoard (sbreload / killall SpringBoard)")

        self.btn_userspace = QPushButton("↩️  Userspace Reboot")
        self.btn_userspace.setMinimumHeight(40)
        self.btn_userspace.setProperty("class", "warning")
        self.btn_userspace.setToolTip("launchctl reboot userspace")

        btn_row1.addWidget(self.btn_respring)
        btn_row1.addWidget(self.btn_userspace)

        btn_row2 = QHBoxLayout()
        self.btn_reboot = QPushButton("🔴  Reboot Thiết Bị")
        self.btn_reboot.setMinimumHeight(40)
        self.btn_reboot.setProperty("class", "danger")
        self.btn_reboot.setToolTip("Reboot toàn bộ thiết bị (cần mở lại jailbreak)")
        btn_row2.addWidget(self.btn_reboot)
        btn_row2.addStretch()

        grp_quick_layout.addLayout(btn_row1)
        grp_quick_layout.addLayout(btn_row2)
        right_layout.addWidget(grp_quick)

        # --- Lệnh tùy chỉnh ---
        grp_custom = QGroupBox("💻 Lệnh Tùy Chỉnh")
        grp_custom_layout = QVBoxLayout(grp_custom)

        lbl_hint = QLabel("PATH jailbreak sẽ được tự động export trước khi chạy lệnh.")
        lbl_hint.setProperty("class", "subtitle")

        cmd_row = QHBoxLayout()
        self.cmd_input = QLineEdit()
        self.cmd_input.setPlaceholderText(
            "Nhập lệnh... VD: uname -a | ls /var/jb | apt list --installed"
        )
        self.cmd_input.returnPressed.connect(self._on_run_custom)

        self.btn_run = QPushButton("▶ Chạy")
        self.btn_run.setMinimumHeight(36)

        cmd_row.addWidget(self.cmd_input)
        cmd_row.addWidget(self.btn_run)

        grp_custom_layout.addWidget(lbl_hint)
        grp_custom_layout.addLayout(cmd_row)
        right_layout.addWidget(grp_custom)

        # --- Kết quả ---
        grp_output = QGroupBox("📄 Kết Quả")
        grp_output_layout = QVBoxLayout(grp_output)

        ctrl_row = QHBoxLayout()
        lbl_output = QLabel("Output từ các thiết bị:")
        lbl_output.setProperty("class", "subtitle")
        self.btn_clear_out = QPushButton("🗑 Xóa")
        self.btn_clear_out.setProperty("class", "secondary")
        self.btn_clear_out.setMaximumWidth(80)
        ctrl_row.addWidget(lbl_output)
        ctrl_row.addStretch()
        ctrl_row.addWidget(self.btn_clear_out)

        self.output_text = QPlainTextEdit()
        self.output_text.setReadOnly(True)
        self.output_text.setPlaceholderText("Kết quả sẽ hiển thị ở đây...")
        self.output_text.setMinimumHeight(200)

        grp_output_layout.addLayout(ctrl_row)
        grp_output_layout.addWidget(self.output_text)
        right_layout.addWidget(grp_output, 1)

        self.btn_stop = QPushButton("⏹ Dừng")
        self.btn_stop.setProperty("class", "danger")
        self.btn_stop.setEnabled(False)
        right_layout.addWidget(self.btn_stop)

        layout.addWidget(right, 1)

        # ---- Kết nối ----
        self.btn_respring.clicked.connect(lambda: self._on_quick_cmd("respring"))
        self.btn_userspace.clicked.connect(lambda: self._on_quick_cmd("reboot_userspace"))
        self.btn_reboot.clicked.connect(lambda: self._on_quick_cmd("reboot"))
        self.btn_run.clicked.connect(self._on_run_custom)
        self.btn_stop.clicked.connect(self._on_stop)
        self.btn_clear_out.clicked.connect(self.output_text.clear)

    # ---------------------------------------------------------------
    # Device list
    # ---------------------------------------------------------------

    def refresh_devices(self) -> None:
        self.device_picker.refresh()

    def _get_checked_devices(self) -> List[dict]:
        return self.device_picker.get_checked()

    @property
    def spin_workers(self):
        return self.device_picker.spin_workers

    # ---------------------------------------------------------------
    # Actions
    # ---------------------------------------------------------------

    def _on_quick_cmd(self, action: str) -> None:
        devices = self._get_checked_devices()
        if not devices:
            QMessageBox.warning(self, "Lỗi", "Chưa chọn thiết bị nào!")
            return

        action_names = {
            "respring": "RESPRING",
            "reboot_userspace": "REBOOT USERSPACE",
            "reboot": "REBOOT TOÀN BỘ",
        }
        action_display = action_names.get(action, action.upper())
        device_names = "\n".join(f"  • {d['name']} ({d['ip']})" for d in devices)

        reply = QMessageBox.question(
            self,
            f"⚠️ Xác nhận {action_display}",
            f"Bạn có chắc muốn {action_display} {len(devices)} thiết bị?\n\n{device_names}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self._append_output(
            f"{'='*50}\n▶ {action_display} trên {len(devices)} thiết bị\n{'='*50}"
        )
        self._set_busy(True)

        self._worker = CommandWorker(
            devices=devices,
            action=action,
            max_workers=self.device_picker.spin_workers.value(),
        )
        self._worker.log_signal.connect(self._append_output)
        self._worker.device_result_signal.connect(self._on_cmd_result)
        self._worker.finished_signal.connect(lambda ok, msg: self._set_busy(False))
        self._worker.start()

    def _on_run_custom(self) -> None:
        cmd = self.cmd_input.text().strip()
        if not cmd:
            QMessageBox.warning(self, "Lỗi", "Nhập lệnh cần chạy!")
            return

        devices = self._get_checked_devices()
        if not devices:
            QMessageBox.warning(self, "Lỗi", "Chưa chọn thiết bị nào!")
            return

        self._append_output(
            f"{'='*50}\n▶ Lệnh: {cmd}\nChạy trên {len(devices)} thiết bị\n{'='*50}"
        )
        self._set_busy(True)

        self._worker = CustomCommandWorker(
            devices=devices,
            command=cmd,
            max_workers=self.device_picker.spin_workers.value(),
        )
        self._worker.log_signal.connect(self._append_output)
        self._worker.device_result_signal.connect(self._on_custom_result)
        self._worker.finished_signal.connect(lambda ok, msg: self._set_busy(False))
        self._worker.start()

    def _on_stop(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.request_stop()
            self._append_output("[STOP] Đang dừng...")

    def _on_cmd_result(self, device_id: str, success: bool, msg: str) -> None:
        dev = self.dm.get_device(device_id)
        dev_name = dev["name"] if dev else device_id
        icon = "✓" if success else "✗"
        self._append_output(f"{icon} [{dev_name}]: {msg}")

    def _on_custom_result(self, device_id: str, stdout: str, stderr: str, exit_code: int) -> None:
        dev = self.dm.get_device(device_id)
        dev_name = dev["name"] if dev else device_id
        lines = [f"--- [{dev_name}] (exit={exit_code}) ---"]
        if stdout:
            lines.append(f"stdout:\n{stdout}")
        if stderr:
            lines.append(f"stderr:\n{stderr}")
        self._append_output("\n".join(lines))

    # ---------------------------------------------------------------
    # Helpers
    # ---------------------------------------------------------------

    def _append_output(self, msg: str) -> None:
        self.output_text.appendPlainText(msg)
        sb = self.output_text.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _set_busy(self, busy: bool) -> None:
        for btn in [self.btn_respring, self.btn_userspace, self.btn_reboot, self.btn_run]:
            btn.setEnabled(not busy)
        self.btn_stop.setEnabled(busy)
