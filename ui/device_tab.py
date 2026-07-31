"""
device_tab.py - Tab quản lý thiết bị iPhone
Thêm / Sửa / Xóa / Import / Kiểm tra online
"""
from __future__ import annotations

import re
from typing import List, Optional

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.device_manager import DeviceManager
from core.logger import logger
from core.worker import CheckOnlineWorker, CommandWorker
from core.lan_scan_worker import AutoTouchWorker

# Thư mục Scripts của AutoTouch (dùng chung với autotouch_tab)
AT_SCRIPTS_DIR = "/var/mobile/Library/AutoTouch/Scripts"


def _natural_sort_key(value: str) -> list[object]:
    """Sort human names as 1, 2, 10 and then A-Z."""
    return [
        (0, int(part)) if part.isdigit() else (1, part.casefold())
        for part in re.split(r"(\d+)", value or "")
        if part
    ]


def _ip_sort_key(value: str) -> tuple:
    """Sort IPv4 addresses by octet, with a text fallback for other values."""
    parts = str(value or "").split(".")
    if len(parts) == 4 and all(part.isdigit() for part in parts):
        return (0, tuple(int(part) for part in parts))
    return (1, _natural_sort_key(value))


def _online_sort_rank(value: Optional[bool]) -> int:
    """Online first, then offline, then unknown when sorting ascending."""
    if value is True:
        return 0
    if value is False:
        return 1
    return 2


# ===================================================================
# Worker: lấy danh sách script từ thiết bị qua SSH
# ===================================================================

class FetchScriptsWorker(QThread):
    """
    SSH vào thiết bị, list toàn bộ .lua / .ate / .js / .at trong
    AT_SCRIPTS_DIR và trả về danh sách tên file tương đối.
    """
    scripts_ready = pyqtSignal(list)   # [str, ...]  tên tương đối (vd "game.ate")
    error_signal  = pyqtSignal(str)

    def __init__(self, device: dict) -> None:
        super().__init__()
        self.device = device

    def run(self) -> None:
        from core.ssh_client import SSHClient

        ssh = SSHClient(self.device)
        if not ssh.connect():
            self.error_signal.emit("Không thể kết nối SSH")
            return
        try:
            out, err, code = ssh.run_command(
                f"find '{AT_SCRIPTS_DIR}' -maxdepth 4 "
                r"\( -name '*.lua' -o -name '*.ate' -o -name '*.at' -o -name '*.js' \)"
                " 2>/dev/null | sort",
                use_path_prefix=False,
                timeout=15,
            )
            if code != 0 or not out.strip():
                self.error_signal.emit("Không tìm thấy script nào trong thư mục AutoTouch")
                return

            names = []
            prefix = AT_SCRIPTS_DIR.rstrip("/") + "/"
            for line in out.splitlines():
                line = line.strip()
                if line:
                    # Lấy path tương đối so với AT_SCRIPTS_DIR
                    rel = line[len(prefix):] if line.startswith(prefix) else line
                    names.append(rel)

            self.scripts_ready.emit(names)
        except Exception as e:
            self.error_signal.emit(str(e))
        finally:
            ssh.disconnect()


# ===================================================================
# Dialog thêm / sửa thiết bị
# ===================================================================

