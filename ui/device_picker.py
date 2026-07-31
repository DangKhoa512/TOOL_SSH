"""
device_picker.py - Widget chọn thiết bị dùng chung cho tất cả các tab.
Click vào bất kỳ đâu trên dòng để toggle chọn / bỏ chọn.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.device_manager import DeviceManager

# Màu trạng thái dùng chung
_BG_CHECKED   = QColor("#1e3a2f")
_BG_UNCHECKED = QColor("#1e1e2e")
_FG_NAME_ON   = QColor("#a6e3a1")
_FG_NAME_OFF  = QColor("#6c7086")
_FG_IP_ON     = QColor("#89b4fa")
_FG_IP_OFF    = QColor("#45475a")


def _natural_device_sort_key(device: dict) -> tuple:
    label = str(device.get("name") or device.get("ip") or "")
    natural = [
        (0, int(part)) if part.isdigit() else (1, part.casefold())
        for part in re.split(r"(\d+)", label)
        if part
    ]
    return (natural, str(device.get("ip", "")).casefold())


class DevicePicker(QWidget):
    """
    Widget chọn thiết bị với bảng click-to-toggle.

    Tín hiệu:
      selection_changed()  — phát mỗi khi user toggle 1 dòng

    Thuộc tính công khai:
      spin_workers  — QSpinBox số luồng song song (nếu show_workers=True)
    """

    selection_changed = pyqtSignal()

    def __init__(
        self,
        device_manager: DeviceManager,
        *,
        title: str = "📱 Chọn thiết bị",
        show_workers: bool = True,
        workers_range: tuple = (1, 20),
        workers_default: int = 3,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.dm = device_manager
        self._dev_rows: Dict[int, str] = {}   # row → device_id
        self._build_ui(title, show_workers, workers_range, workers_default)

    # ──────────────────────────────────────────────────────────────────
    # Build UI
    # ──────────────────────────────────────────────────────────────────

    def _build_ui(
        self,
        title: str,
        show_workers: bool,
        workers_range: tuple,
        workers_default: int,
    ) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        grp = QGroupBox(title)
        grp_layout = QVBoxLayout(grp)
        grp_layout.setSpacing(5)

        # --- Nút chọn nhanh ---
        btn_row = QHBoxLayout()
        self.btn_sel_all  = QPushButton("✔ Chọn tất")
        self.btn_sel_none = QPushButton("✕ Bỏ chọn")
        self.btn_sel_all.setProperty("class", "secondary")
        self.btn_sel_none.setProperty("class", "secondary")
        btn_row.addWidget(self.btn_sel_all)
        btn_row.addWidget(self.btn_sel_none)

        # --- Gợi ý ---
        lbl_hint = QLabel("Click vào dòng để chọn / bỏ chọn")
        lbl_hint.setProperty("class", "subtitle")

        # --- Bảng thiết bị ---
        self.table = QTableWidget()
        self.table.setColumnCount(2)
        self.table.setHorizontalHeaderLabels(["Tên thiết bị", "IP"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.table.setAlternatingRowColors(False)

        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)

        grp_layout.addLayout(btn_row)
        grp_layout.addWidget(lbl_hint)
        grp_layout.addWidget(self.table)

        # --- Luồng song song ---
        if show_workers:
            thr_row = QHBoxLayout()
            lbl_thr = QLabel("Luồng song song:")
            self.spin_workers = QSpinBox()
            self.spin_workers.setRange(*workers_range)
            self.spin_workers.setValue(workers_default)
            self.spin_workers.setToolTip("Số thiết bị xử lý cùng lúc")
            thr_row.addWidget(lbl_thr)
            thr_row.addWidget(self.spin_workers)
            thr_row.addStretch()
            grp_layout.addLayout(thr_row)
        else:
            self.spin_workers = None  # type: ignore

        root.addWidget(grp)

        # Kết nối
        self.btn_sel_all.clicked.connect(self.select_all)
        self.btn_sel_none.clicked.connect(self.deselect_all)
        self.table.cellClicked.connect(self._on_cell_clicked)

    # ──────────────────────────────────────────────────────────────────
    # Public API
    # ──────────────────────────────────────────────────────────────────

    def refresh(self) -> None:
        """Tải lại danh sách từ DeviceManager, giữ trạng thái check nếu IP trùng."""
        # Lưu IPs đang checked
        checked_ids = {
            self._dev_rows[r]
            for r in range(self.table.rowCount())
            if self._is_row_checked(r)
        }

        self.table.setRowCount(0)
        self._dev_rows.clear()

        sorted_devices = sorted(self.dm.get_all_devices(), key=_natural_device_sort_key)
        for row, dev in enumerate(sorted_devices):
            self._dev_rows[row] = dev["id"]
            self.table.insertRow(row)
            self.table.setRowHeight(row, 30)

            name_item = QTableWidgetItem(dev["name"])
            name_item.setData(Qt.ItemDataRole.UserRole, dev["id"])

            ip_item = QTableWidgetItem(dev["ip"])
            ip_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            self.table.setItem(row, 0, name_item)
            self.table.setItem(row, 1, ip_item)

            # Mặc định chọn; nếu trước đó unchecked thì giữ unchecked
            was_checked = (dev["id"] in checked_ids) if checked_ids else True
            self._set_row_checked(row, was_checked)

    def get_checked(self) -> List[dict]:
        """Trả về list device đang được chọn."""
        result = []
        for row in range(self.table.rowCount()):
            if not self._is_row_checked(row):
                continue
            dev_id = self._dev_rows.get(row)
            if dev_id:
                dev = self.dm.get_device(dev_id)
                if dev:
                    result.append(dev)
        return result

    def select_all(self) -> None:
        for row in range(self.table.rowCount()):
            self._set_row_checked(row, True)

    def deselect_all(self) -> None:
        for row in range(self.table.rowCount()):
            self._set_row_checked(row, False)

    # ──────────────────────────────────────────────────────────────────
    # Internal helpers
    # ──────────────────────────────────────────────────────────────────

    def _on_cell_clicked(self, row: int, _col: int) -> None:
        self._set_row_checked(row, not self._is_row_checked(row))
        self.selection_changed.emit()

    def _set_row_checked(self, row: int, checked: bool) -> None:
        name_item = self.table.item(row, 0)
        ip_item   = self.table.item(row, 1)
        if not name_item:
            return

        name_item.setData(Qt.ItemDataRole.UserRole + 1, checked)

        prefix   = "✔  " if checked else "○  "
        bg       = _BG_CHECKED   if checked else _BG_UNCHECKED
        fg_name  = _FG_NAME_ON   if checked else _FG_NAME_OFF
        fg_ip    = _FG_IP_ON     if checked else _FG_IP_OFF

        # Bỏ prefix cũ rồi gắn prefix mới
        raw = name_item.text().lstrip("✔○ ")
        name_item.setText(prefix + raw)
        name_item.setForeground(fg_name)
        name_item.setBackground(bg)

        if ip_item:
            ip_item.setForeground(fg_ip)
            ip_item.setBackground(bg)

    def _is_row_checked(self, row: int) -> bool:
        item = self.table.item(row, 0)
        return bool(item.data(Qt.ItemDataRole.UserRole + 1)) if item else False
