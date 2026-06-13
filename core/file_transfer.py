"""
file_transfer.py - Wrapper cho việc upload file/thư mục với retry và validation
"""
import os
import time
from typing import Callable, Optional, Tuple

from core.logger import logger
from core.ssh_client import SSHClient


# Đường dẫn gợi ý cho rootless jailbreak
ROOTLESS_SUGGESTED_PATHS = [
    "/var/jb/Library/",
    "/var/jb/usr/bin/",
    "/var/jb/usr/lib/",
    "/var/mobile/Documents/",
    "/var/mobile/Downloads/",
    "/tmp/",
]

ROOTFUL_SUGGESTED_PATHS = [
    "/Library/",
    "/usr/bin/",
    "/usr/lib/",
    "/var/mobile/Documents/",
    "/var/mobile/Downloads/",
    "/tmp/",
]


def validate_local_path(path: str) -> Tuple[bool, str]:
    """Kiểm tra đường dẫn local hợp lệ."""
    if not path:
        return False, "Đường dẫn không được rỗng"
    if not os.path.exists(path):
        return False, f"Không tồn tại: {path}"
    return True, "OK"


def validate_remote_path(path: str) -> Tuple[bool, str]:
    """Kiểm tra đường dẫn remote hợp lệ và an toàn."""
    if not path:
        return False, "Đường dẫn remote không được rỗng"
    if not path.startswith("/"):
        return False, "Đường dẫn remote phải bắt đầu bằng /"
    # Ngăn path traversal
    if ".." in path.split("/"):
        return False, f"Đường dẫn nguy hiểm: {path}"
    return True, "OK"


class FileTransfer:
    """
    Quản lý việc upload file/thư mục với retry và progress tracking.
    Mỗi instance gắn với một SSHClient.
    """

    def __init__(self, ssh: SSHClient, max_retries: int = 3, retry_delay: float = 2.0):
        self.ssh = ssh
        self.max_retries = max_retries
        self.retry_delay = retry_delay

    def get_suggested_paths(self) -> list:
        """Trả về danh sách đường dẫn gợi ý phù hợp jailbreak type."""
        if self.ssh.jailbreak_type == "rootless":
            return ROOTLESS_SUGGESTED_PATHS
        return ROOTFUL_SUGGESTED_PATHS

    def upload_file(
        self,
        local_path: str,
        remote_path: str,
        progress_callback: Optional[Callable] = None,
    ) -> Tuple[bool, str]:
        """
        Upload một file với retry.
        progress_callback(percent, transferred_bytes, total_bytes)
        """
        ok, msg = validate_local_path(local_path)
        if not ok:
            return False, msg

        ok, msg = validate_remote_path(remote_path)
        if not ok:
            return False, msg

        for attempt in range(self.max_retries):
            try:
                success = self.ssh.upload_file(local_path, remote_path, progress_callback)
                if success:
                    return True, f"Upload thành công: {os.path.basename(local_path)}"
            except Exception as e:
                logger.warning(f"[FT] Lần {attempt+1}/{self.max_retries}: {e}")

            if attempt < self.max_retries - 1:
                logger.info(f"[FT] Retry sau {self.retry_delay}s...")
                time.sleep(self.retry_delay)

        return False, f"Thất bại sau {self.max_retries} lần thử"

    def upload_directory(
        self,
        local_dir: str,
        remote_dir: str,
        progress_callback: Optional[Callable] = None,
    ) -> Tuple[bool, str]:
        """
        Upload thư mục đệ quy với retry.
        progress_callback(overall_pct, file_idx, total_files, filename, file_pct)
        """
        ok, msg = validate_local_path(local_dir)
        if not ok:
            return False, msg

        ok, msg = validate_remote_path(remote_dir)
        if not ok:
            return False, msg

        if not os.path.isdir(local_dir):
            return False, "Không phải thư mục"

        for attempt in range(self.max_retries):
            try:
                success, result = self.ssh.upload_directory(
                    local_dir, remote_dir, progress_callback
                )
                if success:
                    return True, result
            except Exception as e:
                logger.warning(f"[FT] Lần {attempt+1}/{self.max_retries}: {e}")

            if attempt < self.max_retries - 1:
                time.sleep(self.retry_delay)

        return False, f"Thất bại sau {self.max_retries} lần thử"
