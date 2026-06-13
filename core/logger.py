"""
logger.py - Hệ thống logging toàn cục
Hỗ trợ ghi file log + emit signal ra UI theo thời gian thực
"""
import logging
import os
from logging.handlers import RotatingFileHandler
from PyQt6.QtCore import QObject, pyqtSignal

LOG_DIR = "logs"
LOG_FILE = os.path.join(LOG_DIR, "tool.log")


class LogEmitter(QObject):
    """
    Singleton Qt object dùng để phát signal log ra UI.
    Emit từ bất kỳ thread nào đều an toàn.
    """
    log_signal = pyqtSignal(str)  # (message)

    _instance = None

    @classmethod
    def instance(cls) -> "LogEmitter":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance


class _QtLogHandler(logging.Handler):
    """Custom handler chuyển log record -> Qt signal"""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            # Bỏ qua nếu QApplication chưa được tạo
            from PyQt6.QtWidgets import QApplication
            if QApplication.instance() is None:
                return
            msg = self.format(record)
            LogEmitter.instance().log_signal.emit(msg)
        except Exception:
            pass  # Không để handler crash app


def setup_logger(name: str = "iphone_tool") -> logging.Logger:
    """Tạo logger với file handler (rotation) + UI handler"""
    os.makedirs(LOG_DIR, exist_ok=True)

    logger = logging.getLogger(name)
    logger.setLevel(logging.DEBUG)

    # Tránh duplicate handlers khi gọi lại
    if logger.handlers:
        return logger

    formatter = logging.Formatter(
        "[%(asctime)s] [%(levelname)-8s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # --- File handler (rotating, tối đa 10MB x 5 file) ---
    file_handler = RotatingFileHandler(
        LOG_FILE,
        maxBytes=10 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    # --- Console handler ---
    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    # --- Qt UI handler ---
    qt_handler = _QtLogHandler()
    qt_handler.setLevel(logging.DEBUG)
    qt_handler.setFormatter(formatter)
    logger.addHandler(qt_handler)

    return logger


# Instance toàn cục dùng trong toàn bộ project
logger = setup_logger()
