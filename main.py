"""
main.py - Entry point của iPhone SSH Manager
Chạy: python main.py
Build exe: pyinstaller --onefile --windowed main.py
"""
import sys
import os

# Đảm bảo working directory là thư mục chứa main.py
# Quan trọng khi build exe bằng PyInstaller
if getattr(sys, "frozen", False):
    # Đang chạy từ exe PyInstaller
    os.chdir(os.path.dirname(sys.executable))
else:
    # Đang chạy từ source
    os.chdir(os.path.dirname(os.path.abspath(__file__)))

# Tạo thư mục cần thiết
os.makedirs("data", exist_ok=True)
os.makedirs("logs", exist_ok=True)

# Keep multiple noVNC renderers responsive instead of letting Chromium throttle
# pages when the window is partially covered or briefly loses focus.
_chromium_flags = {
    "--disable-background-timer-throttling",
    "--disable-backgrounding-occluded-windows",
    "--disable-renderer-backgrounding",
    "--enable-gpu-rasterization",
}
_existing_flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "").split()
os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = " ".join(
    dict.fromkeys([*_existing_flags, *_chromium_flags])
)

from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QFont, QIcon
from PyQt6.QtCore import Qt

# QtWebEngineWidgets PHẢI được import TRƯỚC khi tạo QApplication
try:
    from PyQt6.QtWebEngineWidgets import QWebEngineView as _QWebEngineView  # noqa: F401
except Exception:
    pass

# Import sau khi chdir để đảm bảo path đúng
from core.logger import logger
from core.app_info import APP_NAME, APP_VERSION
from ui.main_window import MainWindow


def main() -> None:
    """Khởi động ứng dụng."""
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    # QApplication phải được tạo trước mọi QObject (bao gồm LogEmitter)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setOrganizationName("JailbreakTool")

    # Dùng Fusion style để đồng nhất trên Windows
    app.setStyle("Fusion")

    # Font mặc định
    font = QFont("Segoe UI", 10)
    app.setFont(font)

    # Icon ứng dụng — hiện trên taskbar, title bar và Alt+Tab
    icon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico")
    if getattr(sys, "frozen", False):
        # Khi chạy từ exe, icon nằm cạnh exe
        icon_path = os.path.join(os.path.dirname(sys.executable), "icon.ico")
    if os.path.exists(icon_path):
        app.setWindowIcon(QIcon(icon_path))

    # Hiển thị cửa sổ chính
    window = MainWindow()
    window.show()

    logger.info("Ứng dụng sẵn sàng")
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
