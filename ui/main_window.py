"""
main_window.py - Cửa sổ chính của ứng dụng
"""
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QFont, QIcon
from PyQt6.QtWidgets import (
    QApplication,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QStatusBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.device_manager import DeviceManager
from core.logger import logger, LogEmitter
from core.app_info import APP_VERSION
from core.updater import (
    UpdateWorker,
    is_newer_version,
    launch_installer,
    load_repository,
    save_repository,
)
from ui.device_tab import DeviceTab
from ui.transfer_tab import TransferTab
from ui.command_tab import CommandTab
from ui.tweak_tab import TweakTab
from ui.lan_scan_tab import LanScanTab
from ui.autotouch_tab import AutoTouchTab
from ui.tiktok_tab import TikTokTab
from ui.ai_image_tab import AIImageTab
from ui.viewphone_tab import ViewPhoneTab
from ui.log_tab import LogTab


APP_STYLESHEET = """
/* === Nền tổng thể === */
QMainWindow, QDialog {
    background-color: #1e1e2e;
}
QWidget {
    background-color: #1e1e2e;
    color: #cdd6f4;
    font-family: "Segoe UI", "Arial", sans-serif;
    font-size: 13px;
}

/* === Tab Bar === */
QTabWidget::pane {
    border: 1px solid #313244;
    background-color: #1e1e2e;
}
QTabBar::tab {
    background-color: #313244;
    color: #a6adc8;
    padding: 9px 18px;
    font-size: 13px;
    border-radius: 4px 4px 0 0;
    min-width: 120px;
}
QTabBar::tab:selected {
    background-color: #89b4fa;
    color: #1e1e2e;
    font-weight: bold;
}
QTabBar::tab:hover:!selected {
    background-color: #45475a;
    color: #cdd6f4;
}

/* === Buttons === */
QPushButton {
    background-color: #89b4fa;
    color: #1e1e2e;
    border: none;
    padding: 7px 16px;
    border-radius: 6px;
    font-weight: bold;
    font-size: 13px;
    min-height: 32px;
}
QPushButton:hover {
    background-color: #74c7ec;
}
QPushButton:pressed {
    background-color: #45475a;
    color: #cdd6f4;
}
QPushButton:disabled {
    background-color: #45475a;
    color: #6c7086;
}
QPushButton[class="danger"] {
    background-color: #f38ba8;
    color: #1e1e2e;
}
QPushButton[class="danger"]:hover {
    background-color: #eba0ac;
}
QPushButton[class="success"] {
    background-color: #a6e3a1;
    color: #1e1e2e;
}
QPushButton[class="success"]:hover {
    background-color: #94e2d5;
}
QPushButton[class="warning"] {
    background-color: #fab387;
    color: #1e1e2e;
}
QPushButton[class="warning"]:hover {
    background-color: #f9e2af;
}
QPushButton[class="secondary"] {
    background-color: #45475a;
    color: #cdd6f4;
}
QPushButton[class="secondary"]:hover {
    background-color: #585b70;
}

/* === Input === */
QLineEdit, QSpinBox, QComboBox {
    background-color: #313244;
    color: #cdd6f4;
    border: 1px solid #45475a;
    border-radius: 6px;
    padding: 6px 10px;
    font-size: 13px;
    min-height: 28px;
    selection-background-color: #89b4fa;
    selection-color: #1e1e2e;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {
    border-color: #89b4fa;
    outline: none;
}
QTextEdit, QPlainTextEdit {
    background-color: #181825;
    color: #cdd6f4;
    border: 1px solid #45475a;
    border-radius: 6px;
    padding: 6px;
    font-family: "Consolas", "Courier New", monospace;
    font-size: 12px;
    selection-background-color: #89b4fa;
    selection-color: #1e1e2e;
}

/* === ComboBox === */
QComboBox::drop-down {
    border: none;
    width: 24px;
}
QComboBox QAbstractItemView {
    background-color: #313244;
    color: #cdd6f4;
    selection-background-color: #89b4fa;
    selection-color: #1e1e2e;
    border: 1px solid #45475a;
}

/* === SpinBox === */
QSpinBox::up-button, QSpinBox::down-button {
    background-color: #45475a;
    border: none;
    width: 16px;
}

/* === Table / List === */
QTableWidget, QListWidget, QTreeWidget {
    background-color: #181825;
    color: #cdd6f4;
    border: 1px solid #45475a;
    border-radius: 6px;
    alternate-background-color: #1e1e2e;
    gridline-color: #313244;
    selection-background-color: #89b4fa;
    selection-color: #1e1e2e;
}
QTableWidget::item, QListWidget::item {
    padding: 4px 8px;
    border: none;
}
QTableWidget::item:hover, QListWidget::item:hover {
    background-color: #313244;
}
QTableWidget::item:selected, QListWidget::item:selected {
    background-color: #89b4fa;
    color: #1e1e2e;
}
QHeaderView::section {
    background-color: #313244;
    color: #89b4fa;
    padding: 7px 10px;
    border: none;
    border-right: 1px solid #45475a;
    font-weight: bold;
}

/* === GroupBox === */
QGroupBox {
    border: 1px solid #45475a;
    border-radius: 8px;
    margin-top: 14px;
    padding: 8px 6px 6px 6px;
    color: #89b4fa;
    font-weight: bold;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    top: -1px;
    padding: 2px 6px;
    background-color: #1e1e2e;
}

/* === ProgressBar === */
QProgressBar {
    border: 1px solid #45475a;
    border-radius: 5px;
    background-color: #313244;
    text-align: center;
    color: #cdd6f4;
    font-size: 11px;
    min-height: 18px;
}
QProgressBar::chunk {
    background-color: qlineargradient(
        x1:0, y1:0, x2:1, y2:0,
        stop:0 #89b4fa, stop:1 #74c7ec
    );
    border-radius: 4px;
}

/* === CheckBox === */
QCheckBox {
    color: #cdd6f4;
    spacing: 6px;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid #585b70;
    border-radius: 4px;
    background-color: #313244;
}
QCheckBox::indicator:checked {
    background-color: #89b4fa;
    border-color: #89b4fa;
    image: none;
}
QCheckBox::indicator:hover {
    border-color: #89b4fa;
}

/* === ScrollBar === */
QScrollBar:vertical {
    background-color: #181825;
    width: 10px;
    border-radius: 5px;
}
QScrollBar::handle:vertical {
    background-color: #585b70;
    border-radius: 5px;
    min-height: 24px;
}
QScrollBar::handle:vertical:hover {
    background-color: #89b4fa;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QScrollBar:horizontal {
    background-color: #181825;
    height: 10px;
    border-radius: 5px;
}
QScrollBar::handle:horizontal {
    background-color: #585b70;
    border-radius: 5px;
    min-width: 24px;
}

/* === Label === */
QLabel {
    color: #cdd6f4;
}
QLabel[class="title"] {
    font-size: 15px;
    font-weight: bold;
    color: #89b4fa;
}
QLabel[class="subtitle"] {
    color: #a6adc8;
    font-size: 12px;
}
QLabel[class="success"] {
    color: #a6e3a1;
    font-weight: bold;
}
QLabel[class="error"] {
    color: #f38ba8;
    font-weight: bold;
}
QLabel[class="warning"] {
    color: #fab387;
    font-weight: bold;
}

/* === StatusBar === */
QStatusBar {
    background-color: #181825;
    color: #89b4fa;
    border-top: 1px solid #313244;
    font-size: 12px;
    padding: 2px 8px;
}

/* === MessageBox === */
QMessageBox {
    background-color: #1e1e2e;
}
QMessageBox QLabel {
    color: #cdd6f4;
    font-size: 13px;
}

/* === Splitter === */
QSplitter::handle {
    background-color: #313244;
}
QSplitter::handle:horizontal {
    width: 3px;
}
QSplitter::handle:vertical {
    height: 3px;
}

/* === ToolTip === */
QToolTip {
    background-color: #313244;
    color: #cdd6f4;
    border: 1px solid #45475a;
    border-radius: 4px;
    padding: 4px 8px;
}

/* === Dialog buttons === */
QDialogButtonBox QPushButton {
    min-width: 80px;
}
"""


class MainWindow(QMainWindow):
    """Cửa sổ chính của ứng dụng iPhone SSH Manager."""

    def __init__(self) -> None:
        super().__init__()
        self.device_manager = DeviceManager()
        self._update_worker = None
        self._update_progress = None
        self._setup_ui()
        self._connect_signals()
        logger.info("=== iPhone SSH Manager khởi động ===")
        QTimer.singleShot(3500, lambda: self._check_for_updates(silent=True))

    # ---------------------------------------------------------------
    # Setup UI
    # ---------------------------------------------------------------

    def _setup_ui(self) -> None:
        self.setWindowTitle("📱 iPhone SSH Manager — Jailbreak Tool")
        self.setMinimumSize(1150, 780)
        self.resize(1280, 850)

        # Widget trung tâm
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Tab widget
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setTabPosition(QTabWidget.TabPosition.North)
        layout.addWidget(self.tabs)

        # Tạo các tab
        self.device_tab = DeviceTab(self.device_manager)
        self.transfer_tab = TransferTab(self.device_manager)
        self.command_tab = CommandTab(self.device_manager)
        self.tweak_tab = TweakTab(self.device_manager)
        self.lan_scan_tab = LanScanTab(self.device_manager)
        self.autotouch_tab  = AutoTouchTab(self.device_manager)
        self.tiktok_tab     = TikTokTab(self.device_manager)
        self.ai_image_tab   = AIImageTab()
        self.viewphone_tab  = ViewPhoneTab()
        self.log_tab        = LogTab()

        self.tabs.addTab(self.device_tab,    "📱  Thiết Bị")
        self.tabs.addTab(self.transfer_tab,  "📁  Truyền File")
        self.tabs.addTab(self.command_tab,   "⚡  Lệnh Nhanh")
        self.tabs.addTab(self.tweak_tab,     "🔧  Repo / Tweak")
        self.tabs.addTab(self.lan_scan_tab,  "📡  Scan LAN")
        self.tabs.addTab(self.autotouch_tab, "🤖  AutoTouch")
        self.tabs.addTab(self.tiktok_tab,    "🎵  TikTok")
        self.tabs.addTab(self.ai_image_tab,  "🖼  Tạo Ảnh AI")
        self.tabs.addTab(self.viewphone_tab, "📺  ViewPhone")
        self.tabs.addTab(self.log_tab,       "📋  Log")

        # Status bar
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.btn_update = QPushButton("⬇ Cập nhật")
        self.btn_update.setProperty("class", "secondary")
        self.btn_update.setToolTip("Kiểm tra bản mới trên GitHub Releases")
        self.btn_update.clicked.connect(
            lambda: self._check_for_updates(silent=False)
        )
        self.status_bar.addPermanentWidget(self.btn_update)
        self._update_status()

        # Style
        self.setStyleSheet(APP_STYLESHEET)

    def _connect_signals(self) -> None:
        """Kết nối tất cả signals."""
        # Log từ tất cả tab -> LogTab
        LogEmitter.instance().log_signal.connect(self.log_tab.append_log)

        # Khi tab thay đổi -> refresh device list trong tab mới
        self.tabs.currentChanged.connect(self._on_tab_changed)

        # Khi device list thay đổi -> update status bar
        self.device_tab.devices_changed.connect(self._update_status)
        self.device_tab.devices_changed.connect(self.transfer_tab.refresh_devices)
        self.device_tab.devices_changed.connect(self.command_tab.refresh_devices)
        self.device_tab.devices_changed.connect(self.tweak_tab.refresh_devices)
        self.device_tab.devices_changed.connect(self.autotouch_tab.refresh_devices)
        self.device_tab.devices_changed.connect(self.tiktok_tab.refresh_devices)

        # Khi đổi tên script ở tab AutoTouch → sync sang ô Script AT ở tab Thiết Bị
        self.autotouch_tab.edit_script_name.textChanged.connect(
            self.device_tab.set_script_name
        )

        # Khi LAN scan thêm thiết bị mới → refresh device_tab + status bar
        self.lan_scan_tab.devices_changed.connect(self.device_tab.refresh_table)
        self.lan_scan_tab.devices_changed.connect(self._update_status)
        self.lan_scan_tab.viewphone_found.connect(
            self._add_viewphone_from_lan
        )

    def _add_viewphone_from_lan(self, ip: str, port: int) -> None:
        name = ""
        for device in self.device_manager.get_all_devices():
            if str(device.get("ip", "")).strip() == ip:
                name = str(device.get("name", "")).strip()
                break
        self.viewphone_tab.add_lan_http_device(ip, port, name)

    def _on_tab_changed(self, index: int) -> None:
        """Refresh device list khi user chuyển tab."""
        if index == 0:
            # Luôn refresh bảng khi quay về tab Thiết Bị
            # (bắt kịp thiết bị thêm từ LAN scan hoặc import)
            self.device_tab.refresh_table()
        elif index == 1:
            self.transfer_tab.refresh_devices()
        elif index == 2:
            self.command_tab.refresh_devices()
        elif index == 3:
            self.tweak_tab.refresh_devices()
        elif index == 5:
            self.autotouch_tab.refresh_devices()
        elif index == 6:
            self.tiktok_tab.refresh_devices()

    def _update_status(self) -> None:
        count = self.device_manager.count
        self.status_bar.showMessage(
            f"Tổng cộng {count} thiết bị  |  "
            f"iPhone SSH Manager v{APP_VERSION}"
        )

    def _repository(self, allow_prompt: bool) -> str:
        repository = load_repository()
        if repository or not allow_prompt:
            return repository

        repository, accepted = QInputDialog.getText(
            self,
            "Cấu hình cập nhật",
            "Nhập GitHub repository theo dạng owner/repository:",
        )
        repository = repository.strip().strip("/")
        if not accepted or not repository:
            return ""
        if repository.count("/") != 1:
            QMessageBox.warning(
                self,
                "Cấu hình chưa đúng",
                "Repository phải có dạng owner/repository.",
            )
            return ""
        save_repository(repository)
        return repository

    def _check_for_updates(self, silent: bool = False) -> None:
        if self._update_worker and self._update_worker.isRunning():
            if not silent:
                QMessageBox.information(
                    self, "Cập nhật", "Đang kiểm tra hoặc tải bản cập nhật."
                )
            return

        repository = self._repository(allow_prompt=not silent)
        if not repository:
            return

        self.btn_update.setEnabled(False)
        self.btn_update.setText("Đang kiểm tra...")
        worker = UpdateWorker(repository, parent=self)
        self._update_worker = worker
        worker.checked.connect(
            lambda release: self._on_update_checked(release, silent)
        )
        worker.failed.connect(
            lambda message: self._on_update_failed(message, silent)
        )
        worker.finished.connect(self._on_update_worker_finished)
        worker.start()

    def _on_update_checked(self, release: dict, silent: bool) -> None:
        version = str(release.get("tag_name", "")).lstrip("v")
        if not version:
            self._on_update_failed("Release không có tag phiên bản", silent)
            return

        if not is_newer_version(version):
            if not silent:
                QMessageBox.information(
                    self,
                    "Cập nhật",
                    f"Bạn đang dùng phiên bản mới nhất v{APP_VERSION}.",
                )
            return

        notes = str(release.get("body", "")).strip()
        summary = notes[:700] + ("..." if len(notes) > 700 else "")
        message = (
            f"Có phiên bản mới v{version}.\n"
            f"Phiên bản hiện tại: v{APP_VERSION}.\n\n"
            "Dữ liệu trong data/ và logs/ sẽ được giữ nguyên."
        )
        if summary:
            message += f"\n\nNội dung cập nhật:\n{summary}"

        answer = QMessageBox.question(
            self,
            "Có bản cập nhật mới",
            message + "\n\nTải và cài đặt ngay?",
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._download_update(release)

    def _download_update(self, release: dict) -> None:
        repository = load_repository()
        self._update_progress = QProgressDialog(
            "Đang tải và xác minh bản cập nhật...",
            "",
            0,
            100,
            self,
        )
        self._update_progress.setWindowTitle("Cập nhật")
        self._update_progress.setCancelButton(None)
        self._update_progress.setAutoClose(False)
        self._update_progress.setValue(0)
        self._update_progress.show()

        worker = UpdateWorker(repository, release=release, parent=self)
        self._update_worker = worker
        worker.progress.connect(self._update_progress.setValue)
        worker.package_ready.connect(self._install_update)
        worker.failed.connect(
            lambda message: self._on_update_failed(message, False)
        )
        worker.finished.connect(self._on_update_worker_finished)
        worker.start()

    def _install_update(self, package_dir) -> None:
        if self._update_progress:
            self._update_progress.setValue(100)
            self._update_progress.close()
            self._update_progress = None
        try:
            launch_installer(package_dir)
        except Exception as exc:
            QMessageBox.critical(
                self, "Không thể cài cập nhật", str(exc)
            )
            return

        QMessageBox.information(
            self,
            "Cập nhật",
            "Tool sẽ đóng để cài bản mới và tự mở lại.\n"
            "data/ và logs/ được giữ nguyên.",
        )
        QApplication.quit()

    def _on_update_failed(self, message: str, silent: bool) -> None:
        logger.warning(f"[UPDATE] {message}")
        if self._update_progress:
            self._update_progress.close()
            self._update_progress = None
        if not silent:
            QMessageBox.warning(self, "Cập nhật thất bại", message)

    def _on_update_worker_finished(self) -> None:
        self.btn_update.setEnabled(True)
        self.btn_update.setText("⬇ Cập nhật")

    def closeEvent(self, event) -> None:
        logger.info("=== Ứng dụng đóng ===")
        self.tiktok_tab.shutdown()
        self.autotouch_tab.shutdown()
        self.ai_image_tab.shutdown()
        self.viewphone_tab.shutdown()
        event.accept()