class DeviceDialog(QDialog):
    """Dialog nhập thông tin thiết bị."""

    def __init__(self, parent=None, device: Optional[dict] = None) -> None:
        super().__init__(parent)
        self.device = device or {}
        self.setWindowTitle("Thêm thiết bị" if not device else "Sửa thiết bị")
        self.setMinimumWidth(420)
        self.setModal(True)
        self._build_ui()
        if device:
            self._populate(device)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.setSpacing(10)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("VD: iPhone 14 Pro Max")

        self.ip_edit = QLineEdit()
        self.ip_edit.setPlaceholderText("192.168.1.x")
        self.ip_edit.setInputMask("")  # free input

        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(22)

        self.user_edit = QLineEdit()
        self.user_edit.setText("root")

        self.pass_edit = QLineEdit()
        self.pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.pass_edit.setPlaceholderText("alpine")
        self.pass_edit.setText("alpine")

        self.jb_combo = QComboBox()
        self.jb_combo.addItems(["auto (tự detect)", "rootless / roothide", "rootful"])

        self.notes_edit = QTextEdit()
        self.notes_edit.setMaximumHeight(80)
        self.notes_edit.setPlaceholderText("Ghi chú về thiết bị...")

        form.addRow("Tên máy *:", self.name_edit)
        form.addRow("Địa chỉ IP *:", self.ip_edit)
        form.addRow("SSH Port:", self.port_spin)
        form.addRow("Username:", self.user_edit)
        form.addRow("Password:", self.pass_edit)
        form.addRow("Jailbreak:", self.jb_combo)
        form.addRow("Ghi chú:", self.notes_edit)

        layout.addLayout(form)

        # Buttons
        btn_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        btn_box.accepted.connect(self._validate_and_accept)
        btn_box.rejected.connect(self.reject)
        layout.addWidget(btn_box)

    def _populate(self, device: dict) -> None:
        """Điền thông tin device vào form."""
        self.name_edit.setText(device.get("name", ""))
        self.ip_edit.setText(device.get("ip", ""))
        self.port_spin.setValue(int(device.get("port", 22)))
        self.user_edit.setText(device.get("username", "root"))
        self.pass_edit.setText(device.get("password", "alpine"))
        self.notes_edit.setPlainText(device.get("notes", ""))

        jb = device.get("jailbreak_type", "auto")
        jb_map = {"auto": 0, "rootless": 1, "rootful": 2}
        self.jb_combo.setCurrentIndex(jb_map.get(jb, 0))

    def _validate_and_accept(self) -> None:
        name = self.name_edit.text().strip()
        ip = self.ip_edit.text().strip()

        if not name:
            QMessageBox.warning(self, "Lỗi", "Vui lòng nhập tên máy!")
            self.name_edit.setFocus()
            return

        if not ip:
            QMessageBox.warning(self, "Lỗi", "Vui lòng nhập địa chỉ IP!")
            self.ip_edit.setFocus()
            return

        self.accept()

    def get_data(self) -> dict:
        """Trả về dict data từ form."""
        jb_map = {0: "auto", 1: "rootless", 2: "rootful"}
        return {
            "name": self.name_edit.text().strip(),
            "ip": self.ip_edit.text().strip(),
            "port": self.port_spin.value(),
            "username": self.user_edit.text().strip() or "root",
            "password": self.pass_edit.text(),
            "jailbreak_type": jb_map[self.jb_combo.currentIndex()],
            "notes": self.notes_edit.toPlainText().strip(),
        }


# ===================================================================
# Device Tab chính
# ===================================================================

