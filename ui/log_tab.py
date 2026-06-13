"""
log_tab.py - Tab xem log realtime và lưu ra file
"""
from __future__ import annotations

import os
from datetime import datetime

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QTextCursor, QTextCharFormat
from PyQt6.QtWidgets import (
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollBar,
    QVBoxLayout,
    QWidget,
    QCheckBox,
)

from core.logger import logger


class LogTab(QWidget):
    """Tab hiển thị log realtime từ toàn bộ ứng dụng."""

    def __init__(self) -> None:
        super().__init__()
        self._auto_scroll = True
        self._line_count = 0
        self._max_lines = 5000
        self._build_ui()

    # ---------------------------------------------------------------
    # Build UI
    # ---------------------------------------------------------------

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        # --- Thanh điều khiển ---
        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(6)

        lbl_title = QLabel("📋 Log Realtime")
        lbl_title.setProperty("class", "title")

        self.btn_clear = QPushButton("🗑 Xóa log")
        self.btn_clear.setProperty("class", "secondary")
        self.btn_clear.setMaximumWidth(110)

        self.btn_save = QPushButton("💾 Lưu file")
        self.btn_save.setProperty("class", "secondary")
        self.btn_save.setMaximumWidth(110)

        self.btn_open_log = QPushButton("📂 Mở file log")
        self.btn_open_log.setProperty("class", "secondary")
        self.btn_open_log.setMaximumWidth(130)

        self.chk_auto_scroll = QCheckBox("Tự cuộn xuống")
        self.chk_auto_scroll.setChecked(True)

        self.lbl_count = QLabel("0 dòng")
        self.lbl_count.setProperty("class", "subtitle")

        ctrl_row.addWidget(lbl_title)
        ctrl_row.addStretch()
        ctrl_row.addWidget(self.chk_auto_scroll)
        ctrl_row.addWidget(self.lbl_count)
        ctrl_row.addWidget(self.btn_clear)
        ctrl_row.addWidget(self.btn_save)
        ctrl_row.addWidget(self.btn_open_log)
        layout.addLayout(ctrl_row)

        # --- Bộ lọc ---
        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)

        self.chk_debug = QCheckBox("DEBUG")
        self.chk_info = QCheckBox("INFO")
        self.chk_warning = QCheckBox("WARNING")
        self.chk_error = QCheckBox("ERROR")

        for chk in [self.chk_debug, self.chk_info, self.chk_warning, self.chk_error]:
            chk.setChecked(True)

        filter_row.addWidget(QLabel("Hiển thị:"))
        filter_row.addWidget(self.chk_debug)
        filter_row.addWidget(self.chk_info)
        filter_row.addWidget(self.chk_warning)
        filter_row.addWidget(self.chk_error)
        filter_row.addStretch()
        layout.addLayout(filter_row)

        # --- Log text area ---
        self.log_text = QPlainTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.log_text.setMaximumBlockCount(self._max_lines)
        font = QFont("Consolas", 11)
        if not font.exactMatch():
            font = QFont("Courier New", 11)
        self.log_text.setFont(font)
        self.log_text.setPlaceholderText("Log sẽ xuất hiện ở đây khi có hoạt động...")
        layout.addWidget(self.log_text)

        # --- Info bar ---
        info_row = QHBoxLayout()
        self.lbl_file_path = QLabel(f"📁 Log file: logs/tool.log")
        self.lbl_file_path.setProperty("class", "subtitle")
        info_row.addWidget(self.lbl_file_path)
        info_row.addStretch()
        layout.addLayout(info_row)

        # ---- Connect ----
        self.btn_clear.clicked.connect(self._on_clear)
        self.btn_save.clicked.connect(self._on_save)
        self.btn_open_log.clicked.connect(self._on_open_log_file)
        self.chk_auto_scroll.stateChanged.connect(
            lambda state: setattr(
                self, "_auto_scroll", state == Qt.CheckState.Checked.value
            )
        )

    # ---------------------------------------------------------------
    # Append log
    # ---------------------------------------------------------------

    def append_log(self, message: str) -> None:
        """Thêm một dòng log vào UI. Gọi được từ bất kỳ thread nào (signal-safe)."""
        # Filter theo level
        if "[DEBUG   ]" in message and not self.chk_debug.isChecked():
            return
        if "[INFO    ]" in message and not self.chk_info.isChecked():
            return
        if "[WARNING ]" in message and not self.chk_warning.isChecked():
            return
        if "[ERROR   ]" in message and not self.chk_error.isChecked():
            return

        self.log_text.appendPlainText(message)
        self._line_count += 1
        self.lbl_count.setText(f"{self._line_count} dòng")

        # Auto scroll
        if self._auto_scroll:
            scrollbar = self.log_text.verticalScrollBar()
            scrollbar.setValue(scrollbar.maximum())

    # ---------------------------------------------------------------
    # Actions
    # ---------------------------------------------------------------

    def _on_clear(self) -> None:
        self.log_text.clear()
        self._line_count = 0
        self.lbl_count.setText("0 dòng")
        logger.info("[LOG] Log UI đã được xóa")

    def _on_save(self) -> None:
        """Lưu nội dung log hiện tại ra file."""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_name = f"logs/log_export_{timestamp}.txt"

        path, _ = QFileDialog.getSaveFileName(
            self,
            "Lưu log",
            default_name,
            "Text Files (*.txt);;All Files (*)",
        )
        if not path:
            return

        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.log_text.toPlainText())
            logger.info(f"[LOG] Đã lưu log ra: {path}")
        except Exception as e:
            logger.error(f"[LOG] Lỗi lưu log: {e}")

    def _on_open_log_file(self) -> None:
        """Mở file log chính bằng Notepad."""
        log_file = os.path.abspath("logs/tool.log")
        if os.path.exists(log_file):
            import subprocess
            subprocess.Popen(["notepad.exe", log_file])
        else:
            from PyQt6.QtWidgets import QMessageBox
            QMessageBox.information(
                self, "Thông báo", f"File log chưa tồn tại:\n{log_file}"
            )
