"""
transfer_tab.py - Tab upload file/thư mục lên nhiều iPhone
"""
from __future__ import annotations

import os
from typing import Dict, List, Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
    QHeaderView,
    QAbstractItemView,
)

from core.device_manager import DeviceManager
from core.logger import logger
from core.worker import TransferWorker
from ui.device_picker import DevicePicker


# Đường dẫn gợi ý nhanh
# Trên RootHide: worker tự động remap /var/mobile/… → jbroot path,
# nên chỉ cần nhập đường dẫn "logical" bình thường.
QUICK_PATHS = [
    # ── AutoTouch ──────────────────────────────────────────────
    "/var/mobile/Library/AutoTouch/Scripts/",
    "/var/mobile/Library/AutoTouch/",
    # ── General ────────────────────────────────────────────────
    "/var/mobile/Downloads/",
    "/var/mobile/Documents/",
    "/var/mobile/Media/",
    # ── Rootless / RootHide jb tools ───────────────────────────
    "/var/jb/Library/",
    "/var/jb/usr/bin/",
    "/var/jb/usr/lib/",
    "/var/jb/usr/share/",
    "/tmp/",
]


class TransferTab(QWidget):
    """Tab truyền file/thư mục lên nhiều thiết bị cùng lúc."""

    log_signal = pyqtSignal(str)

    def __init__(self, device_manager: DeviceManager) -> None:
        super().__init__()
        self.dm = device_manager
        self._worker: Optional[TransferWorker] = None
        # device_id -> row index trong progress table
        self._progress_rows: Dict[str, int] = {}
        self._build_ui()
        self.refresh_devices()

    # ---------------------------------------------------------------
    # Build UI
    # ---------------------------------------------------------------

    def _build_ui(self) -> None:
        main_layout = QHBoxLayout(self)
        main_layout.setContentsMargins(12, 12, 12, 12)
        main_layout.setSpacing(10)

        # ---- LEFT PANEL ----
        left = QWidget()
        left.setMaximumWidth(380)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(10)

        # --- Chọn file/thư mục ---
        grp_source = QGroupBox("📂 Nguồn (Source)")
        grp_source_layout = QVBoxLayout(grp_source)

        self.lbl_local_path = QLabel("Chưa chọn file/thư mục")
        self.lbl_local_path.setWordWrap(True)
        self.lbl_local_path.setProperty("class", "subtitle")
        self.lbl_local_path.setMinimumHeight(40)

        row_btns = QHBoxLayout()
        self.btn_file = QPushButton("📄 Chọn File")
        self.btn_dir = QPushButton("📁 Chọn Thư Mục")
        self.btn_file.setProperty("class", "secondary")
        self.btn_dir.setProperty("class", "secondary")
        row_btns.addWidget(self.btn_file)
        row_btns.addWidget(self.btn_dir)

        grp_source_layout.addWidget(self.lbl_local_path)
        grp_source_layout.addLayout(row_btns)
        left_layout.addWidget(grp_source)

        # --- Đường dẫn đích ---
        grp_dest = QGroupBox("📍 Đường dẫn đích trên thiết bị")
        grp_dest_layout = QVBoxLayout(grp_dest)

        self.combo_quick_path = QComboBox()
        self.combo_quick_path.setEditable(True)
        self.combo_quick_path.addItems(QUICK_PATHS)
        self.combo_quick_path.setCurrentText("/var/mobile/Library/AutoTouch/Scripts/")
        self.combo_quick_path.setToolTip(
            "Chọn hoặc nhập đường dẫn trên thiết bị\n"
            "RootHide: tự động remap sang jbroot path"
        )

        lbl_dest = QLabel("Đường dẫn đích (trên iPhone):")
        lbl_dest.setToolTip("RootHide: tự động remapped sang jbroot path")
        grp_dest_layout.addWidget(lbl_dest)
        grp_dest_layout.addWidget(self.combo_quick_path)
        left_layout.addWidget(grp_dest)

        # --- Tùy chọn ---
        grp_opts = QGroupBox("⚙️ Tùy chọn")
        grp_opts_layout = QHBoxLayout(grp_opts)

        lbl_threads = QLabel("Luồng song song:")
        self.spin_workers = QSpinBox()
        self.spin_workers.setRange(1, 10)
        self.spin_workers.setValue(3)
        self.spin_workers.setToolTip("Số thiết bị upload cùng lúc")

        grp_opts_layout.addWidget(lbl_threads)
        grp_opts_layout.addWidget(self.spin_workers)
        grp_opts_layout.addStretch()
        left_layout.addWidget(grp_opts)

        # --- Chọn thiết bị ---
        self.device_picker = DevicePicker(
            self.dm,
            title="📱 Chọn thiết bị",
            show_workers=False,
        )
        left_layout.addWidget(self.device_picker)

        # --- Nút Upload ---
        self.btn_upload = QPushButton("🚀 Bắt đầu Upload")
        self.btn_upload.setMinimumHeight(40)
        self.btn_upload.setProperty("class", "success")
        self.btn_stop = QPushButton("⏹ Dừng")
        self.btn_stop.setProperty("class", "danger")
        self.btn_stop.setEnabled(False)

        btn_row = QHBoxLayout()
        btn_row.addWidget(self.btn_upload)
        btn_row.addWidget(self.btn_stop)
        left_layout.addLayout(btn_row)

        main_layout.addWidget(left)

        # ---- RIGHT PANEL: Progress ----
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(8)

        lbl_progress = QLabel("📊 Tiến Trình Upload")
        lbl_progress.setProperty("class", "title")
        right_layout.addWidget(lbl_progress)

        # Bảng progress
        self.progress_table = QTableWidget()
        self.progress_table.setColumnCount(3)
        self.progress_table.setHorizontalHeaderLabels(["Thiết bị", "Tiến trình", "Trạng thái"])
        self.progress_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.progress_table.verticalHeader().setVisible(False)
        self.progress_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)

        hdr = self.progress_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.progress_table.setColumnWidth(1, 200)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)

        right_layout.addWidget(self.progress_table)

        # Status tổng
        self.lbl_overall = QLabel("Sẵn sàng upload")
        self.lbl_overall.setProperty("class", "subtitle")
        right_layout.addWidget(self.lbl_overall)

        main_layout.addWidget(right, 1)

        # ---- Kết nối signals ----
        self.btn_file.clicked.connect(self._on_pick_file)
        self.btn_dir.clicked.connect(self._on_pick_dir)
        self.btn_upload.clicked.connect(self._on_upload)
        self.btn_stop.clicked.connect(self._on_stop)

        # Lưu path đang chọn
        self._local_path: Optional[str] = None
        self._is_directory: bool = False

    # ---------------------------------------------------------------
    # Device list
    # ---------------------------------------------------------------

    def refresh_devices(self) -> None:
        self.device_picker.refresh()

    def _get_checked_devices(self) -> List[dict]:
        return self.device_picker.get_checked()

    # ---------------------------------------------------------------
    # File/Folder picker
    # ---------------------------------------------------------------

    def _on_pick_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Chọn file để upload", "", "All Files (*)")
        if path:
            self._local_path = path
            self._is_directory = False
            name = os.path.basename(path)
            size = os.path.getsize(path)
            size_str = self._format_size(size)
            self.lbl_local_path.setText(f"📄 {name}\n({path})\nKích thước: {size_str}")
            self.lbl_local_path.setToolTip(path)

    def _on_pick_dir(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Chọn thư mục để upload", "")
        if path:
            self._local_path = path
            self._is_directory = True
            name = os.path.basename(path)
            count = sum(len(files) for _, _, files in os.walk(path))
            self.lbl_local_path.setText(f"📁 {name}/\n({path})\nSố file: {count}")
            self.lbl_local_path.setToolTip(path)

    @staticmethod
    def _format_size(size: int) -> str:
        for unit in ["B", "KB", "MB", "GB"]:
            if size < 1024:
                return f"{size:.1f} {unit}"
            size /= 1024
        return f"{size:.1f} TB"

    # ---------------------------------------------------------------
    # Upload
    # ---------------------------------------------------------------

    def _build_progress_table(self, devices: List[dict]) -> None:
        """Chuẩn bị bảng progress cho các thiết bị."""
        self._progress_rows.clear()
        self.progress_table.setRowCount(len(devices))

        for i, dev in enumerate(devices):
            self._progress_rows[dev["id"]] = i
            self.progress_table.setRowHeight(i, 36)

            # Tên thiết bị
            name_item = QTableWidgetItem(f"{dev['name']} ({dev['ip']})")
            self.progress_table.setItem(i, 0, name_item)

            # Progress bar
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(0)
            bar.setFormat("%p%")
            self.progress_table.setCellWidget(i, 1, bar)

            # Status
            status_item = QTableWidgetItem("Chờ...")
            self.progress_table.setItem(i, 2, status_item)

    def _on_upload(self) -> None:
        # Kiểm tra
        if not self._local_path:
            QMessageBox.warning(self, "Lỗi", "Chưa chọn file/thư mục để upload!")
            return

        devices = self._get_checked_devices()
        if not devices:
            QMessageBox.warning(self, "Lỗi", "Chưa chọn thiết bị nào!")
            return

        remote_path = self.combo_quick_path.currentText().strip()
        if not remote_path:
            QMessageBox.warning(self, "Lỗi", "Chưa nhập đường dẫn đích!")
            return

        # Điều chỉnh remote path
        base_name = os.path.basename(self._local_path.rstrip("/\\"))
        if self._is_directory:
            # Thư mục: giữ tên folder ở đích
            # VD: D:/BACKUP_CODE -> /var/mobile/Media/BACKUP_CODE/
            remote_path = f"{remote_path.rstrip('/')}/{base_name}"
        else:
            # File đơn: ghép tên file vào đường dẫn đích
            remote_path = f"{remote_path.rstrip('/')}/{base_name}"

        # Chuẩn bị UI
        self._build_progress_table(devices)
        self.btn_upload.setEnabled(False)
        self.btn_stop.setEnabled(True)

        type_str = "📁 Thư mục" if self._is_directory else "📄 File"
        self.lbl_overall.setText(
            f"⏳ Đang upload {type_str} tới {len(devices)} thiết bị...\n"
            f"📍 Đích: {remote_path}"
        )

        logger.info(
            f"[UI] ===== BẮT ĐẦU UPLOAD ====="
        )
        logger.info(
            f"[UI] Local : {self._local_path}"
        )
        logger.info(
            f"[UI] Remote: {remote_path}"
        )
        logger.info(
            f"[UI] Loại  : {'thư mục' if self._is_directory else 'file đơn'}"
        )
        logger.info(
            f"[UI] Thiết bị: {len(devices)} máy | Luồng: {self.spin_workers.value()}"
        )

        # Khởi động worker
        self._worker = TransferWorker(
            devices=devices,
            local_path=self._local_path,
            remote_path=remote_path,
            is_directory=self._is_directory,
            max_workers=self.spin_workers.value(),
        )
        self._worker.device_progress_signal.connect(self._on_device_progress)
        self._worker.finished_signal.connect(self._on_upload_done)
        self._worker.start()

    def _on_stop(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.request_stop()
            self.lbl_overall.setText("Đang dừng...")
            logger.info("[UI] Người dùng dừng upload")

    def _on_device_progress(self, device_id: str, percent: int, status: str) -> None:
        """Cập nhật progress bar cho một thiết bị."""
        row = self._progress_rows.get(device_id)
        if row is None:
            return

        bar: QProgressBar = self.progress_table.cellWidget(row, 1)
        status_item = self.progress_table.item(row, 2)

        if bar:
            if percent < 0:
                # Lỗi
                bar.setValue(0)
                bar.setFormat("✗ Lỗi")
                bar.setStyleSheet("QProgressBar::chunk { background-color: #f38ba8; }")
            elif percent == 100:
                bar.setValue(100)
                bar.setFormat("✓ Done")
                bar.setStyleSheet("QProgressBar::chunk { background-color: #a6e3a1; }")
            else:
                bar.setValue(percent)
                bar.setFormat(f"{percent}%")
                bar.setStyleSheet("")

        if status_item:
            status_item.setText(status)

    def _on_upload_done(self, success: bool, msg: str) -> None:
        self.btn_upload.setEnabled(True)
        self.btn_stop.setEnabled(False)
        # Đếm kết quả từng thiết bị
        total = self.progress_table.rowCount()
        done_ok = 0
        done_fail = 0
        for row in range(total):
            bar = self.progress_table.cellWidget(row, 1)
            if bar:
                if bar.value() == 100:
                    done_ok += 1
                elif bar.value() < 0 or "Lỗi" in (bar.format() or ""):
                    done_fail += 1
                else:
                    done_fail += 1  # stuck / not 100 = fail

        icon = "✅" if done_fail == 0 else "⚠️"
        self.lbl_overall.setText(
            f"{icon} Hoàn tất: {done_ok}/{total} máy thành công\n"
            f"📋 Xem tab Log để biết đường dẫn chi tiết"
        )
        logger.info(f"[UI] ===== KẾT THÚC UPLOAD: {done_ok}/{total} thành công =====")