class DeviceTab(QWidget):
    """Tab quản lý danh sách thiết bị."""

    # Signal phát ra khi danh sách thiết bị thay đổi
    devices_changed = pyqtSignal()

    def __init__(self, device_manager: DeviceManager) -> None:
        super().__init__()
        self.dm = device_manager
        self._check_worker:  Optional[CheckOnlineWorker]  = None
        self._cmd_worker:    Optional[CommandWorker]       = None
        self._at_worker:     Optional[AutoTouchWorker]     = None
        self._fetch_worker:  Optional[FetchScriptsWorker]  = None
        self._sort_col: int = self.COL_NAME
        self._sort_order: Qt.SortOrder = Qt.SortOrder.AscendingOrder

        self._build_ui()
        self.refresh_table()

    # ---------------------------------------------------------------
    # Build UI
    # ---------------------------------------------------------------

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        # --- Thanh công cụ ---
        toolbar = QHBoxLayout()
        toolbar.setSpacing(6)

        self.btn_add = QPushButton("➕ Thêm")
        self.btn_edit = QPushButton("✏️ Sửa")
        self.btn_edit.setProperty("class", "secondary")
        self.btn_delete = QPushButton("🗑 Xóa")
        self.btn_delete.setProperty("class", "danger")
        self.btn_import = QPushButton("📂 Import TXT")
        self.btn_import.setProperty("class", "secondary")
        self.btn_check_sel = QPushButton("🔍 Ping đã chọn")
        self.btn_check_sel.setProperty("class", "warning")
        self.btn_check_all = QPushButton("🔍 Ping tất cả")
        self.btn_check_all.setProperty("class", "warning")

        toolbar.addWidget(self.btn_add)
        toolbar.addWidget(self.btn_edit)
        toolbar.addWidget(self.btn_delete)
        toolbar.addWidget(self.btn_import)
        toolbar.addStretch()
        toolbar.addWidget(self.btn_check_sel)
        toolbar.addWidget(self.btn_check_all)

        layout.addLayout(toolbar)

        # --- Thanh tìm kiếm ---
        search_row = QHBoxLayout()
        search_row.setSpacing(6)
        lbl_search = QLabel("🔍")
        lbl_search.setFixedWidth(22)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Tìm theo tên máy hoặc IP...")
        self.search_edit.setClearButtonEnabled(True)
        search_row.addWidget(lbl_search)
        search_row.addWidget(self.search_edit, 1)
        layout.addLayout(search_row)

        # --- Bảng thiết bị ---
        self.table = QTableWidget()
        self._setup_table()
        layout.addWidget(self.table)

        # --- Status ---
        self.lbl_status = QLabel("Sẵn sàng")
        self.lbl_status.setProperty("class", "subtitle")
        layout.addWidget(self.lbl_status)

        # ─── Quick Actions ───────────────────────────────────────────────
        grp_actions = QGroupBox("⚡ Thao tác nhanh  (áp dụng cho thiết bị đang được chọn)")
        act_layout = QVBoxLayout(grp_actions)
        act_layout.setSpacing(8)

        # Hàng 1: Respring + UserSpace Reboot
        sys_row = QHBoxLayout()
        self.btn_respring = QPushButton("🔄  Respring")
        self.btn_respring.setMinimumHeight(38)
        self.btn_respring.setProperty("class", "warning")
        self.btn_respring.setToolTip("Khởi động lại SpringBoard trên thiết bị đã chọn")

        self.btn_userspace = QPushButton("🔁  UserSpace Reboot")
        self.btn_userspace.setMinimumHeight(38)
        self.btn_userspace.setProperty("class", "warning")
        self.btn_userspace.setToolTip("Reboot userspace — nhẹ hơn full reboot")

        sys_row.addWidget(self.btn_respring)
        sys_row.addWidget(self.btn_userspace)
        sys_row.addStretch()
        act_layout.addLayout(sys_row)

        # Hàng 2: Chạy / Dừng AutoTouch script
        at_row = QHBoxLayout()
        lbl_scr = QLabel("Script AT:")
        lbl_scr.setFixedWidth(72)
        lbl_scr.setToolTip(
            f"Tên file script trong {AT_SCRIPTS_DIR}/\nVD: game.ate"
        )

        self.combo_script = QComboBox()
        self.combo_script.setEditable(True)
        self.combo_script.setInsertPolicy(QComboBox.InsertPolicy.InsertAtTop)
        self.combo_script.setToolTip(
            f"Nhập tên script (.ate / .lua) — đường dẫn gốc:\n{AT_SCRIPTS_DIR}/"
        )
        self.combo_script.lineEdit().setPlaceholderText("game.ate")

        self.btn_fetch_scripts = QPushButton("🔍")
        self.btn_fetch_scripts.setFixedWidth(36)
        self.btn_fetch_scripts.setMinimumHeight(38)
        self.btn_fetch_scripts.setProperty("class", "secondary")
        self.btn_fetch_scripts.setToolTip(
            "SSH vào thiết bị đang chọn → lấy danh sách script AutoTouch"
        )

        # Luồng song song cho AutoTouch
        lbl_thr = QLabel("Luồng:")
        lbl_thr.setFixedWidth(48)
        self.spin_at_workers = QSpinBox()
        self.spin_at_workers.setRange(1, 50)
        self.spin_at_workers.setValue(5)
        self.spin_at_workers.setFixedWidth(54)
        self.spin_at_workers.setToolTip("Số thiết bị gọi API AutoTouch cùng lúc")

        self.btn_run_script = QPushButton("▶  Chạy")
        self.btn_run_script.setMinimumHeight(38)
        self.btn_run_script.setProperty("class", "success")
        self.btn_run_script.setToolTip("Gọi AutoTouch HTTP API: start_playing")

        self.btn_stop_script = QPushButton("⏹  Dừng")
        self.btn_stop_script.setMinimumHeight(38)
        self.btn_stop_script.setProperty("class", "danger")
        self.btn_stop_script.setToolTip("Gọi AutoTouch HTTP API: stop_playing")

        at_row.addWidget(lbl_scr)
        at_row.addWidget(self.combo_script, 1)
        at_row.addWidget(self.btn_fetch_scripts)
        at_row.addWidget(lbl_thr)
        at_row.addWidget(self.spin_at_workers)
        at_row.addWidget(self.btn_run_script)
        at_row.addWidget(self.btn_stop_script)
        act_layout.addLayout(at_row)

        layout.addWidget(grp_actions)

        # Connect
        self.btn_add.clicked.connect(self._on_add)
        self.btn_edit.clicked.connect(self._on_edit)
        self.btn_delete.clicked.connect(self._on_delete)
        self.btn_import.clicked.connect(self._on_import)
        self.btn_check_sel.clicked.connect(self._on_check_selected)
        self.btn_check_all.clicked.connect(self._on_check_all)
        self.table.doubleClicked.connect(self._on_edit)
        self.btn_respring.clicked.connect(self._on_respring)
        self.btn_userspace.clicked.connect(self._on_userspace_reboot)
        self.btn_fetch_scripts.clicked.connect(self._on_fetch_scripts)
        self.btn_run_script.clicked.connect(self._on_run_script)
        self.btn_stop_script.clicked.connect(self._on_stop_script)
        self.search_edit.textChanged.connect(self._on_search_changed)

    # Cột 6 = Trạng thái máy (kết quả action), cột 7 = Ghi chú
    COL_NAME    = 0
    COL_IP      = 1
    COL_PORT    = 2
    COL_USER    = 3
    COL_JB      = 4
    COL_ONLINE  = 5
    COL_STATUS  = 6   # Trạng thái máy — kết quả Respring / Script
    COL_NOTES   = 7

    def _setup_table(self) -> None:
        """Cấu hình bảng thiết bị."""
        cols = [
            "Tên máy", "IP", "Port", "Username",
            "JB Type", "Trạng thái", "Trạng thái máy", "Ghi chú",
        ]
        self.table.setColumnCount(len(cols))
        self.table.setHorizontalHeaderLabels(cols)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(True)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(self.COL_NAME,   QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(self.COL_IP,     QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_PORT,   QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_USER,   QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_JB,     QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_ONLINE, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_STATUS, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(self.COL_NOTES,  QHeaderView.ResizeMode.Stretch)
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(False)
        header.sectionClicked.connect(self._on_header_clicked)
        self.table.setRowHeight(0, 36)

    # ---------------------------------------------------------------
    # Refresh table
    # ---------------------------------------------------------------

    def refresh_table(self) -> None:
        """Vẽ lại toàn bộ bảng từ device_manager."""
        selected_ids = self._selected_device_ids()
        action_statuses = self._action_status_items_by_device()
        devices = self.dm.get_all_devices()

        if self._sort_col >= 0:
            reverse = (self._sort_order == Qt.SortOrder.DescendingOrder)
            devices = sorted(
                devices,
                key=lambda d: self._device_sort_key(d, action_statuses),
                reverse=reverse,
            )

        header = self.table.horizontalHeader()
        header.setSortIndicatorShown(self._sort_col >= 0)
        if self._sort_col >= 0:
            header.setSortIndicator(self._sort_col, self._sort_order)

        self.table.setRowCount(len(devices))

        for row, dev in enumerate(devices):
            self.table.setRowHeight(row, 34)

            # Lưu device_id vào UserRole của cột đầu
            item_name = QTableWidgetItem(dev.get("name", ""))
            item_name.setData(Qt.ItemDataRole.UserRole, dev.get("id"))
            self.table.setItem(row, self.COL_NAME, item_name)

            self.table.setItem(row, self.COL_IP,   QTableWidgetItem(dev.get("ip", "")))
            self.table.setItem(row, self.COL_PORT,  QTableWidgetItem(str(dev.get("port", 22))))
            self.table.setItem(row, self.COL_USER,  QTableWidgetItem(dev.get("username", "root")))

            jb = dev.get("jailbreak_type", "auto")
            jb_display = {"auto": "🔍 Auto", "rootless": "⚡ Rootless", "rootful": "🔑 Rootful"}
            self.table.setItem(row, self.COL_JB, QTableWidgetItem(jb_display.get(jb, jb)))

            online = dev.get("online", False)
            self._set_online_cell(row, online)

            # Trạng thái máy: giữ lại nếu đã có, không xóa khi refresh
            status_item = action_statuses.get(dev.get("id"))
            if status_item:
                self.table.setItem(row, self.COL_STATUS, status_item)
            else:
                placeholder = QTableWidgetItem("—")
                placeholder.setForeground(QColor("#45475a"))
                placeholder.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, self.COL_STATUS, placeholder)

            self.table.setItem(row, self.COL_NOTES, QTableWidgetItem(dev.get("notes", "")))

        # Re-áp dụng filter tìm kiếm sau khi vẽ lại bảng
        self._restore_selected_devices(selected_ids)
        self._on_search_changed(self.search_edit.text())

    def _on_header_clicked(self, col: int) -> None:
        """Toggle sắp xếp tăng/giảm khi click vào cột Tên máy."""
        if self._sort_col == col:
            self._sort_order = (
                Qt.SortOrder.DescendingOrder
                if self._sort_order == Qt.SortOrder.AscendingOrder
                else Qt.SortOrder.AscendingOrder
            )
        else:
            self._sort_col = col
            self._sort_order = Qt.SortOrder.AscendingOrder
        self.refresh_table()

    def _device_sort_key(
        self,
        dev: dict,
        action_statuses: dict[str, QTableWidgetItem],
    ) -> tuple:
        name_key = _natural_sort_key(dev.get("name", "") or dev.get("ip", ""))
        ip_key = _ip_sort_key(dev.get("ip", ""))
        if self._sort_col == self.COL_NAME:
            primary = name_key
        elif self._sort_col == self.COL_IP:
            primary = ip_key
        elif self._sort_col == self.COL_PORT:
            primary = int(dev.get("port", 0) or 0)
        elif self._sort_col == self.COL_USER:
            primary = _natural_sort_key(dev.get("username", ""))
        elif self._sort_col == self.COL_JB:
            primary = _natural_sort_key(dev.get("jailbreak_type", ""))
        elif self._sort_col == self.COL_ONLINE:
            primary = _online_sort_rank(dev.get("online"))
        elif self._sort_col == self.COL_STATUS:
            item = action_statuses.get(dev.get("id"))
            primary = _natural_sort_key(item.text() if item else "")
        elif self._sort_col == self.COL_NOTES:
            primary = _natural_sort_key(dev.get("notes", ""))
        else:
            primary = name_key
        return (primary, name_key, ip_key)

    def _selected_device_ids(self) -> set[str]:
        result = set()
        for idx in self.table.selectedIndexes():
            item = self.table.item(idx.row(), self.COL_NAME)
            if item:
                dev_id = item.data(Qt.ItemDataRole.UserRole)
                if dev_id:
                    result.add(dev_id)
        return result

    def _restore_selected_devices(self, device_ids: set[str]) -> None:
        if not device_ids:
            return
        self.table.clearSelection()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, self.COL_NAME)
            if item and item.data(Qt.ItemDataRole.UserRole) in device_ids:
                self.table.selectRow(row)

    def _action_status_items_by_device(self) -> dict[str, QTableWidgetItem]:
        result = {}
        for row in range(self.table.rowCount()):
            name_item = self.table.item(row, self.COL_NAME)
            status_item = self.table.item(row, self.COL_STATUS)
            if not name_item or not status_item:
                continue
            dev_id = name_item.data(Qt.ItemDataRole.UserRole)
            if dev_id:
                result[dev_id] = status_item.clone()
        return result

    def _on_search_changed(self, text: str) -> None:
        """Ẩn/hiện dòng theo từ khóa tìm kiếm (tên máy hoặc IP)."""
        kw = text.strip().lower()
        for row in range(self.table.rowCount()):
            name_item = self.table.item(row, self.COL_NAME)
            ip_item   = self.table.item(row, self.COL_IP)
            name = name_item.text().lower() if name_item else ""
            ip   = ip_item.text().lower()   if ip_item   else ""
            self.table.setRowHidden(row, bool(kw) and (kw not in name) and (kw not in ip))

    def _set_online_cell(self, row: int, online: Optional[bool]) -> None:
        """Cập nhật ô Trạng thái (Online/Offline)."""
        if online is True:
            item = QTableWidgetItem("● Online")
            item.setForeground(QColor("#a6e3a1"))
        elif online is False:
            item = QTableWidgetItem("● Offline")
            item.setForeground(QColor("#f38ba8"))
        else:
            item = QTableWidgetItem("○ Chưa check")
            item.setForeground(QColor("#a6adc8"))
        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self.table.setItem(row, self.COL_ONLINE, item)

    def _set_action_status(
        self, device_id: str, text: str, color: str = "#cdd6f4"
    ) -> None:
        """
        Cập nhật cột 'Trạng thái máy' (COL_STATUS) cho thiết bị theo device_id.
        Gọi sau mỗi kết quả Respring / UserSpace Reboot / Chạy Script.
        """
        for row in range(self.table.rowCount()):
            name_item = self.table.item(row, self.COL_NAME)
            if name_item and name_item.data(Qt.ItemDataRole.UserRole) == device_id:
                item = QTableWidgetItem(text)
                item.setForeground(QColor(color))
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                item.setToolTip(text)          # tooltip cho text dài
                self.table.setItem(row, self.COL_STATUS, item)
                break

    def _get_selected_devices(self) -> List[dict]:
        """Lấy danh sách thiết bị được chọn trong bảng."""
        rows = set(idx.row() for idx in self.table.selectedIndexes())
        result = []
        for row in rows:
            item = self.table.item(row, 0)
            if item:
                dev_id = item.data(Qt.ItemDataRole.UserRole)
                dev = self.dm.get_device(dev_id)
                if dev:
                    result.append(dev)
        return result

    def _get_selected_row_and_device(self):
        """Lấy row và device của dòng đang chọn (single select)."""
        rows = self.table.selectedItems()
        if not rows:
            return -1, None
        row = self.table.currentRow()
        item = self.table.item(row, 0)
        if not item:
            return -1, None
        dev_id = item.data(Qt.ItemDataRole.UserRole)
        dev = self.dm.get_device(dev_id)
        return row, dev

    # ---------------------------------------------------------------
    # Actions
    # ---------------------------------------------------------------

    def _on_add(self) -> None:
        dialog = DeviceDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            data = dialog.get_data()
            self.dm.add_device(data)
            self.refresh_table()
            self.devices_changed.emit()
            self.lbl_status.setText(f"Đã thêm: {data['name']}")
            logger.info(f"[UI] Thêm thiết bị: {data['name']} ({data['ip']})")

    def _on_edit(self) -> None:
        row, dev = self._get_selected_row_and_device()
        if not dev:
            QMessageBox.information(self, "Thông báo", "Chọn một thiết bị để sửa.")
            return

        dialog = DeviceDialog(self, device=dev)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            data = dialog.get_data()
            self.dm.update_device(dev["id"], data)
            self.refresh_table()
            self.devices_changed.emit()
            self.lbl_status.setText(f"Đã cập nhật: {data['name']}")

    def _on_delete(self) -> None:
        selected = self._get_selected_devices()
        if not selected:
            QMessageBox.information(self, "Thông báo", "Chọn thiết bị để xóa.")
            return

        names = ", ".join(d["name"] for d in selected)
        reply = QMessageBox.question(
            self,
            "Xác nhận xóa",
            f"Bạn có chắc muốn xóa {len(selected)} thiết bị?\n{names}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            for dev in selected:
                self.dm.remove_device(dev["id"])
            self.refresh_table()
            self.devices_changed.emit()
            self.lbl_status.setText(f"Đã xóa {len(selected)} thiết bị")

    def _on_import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Chọn file IP", "", "Text Files (*.txt);;All Files (*)"
        )
        if not path:
            return

        imported = self.dm.import_from_txt(path)
        if imported:
            self.refresh_table()
            self.devices_changed.emit()
            QMessageBox.information(
                self,
                "Import thành công",
                f"Đã import {len(imported)} thiết bị từ file.",
            )
            self.lbl_status.setText(f"Đã import {len(imported)} thiết bị")
        else:
            QMessageBox.warning(self, "Lỗi", "Không import được thiết bị nào.")

    def _on_check_selected(self) -> None:
        devices = self._get_selected_devices()
        if not devices:
            QMessageBox.information(self, "Thông báo", "Chọn thiết bị để kiểm tra.")
            return
        self._start_check(devices)

    def _on_check_all(self) -> None:
        devices = self.dm.get_all_devices()
        if not devices:
            QMessageBox.information(self, "Thông báo", "Chưa có thiết bị nào.")
            return
        self._start_check(devices)

    def _start_check(self, devices: List[dict]) -> None:
        """Bắt đầu kiểm tra online status."""
        if self._check_worker and self._check_worker.isRunning():
            self._check_worker.request_stop()
            self._check_worker.wait(2000)

        self._set_buttons_enabled(False)
        self.lbl_status.setText(f"Đang kiểm tra {len(devices)} thiết bị...")

        self._check_worker = CheckOnlineWorker(devices)
        self._check_worker.device_status_signal.connect(self._on_device_status)
        self._check_worker.finished_signal.connect(self._on_check_done)
        self._check_worker.start()

    def _on_device_status(self, device_id: str, online: bool) -> None:
        """Cập nhật trạng thái thiết bị trong bảng."""
        self.dm.set_online_status(device_id, online)
        # Tìm row tương ứng
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item and item.data(Qt.ItemDataRole.UserRole) == device_id:
                self._set_online_cell(row, online)
                break
        if self._sort_col == self.COL_ONLINE:
            self.refresh_table()

    def _on_check_done(self, success: bool, msg: str) -> None:
        self._set_buttons_enabled(True)
        self.lbl_status.setText("Kiểm tra hoàn tất")

    def _set_buttons_enabled(self, enabled: bool) -> None:
        for btn in [
            self.btn_add, self.btn_edit, self.btn_delete,
            self.btn_import, self.btn_check_sel, self.btn_check_all,
        ]:
            btn.setEnabled(enabled)

    # ---------------------------------------------------------------
    # Quick Actions: Respring / UserSpace Reboot
    # ---------------------------------------------------------------

    # Số thiết bị tối đa hiển thị trong dialog xác nhận
    _CONFIRM_MAX_SHOW = 12

    @staticmethod
    def _make_confirm_list(devices: List[dict], max_show: int = 12) -> str:
        """Tạo danh sách thiết bị gọn để dùng trong dialog xác nhận."""
        shown = devices[:max_show]
        lines = [f"  • {d['name']} ({d['ip']})" for d in shown]
        if len(devices) > max_show:
            lines.append(f"  ... và {len(devices) - max_show} thiết bị khác")
        return "\n".join(lines)

    def _on_respring(self) -> None:
        devices = self._get_selected_devices()
        if not devices:
            QMessageBox.information(self, "Thông báo", "Chọn ít nhất một thiết bị.")
            return

        body = self._make_confirm_list(devices, self._CONFIRM_MAX_SHOW)
        reply = QMessageBox.question(
            self, "🔄 Xác nhận Respring",
            f"Respring {len(devices)} thiết bị?\n\n{body}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self._run_cmd_action(devices, "respring")

    def _on_userspace_reboot(self) -> None:
        devices = self._get_selected_devices()
        if not devices:
            QMessageBox.information(self, "Thông báo", "Chọn ít nhất một thiết bị.")
            return

        body = self._make_confirm_list(devices, self._CONFIRM_MAX_SHOW)
        reply = QMessageBox.question(
            self, "🔁 Xác nhận UserSpace Reboot",
            f"Reboot userspace {len(devices)} thiết bị?\n\n{body}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self._run_cmd_action(devices, "reboot_userspace")

    def _run_cmd_action(self, devices: List[dict], action: str) -> None:
        """Khởi động CommandWorker cho respring / userspace reboot."""
        if self._cmd_worker and self._cmd_worker.isRunning():
            self._cmd_worker.request_stop()
            self._cmd_worker.wait(1500)

        label = "Respring" if action == "respring" else "UserSpace Reboot"
        self.lbl_status.setText(f"⏳ {label} → {len(devices)} thiết bị...")

        self._cmd_worker = CommandWorker(
            devices=devices,
            action=action,
            max_workers=5,
        )
        self._cmd_worker.device_result_signal.connect(self._on_cmd_result)
        self._cmd_worker.password_updated_signal.connect(self._on_password_updated)
        self._cmd_worker.finished_signal.connect(
            lambda ok, msg: self.lbl_status.setText(f"✔ {msg}")
        )
        self._cmd_worker.start()

    def _on_cmd_result(self, device_id: str, success: bool, msg: str) -> None:
        dev = self.dm.get_device(device_id)
        dev_name = dev["name"] if dev else device_id
        icon = "✅" if success else "❌"
        short = msg.splitlines()[0][:50] if msg else ""
        color = "#a6e3a1" if success else "#f38ba8"
        self._set_action_status(device_id, f"{icon} {short}", color)
        self.lbl_status.setText(f"{icon} {dev_name}: {short}")

    def _on_password_updated(self, device_id: str, new_password: str) -> None:
        """Cập nhật mật khẩu vào DB khi CommandWorker tìm được mật khẩu đúng qua fallback."""
        self.dm.update_device(device_id, {"password": new_password})
        dev = self.dm.get_device(device_id)
        dev_name = dev["name"] if dev else device_id
        logger.info(f"[UI] Cập nhật mật khẩu '{new_password}' cho {dev_name}")
        self._set_action_status(device_id, f"🔑 pwd→'{new_password}'", "#fab387")

    # ---------------------------------------------------------------
    # Quick Actions: Fetch script list từ thiết bị
    # ---------------------------------------------------------------

    def _on_fetch_scripts(self) -> None:
        """SSH vào thiết bị đầu tiên đang chọn, lấy danh sách script AutoTouch."""
        devices = self._get_selected_devices()
        if not devices:
            # Thử lấy bất kỳ thiết bị online nào
            all_devs = self.dm.get_all_devices()
            online = [d for d in all_devs if d.get("online")]
            if not online:
                QMessageBox.information(
                    self, "Thông báo",
                    "Chọn một thiết bị trong bảng để lấy danh sách script."
                )
                return
            device = online[0]
        else:
            device = devices[0]

        self.btn_fetch_scripts.setEnabled(False)
        self.btn_fetch_scripts.setText("⏳")
        self.lbl_status.setText(
            f"🔍 Đang lấy danh sách script từ {device['name']} ({device['ip']})..."
        )

        self._fetch_worker = FetchScriptsWorker(device)
        self._fetch_worker.scripts_ready.connect(self._on_scripts_ready)
        self._fetch_worker.error_signal.connect(self._on_fetch_error)
        self._fetch_worker.start()

    def _on_scripts_ready(self, scripts: list) -> None:
        """Nhận danh sách script và populate combo."""
        self.btn_fetch_scripts.setEnabled(True)
        self.btn_fetch_scripts.setText("🔍")

        if not scripts:
            self.lbl_status.setText("⚠ Không tìm thấy script nào trong thư mục AutoTouch")
            return

        # Giữ text đang nhập nếu có
        current = self.combo_script.currentText().strip()

        # Xóa và nạp lại combo
        self.combo_script.blockSignals(True)
        self.combo_script.clear()
        for s in scripts:
            self.combo_script.addItem(s)
        self.combo_script.blockSignals(False)

        # Khôi phục lựa chọn cũ nếu còn trong list
        if current in scripts:
            self.combo_script.setCurrentText(current)
        elif scripts:
            self.combo_script.setCurrentIndex(0)

        self.lbl_status.setText(f"✅ Tìm thấy {len(scripts)} script trên thiết bị")

    def _on_fetch_error(self, msg: str) -> None:
        self.btn_fetch_scripts.setEnabled(True)
        self.btn_fetch_scripts.setText("🔍")
        self.lbl_status.setText(f"❌ Lỗi lấy danh sách script: {msg}")

    # ---------------------------------------------------------------
    # Quick Actions: Chạy / Dừng AutoTouch Script
    # ---------------------------------------------------------------

    def _on_run_script(self) -> None:
        devices = self._get_selected_devices()
        if not devices:
            QMessageBox.information(self, "Thông báo", "Chọn ít nhất một thiết bị.")
            return

        script_name = self.combo_script.currentText().strip()
        if not script_name:
            QMessageBox.warning(self, "Lỗi", "Nhập tên script!\nVí dụ: game.ate")
            return

        # Lưu tên script vào lịch sử combo (tránh trùng)
        existing = [self.combo_script.itemText(i)
                    for i in range(self.combo_script.count())]
        if script_name not in existing:
            self.combo_script.insertItem(0, script_name)

        # Truyền tên file thẳng vào — _to_api_path() trong AutoTouchManager
        # sẽ tự convert sang /scriptName cho API
        self._run_at_action(devices, "play", script_name)

    def _on_stop_script(self) -> None:
        devices = self._get_selected_devices()
        if not devices:
            QMessageBox.information(self, "Thông báo", "Chọn ít nhất một thiết bị.")
            return

        self._run_at_action(devices, "stop", "")

    def _run_at_action(
        self, devices: List[dict], action: str, script_name: str
    ) -> None:
        """Khởi động AutoTouchWorker để play / stop script."""
        if self._at_worker and self._at_worker.isRunning():
            self._at_worker.request_stop()
            self._at_worker.wait(1500)

        label = f"Chạy '{script_name}'" if action == "play" else "Dừng script"
        workers = self.spin_at_workers.value()
        self.lbl_status.setText(f"⏳ {label} → {len(devices)} thiết bị  (luồng: {workers})")

        self._at_worker = AutoTouchWorker(
            devices=devices,
            action=action,
            max_workers=workers,
            script_path=script_name,
        )
        self._at_worker.device_result_signal.connect(self._on_at_result)
        self._at_worker.finished_signal.connect(
            lambda ok, msg: self.lbl_status.setText(f"✔ {msg}")
        )
        self._at_worker.start()

    def _on_at_result(self, device_id: str, success: bool, msg: str) -> None:
        icon = "▶" if success else "❌"
        short = msg.splitlines()[0][:50] if msg else ""
        color = "#a6e3a1" if success else "#f38ba8"
        self._set_action_status(device_id, f"{icon} {short}", color)

    # ---------------------------------------------------------------
    # Check AT Status — kiểm tra is_playing trên nhiều thiết bị
    # ---------------------------------------------------------------

    def _on_check_at_all(self) -> None:
        """Kiểm tra AT status cho tất cả thiết bị."""
        devices = self.dm.get_all_devices()
        if not devices:
            QMessageBox.information(self, "Thông báo", "Chưa có thiết bị nào.")
            return
        self._start_at_status_check(devices)

    def _on_check_at_selected(self) -> None:
        """Kiểm tra AT status cho các thiết bị đang chọn."""
        devices = self._get_selected_devices()
        if not devices:
            QMessageBox.information(self, "Thông báo", "Chọn ít nhất một thiết bị.")
            return
        self._start_at_status_check(devices)

    def _auto_check_at_status(self) -> None:
        """Gọi từ QTimer — kiểm tra tất cả, không hiện dialog."""
        if self._status_worker and self._status_worker.isRunning():
            return   # lần trước chưa xong, bỏ qua tick này
        devices = self.dm.get_all_devices()
        if devices:
            self._start_at_status_check(devices, silent=True)

    def _start_at_status_check(
        self, devices: List[dict], silent: bool = False
    ) -> None:
        """
        Chạy AutoTouchWorker(action='status') song song.
        silent=True: không cập nhật lbl_status (dùng cho auto-refresh).
        """
        if self._status_worker and self._status_worker.isRunning():
            self._status_worker.request_stop()
            self._status_worker.wait(1000)

        if not silent:
            self.lbl_status.setText(
                f"📊 Đang kiểm tra AT status → {len(devices)} thiết bị..."
            )

        workers = min(self.spin_at_workers.value(), len(devices), 20)
        self._status_worker = AutoTouchWorker(
            devices=devices,
            action="status",
            max_workers=workers,
        )
        self._status_worker.device_result_signal.connect(self._on_at_status_result)
        if not silent:
            self._status_worker.finished_signal.connect(
                lambda ok, msg: self.lbl_status.setText("✔ Đã kiểm tra AT status xong")
            )
        self._status_worker.start()

    # ---------------------------------------------------------------
    # Public API: cho AutoTouch tab sync script name
    # ---------------------------------------------------------------

    def set_script_name(self, name: str) -> None:
        """
        AutoTouch tab có thể gọi method này để đồng bộ tên script
        sang ô Script AT trong tab Thiết Bị.
        """
        if not name:
            return
        self.combo_script.setCurrentText(name)
