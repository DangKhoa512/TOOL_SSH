"""
lan_scan_tab.py - Tab quét mạng LAN tìm iPhone có SSH
"""
from __future__ import annotations

from typing import Dict, List, Optional

from PyQt6.QtCore import Qt, pyqtSignal, QPoint
from PyQt6.QtGui import QColor, QFont, QAction
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.device_manager import DeviceManager
from core.logger import logger
from core.lan_scanner import get_local_ip, get_subnet_ips
from core.lan_scan_worker import LanScanWorker


class LanScanTab(QWidget):
    """Tab quét LAN tìm iPhone jailbreak có SSH mở."""

    log_signal = pyqtSignal(str)
    devices_changed = pyqtSignal()   # phát khi thêm thiết bị vào danh sách
    viewphone_found = pyqtSignal(str, int)

    def __init__(self, device_manager: DeviceManager) -> None:
        super().__init__()
        self.dm = device_manager
        self._worker: Optional[LanScanWorker] = None
        # ip -> row index
        self._result_rows: Dict[str, int] = {}
        self._found_devices: List[dict] = []  # Thiết bị tìm thấy
        self._http_found_ips: set[str] = set()

        self._build_ui()
        self._auto_detect_network()

    # ---------------------------------------------------------------
    # Build UI
    # ---------------------------------------------------------------

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        # ---- Cấu hình scan ----
        grp_cfg = QGroupBox("⚙️ Cấu hình Scan")
        grp_cfg_layout = QHBoxLayout(grp_cfg)
        grp_cfg_layout.setSpacing(12)

        # IP range
        lbl_start = QLabel("IP bắt đầu:")
        self.ip_start = QLineEdit()
        self.ip_start.setPlaceholderText("192.168.1.1")
        self.ip_start.setMaximumWidth(140)

        lbl_end = QLabel("IP kết thúc:")
        self.ip_end = QLineEdit()
        self.ip_end.setPlaceholderText("192.168.1.254")
        self.ip_end.setMaximumWidth(140)

        lbl_port = QLabel("SSH Port:")
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(22)
        self.port_spin.setMaximumWidth(80)

        lbl_threads = QLabel("Luồng:")
        self.thread_spin = QSpinBox()
        self.thread_spin.setRange(10, 500)
        self.thread_spin.setValue(50)
        self.thread_spin.setToolTip(
            "Số luồng song song.\n"
            "50 = ổn định nhất trên Windows (tránh bị mất gói TCP).\n"
            "Tăng lên 100–150 nếu muốn quét nhanh hơn (có thể bỏ sót)."
        )
        self.thread_spin.setMaximumWidth(80)

        self.chk_try_auth = QCheckBox("Thử SSH auth (tự tìm password)")
        self.chk_try_auth.setChecked(True)
        self.chk_try_auth.setToolTip(
            "Thử kết nối SSH với các password phổ biến: alpine, 1234, 0000..."
        )

        grp_cfg_layout.addWidget(lbl_start)
        grp_cfg_layout.addWidget(self.ip_start)
        grp_cfg_layout.addWidget(lbl_end)
        grp_cfg_layout.addWidget(self.ip_end)
        grp_cfg_layout.addWidget(lbl_port)
        grp_cfg_layout.addWidget(self.port_spin)
        grp_cfg_layout.addWidget(lbl_threads)
        grp_cfg_layout.addWidget(self.thread_spin)
        grp_cfg_layout.addWidget(self.chk_try_auth)
        grp_cfg_layout.addStretch()
        layout.addWidget(grp_cfg)

        # ---- Thanh điều khiển ----
        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(8)

        self.btn_scan = QPushButton("🔍 Bắt đầu Scan LAN")
        self.btn_scan.setMinimumHeight(38)
        self.btn_scan.setProperty("class", "success")

        self.btn_stop = QPushButton("⏹ Dừng")
        self.btn_stop.setProperty("class", "danger")
        self.btn_stop.setEnabled(False)
        self.btn_stop.setMinimumHeight(38)

        self.btn_clear = QPushButton("🗑 Xóa kết quả")
        self.btn_clear.setProperty("class", "secondary")

        self.btn_add_selected = QPushButton("➕ Thêm đã chọn vào Thiết Bị")
        self.btn_add_selected.setProperty("class", "warning")
        self.btn_add_selected.setEnabled(False)

        self.btn_add_all = QPushButton("➕ Thêm tất cả")
        self.btn_add_all.setProperty("class", "secondary")
        self.btn_add_all.setEnabled(False)

        ctrl_row.addWidget(self.btn_scan)
        ctrl_row.addWidget(self.btn_stop)
        ctrl_row.addWidget(self.btn_clear)
        ctrl_row.addStretch()
        ctrl_row.addWidget(self.btn_add_selected)
        ctrl_row.addWidget(self.btn_add_all)
        layout.addLayout(ctrl_row)

        # ---- Progress ----
        prog_row = QHBoxLayout()
        self.lbl_status = QLabel("Sẵn sàng scan")
        self.lbl_status.setProperty("class", "subtitle")
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setMaximumHeight(16)
        prog_row.addWidget(self.lbl_status)
        prog_row.addWidget(self.progress_bar, 1)
        layout.addLayout(prog_row)

        # ---- Bảng kết quả ----
        grp_result = QGroupBox("📡 Kết quả Scan")
        grp_result_layout = QVBoxLayout(grp_result)

        self.result_table = QTableWidget()
        self.result_table.setColumnCount(6)
        self.result_table.setHorizontalHeaderLabels([
            "✓", "IP", "Port", "SSH Status", "Username", "Password"
        ])
        self.result_table.setAlternatingRowColors(True)
        # ExtendedSelection: Shift+click = range, Ctrl+click = individual
        self.result_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.result_table.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.result_table.verticalHeader().setVisible(False)
        self.result_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        # Chuột phải
        self.result_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.result_table.customContextMenuRequested.connect(self._show_context_menu)

        hdr = self.result_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.result_table.setColumnWidth(0, 30)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)

        grp_result_layout.addWidget(self.result_table)
        layout.addWidget(grp_result, 1)

        # ---- Info bar ----
        info_row = QHBoxLayout()
        self.lbl_found = QLabel("Tìm thấy: 0 thiết bị")
        self.lbl_found.setProperty("class", "subtitle")
        lbl_tip = QLabel(
            "💡 Shift+Click / Ctrl+Click để chọn nhiều dòng  |  "
            "Chuột phải → Thêm dòng đang chọn  |  "
            "Double-click để sửa trước khi thêm"
        )
        lbl_tip.setProperty("class", "subtitle")
        info_row.addWidget(self.lbl_found)
        info_row.addStretch()
        info_row.addWidget(lbl_tip)
        layout.addLayout(info_row)

        # ---- Kết nối ----
        self.btn_scan.clicked.connect(self._on_scan)
        self.btn_stop.clicked.connect(self._on_stop)
        self.btn_clear.clicked.connect(self._on_clear)
        self.btn_add_selected.clicked.connect(self._on_add_checked)
        self.btn_add_all.clicked.connect(self._on_add_all)
        self.result_table.doubleClicked.connect(self._on_edit_cell)

    # ---------------------------------------------------------------
    # Auto detect network
    # ---------------------------------------------------------------

    def _auto_detect_network(self) -> None:
        """Tự động điền IP range dựa trên mạng hiện tại."""
        try:
            local_ip = get_local_ip()
            parts = local_ip.split(".")
            if len(parts) == 4:
                prefix = ".".join(parts[:3])
                self.ip_start.setText(f"{prefix}.1")
                self.ip_end.setText(f"{prefix}.254")
                self.lbl_status.setText(
                    f"Mạng hiện tại: {local_ip} | Subnet: {prefix}.0/24"
                )
        except Exception:
            pass

    # ---------------------------------------------------------------
    # Parse IP range
    # ---------------------------------------------------------------

    def _parse_ip_range(self) -> List[str]:
        """Tạo danh sách IP từ start đến end."""
        start_str = self.ip_start.text().strip()
        end_str = self.ip_end.text().strip()

        if not start_str or not end_str:
            return []

        try:
            import ipaddress
            start = ipaddress.IPv4Address(start_str)
            end = ipaddress.IPv4Address(end_str)

            if start > end:
                start, end = end, start

            ips = []
            current = start
            while current <= end:
                ips.append(str(current))
                current += 1

            return ips
        except Exception as e:
            QMessageBox.warning(self, "Lỗi", f"IP range không hợp lệ: {e}")
            return []

    # ---------------------------------------------------------------
    # Scan
    # ---------------------------------------------------------------

    def _on_scan(self) -> None:
        ip_list = self._parse_ip_range()
        if not ip_list:
            return

        # Reset kết quả
        self._on_clear()
        self._set_busy(True)
        self.lbl_status.setText(f"Đang quét {len(ip_list)} địa chỉ IP...")
        self.progress_bar.setRange(0, len(ip_list))
        self.progress_bar.setValue(0)
        self.lbl_found.setText("Tìm thấy: 0 thiết bị")

        logger.info(f"[UI] Bắt đầu scan {len(ip_list)} IP (port {self.port_spin.value()})")

        self._worker = LanScanWorker(
            ip_list=ip_list,
            port=self.port_spin.value(),
            try_auth=self.chk_try_auth.isChecked(),
            scan_timeout=1.2,   # 1.2s ổn định hơn 0.8s, bắt được iPhone ngủ
            max_workers=self.thread_spin.value(),
        )
        self._worker.host_found_signal.connect(self._on_host_found)
        self._worker.http_found_signal.connect(self._on_http_found)
        self._worker.ssh_ok_signal.connect(self._on_ssh_ok)
        self._worker.progress_signal.connect(self._on_progress)
        self._worker.finished_signal.connect(self._on_scan_done)
        self._worker.start()

    def _on_stop(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.request_stop()
            self.lbl_status.setText("Đang dừng...")

    def _on_clear(self) -> None:
        self.result_table.setRowCount(0)
        self._result_rows.clear()
        self._found_devices.clear()
        self._http_found_ips.clear()
        self.lbl_found.setText("Tìm thấy: 0 thiết bị")
        self.progress_bar.setValue(0)
        self.btn_add_selected.setEnabled(False)
        self.btn_add_all.setEnabled(False)

    def _on_progress(self, scanned: int, total: int) -> None:
        self.progress_bar.setValue(scanned)
        pct = int(scanned * 100 / total) if total > 0 else 0
        self.lbl_status.setText(
            f"Đang quét: {scanned}/{total} ({pct}%) | Tìm thấy: {len(self._found_devices)}"
        )

    def _on_host_found(self, ip: str, port: int) -> None:
        """Thêm IP tìm thấy vào bảng."""
        if ip in self._result_rows:
            return

        row = self.result_table.rowCount()
        self.result_table.insertRow(row)
        self.result_table.setRowHeight(row, 32)
        self._result_rows[ip] = row

        # Checkbox
        chk_item = QTableWidgetItem()
        chk_item.setCheckState(Qt.CheckState.Checked)
        chk_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self.result_table.setItem(row, 0, chk_item)

        # IP
        ip_item = QTableWidgetItem(ip)
        ip_item.setForeground(QColor("#89b4fa"))
        self.result_table.setItem(row, 1, ip_item)

        # Port
        self.result_table.setItem(row, 2, QTableWidgetItem(str(port)))

        # SSH Status (chờ auth)
        status_item = QTableWidgetItem("🔍 Port mở")
        status_item.setForeground(QColor("#fab387"))
        self.result_table.setItem(row, 3, status_item)

        # Username / Password (chờ)
        self.result_table.setItem(row, 4, QTableWidgetItem("root"))
        self.result_table.setItem(row, 5, QTableWidgetItem("alpine"))

        # Lưu vào danh sách
        self._found_devices.append({
            "ip": ip, "port": port,
            "username": "root", "password": "alpine",
        })

        self.lbl_found.setText(f"Tìm thấy: {len(self._found_devices)} thiết bị")
        self.btn_add_selected.setEnabled(True)
        self.btn_add_all.setEnabled(True)

    def _on_http_found(self, ip: str, port: int) -> None:
        if ip in self._http_found_ips:
            return
        self._http_found_ips.add(ip)
        self.viewphone_found.emit(ip, port)

    def _on_ssh_ok(self, ip: str, port: int, username: str, password: str) -> None:
        """Cập nhật bảng khi SSH auth thành công."""
        row = self._result_rows.get(ip)
        if row is None:
            return

        # Status
        status_item = QTableWidgetItem("✅ SSH OK")
        status_item.setForeground(QColor("#a6e3a1"))
        self.result_table.setItem(row, 3, status_item)

        # Credentials
        self.result_table.setItem(row, 4, QTableWidgetItem(username))
        pwd_display = password if password else "(empty)"
        self.result_table.setItem(row, 5, QTableWidgetItem(pwd_display))

        # Cập nhật danh sách
        for dev in self._found_devices:
            if dev["ip"] == ip:
                dev["username"] = username
                dev["password"] = password
                break

    def _on_scan_done(self, success: bool, msg: str) -> None:
        self._set_busy(False)
        self.lbl_status.setText(
            f"✅ Hoàn tất! SSH: {len(self._found_devices)} | "
            f"HTTP 8000: {len(self._http_found_ips)}"
        )
        self.progress_bar.setValue(self.progress_bar.maximum())
        logger.info(f"[UI] Scan xong: {len(self._found_devices)} thiết bị")

    # ---------------------------------------------------------------
    # Thêm thiết bị
    # ---------------------------------------------------------------

    # ---------------------------------------------------------------
    # Context menu chuột phải
    # ---------------------------------------------------------------

    def _show_context_menu(self, pos: QPoint) -> None:
        """Hiện menu chuột phải tại vị trí click."""
        highlighted_rows = self._get_highlighted_rows()
        checked_rows = self._get_checked_rows()

        menu = QMenu(self)

        # Thêm dòng đang bôi đen (highlight)
        n_hl = len(highlighted_rows)
        act_add_hl = QAction(
            f"➕  Thêm {n_hl} dòng đang chọn (bôi đen)" if n_hl > 0
            else "➕  Thêm dòng đang chọn (bôi đen)",
            self
        )
        act_add_hl.setEnabled(n_hl > 0)
        act_add_hl.triggered.connect(lambda: self._add_devices(
            self._rows_to_devices(highlighted_rows)
        ))
        menu.addAction(act_add_hl)

        # Thêm dòng được tích ✓
        n_chk = len(checked_rows)
        act_add_chk = QAction(
            f"✓  Thêm {n_chk} dòng đang tích (✓)" if n_chk > 0
            else "✓  Thêm dòng đang tích (✓)",
            self
        )
        act_add_chk.setEnabled(n_chk > 0)
        act_add_chk.triggered.connect(lambda: self._add_devices(
            self._rows_to_devices(checked_rows)
        ))
        menu.addAction(act_add_chk)

        menu.addSeparator()

        # Tích tất cả dòng đang bôi đen
        act_check_hl = QAction(f"☑  Tích chọn {n_hl} dòng đang bôi đen", self)
        act_check_hl.setEnabled(n_hl > 0)
        act_check_hl.triggered.connect(
            lambda: self._set_rows_checked(highlighted_rows, True)
        )
        menu.addAction(act_check_hl)

        act_uncheck_hl = QAction(f"☐  Bỏ tích {n_hl} dòng đang bôi đen", self)
        act_uncheck_hl.setEnabled(n_hl > 0)
        act_uncheck_hl.triggered.connect(
            lambda: self._set_rows_checked(highlighted_rows, False)
        )
        menu.addAction(act_uncheck_hl)

        menu.addSeparator()
        act_check_all   = QAction("✔  Tích tất cả", self)
        act_uncheck_all = QAction("○  Bỏ tích tất cả", self)
        act_check_all.triggered.connect(
            lambda: self._set_rows_checked(range(self.result_table.rowCount()), True)
        )
        act_uncheck_all.triggered.connect(
            lambda: self._set_rows_checked(range(self.result_table.rowCount()), False)
        )
        menu.addAction(act_check_all)
        menu.addAction(act_uncheck_all)

        menu.exec(self.result_table.viewport().mapToGlobal(pos))

    def _get_highlighted_rows(self) -> List[int]:
        """Lấy danh sách row đang được bôi đen (select highlight)."""
        rows = sorted({idx.row() for idx in self.result_table.selectedIndexes()})
        return rows

    def _get_checked_rows(self) -> List[int]:
        """Lấy danh sách row đang được tích ✓ ở cột 0."""
        rows = []
        for row in range(self.result_table.rowCount()):
            chk = self.result_table.item(row, 0)
            if chk and chk.checkState() == Qt.CheckState.Checked:
                rows.append(row)
        return rows

    def _set_rows_checked(self, rows, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for row in rows:
            chk = self.result_table.item(row, 0)
            if chk:
                chk.setCheckState(state)

    def _rows_to_devices(self, rows: List[int]) -> List[dict]:
        """Chuyển list row index thành list device dict."""
        devices = []
        for row in rows:
            ip_item   = self.result_table.item(row, 1)
            port_item = self.result_table.item(row, 2)
            user_item = self.result_table.item(row, 4)
            pwd_item  = self.result_table.item(row, 5)
            if not ip_item:
                continue
            pwd = pwd_item.text() if pwd_item else "alpine"
            if pwd == "(empty)":
                pwd = ""
            devices.append({
                "ip":       ip_item.text(),
                "port":     int(port_item.text()) if port_item else 22,
                "username": user_item.text() if user_item else "root",
                "password": pwd,
            })
        return devices

    # ---------------------------------------------------------------
    # Thêm thiết bị (các hành động từ button)
    # ---------------------------------------------------------------

    def _on_add_checked(self) -> None:
        """Thêm các thiết bị được tích ✓ (cột 0)."""
        rows = self._get_checked_rows()
        if not rows:
            QMessageBox.information(self, "Thông báo",
                "Chưa tích chọn thiết bị nào.\n"
                "Tích ✓ ở cột đầu tiên, hoặc bôi đen + chuột phải để thêm.")
            return
        self._add_devices(self._rows_to_devices(rows))

    def _on_add_all(self) -> None:
        if not self._found_devices:
            return
        all_rows = list(range(self.result_table.rowCount()))
        self._add_devices(self._rows_to_devices(all_rows))

    def _add_devices(self, devices: List[dict]) -> None:
        added = 0
        skipped = 0
        existing_ips = {d["ip"] for d in self.dm.get_all_devices()}

        for dev in devices:
            if dev["ip"] in existing_ips:
                skipped += 1
                continue
            self.dm.add_device({
                "name": f"iPhone ({dev['ip']})",
                "ip": dev["ip"],
                "port": dev["port"],
                "username": dev["username"],
                "password": dev["password"],
                "jailbreak_type": "auto",
            })
            added += 1

        msg = f"Đã thêm {added} thiết bị."
        if skipped:
            msg += f" ({skipped} IP đã tồn tại, bỏ qua)"
        QMessageBox.information(self, "Hoàn tất", msg)
        logger.info(f"[UI] Thêm từ scan: {added} thiết bị")
        if added > 0:
            self.devices_changed.emit()   # thông báo device_tab refresh

    def _on_edit_cell(self, index) -> None:
        """Double-click để chỉnh sửa username/password."""
        row = index.row()
        col = index.column()
        if col in (4, 5):  # Username hoặc Password
            item = self.result_table.item(row, col)
            if item:
                self.result_table.editItem(item)

    # ---------------------------------------------------------------
    # Helpers
    # ---------------------------------------------------------------

    def _set_busy(self, busy: bool) -> None:
        self.btn_scan.setEnabled(not busy)
        self.btn_stop.setEnabled(busy)
        self.btn_clear.setEnabled(not busy)

    def refresh_devices(self) -> None:
        pass  # Không cần reload
