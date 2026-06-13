"""
worker.py - QThread workers để xử lý SSH không block UI
Dùng ThreadPoolExecutor để xử lý nhiều máy song song
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, List, Optional

from PyQt6.QtCore import QThread, pyqtSignal

from core.logger import logger
from core.ssh_client import SSHClient


# ===================================================================
# Worker cơ sở
# ===================================================================

class BaseWorker(QThread):
    """Base class cho tất cả worker thread."""

    log_signal = pyqtSignal(str)
    finished_signal = pyqtSignal(bool, str)

    def __init__(self, max_workers: int = 3) -> None:
        super().__init__()
        self.max_workers = max_workers
        self._stop_flag = False

    def request_stop(self) -> None:
        self._stop_flag = True

    def _log(self, msg: str) -> None:
        logger.info(msg)
        self.log_signal.emit(msg)


# ===================================================================
# Worker: Kiểm tra trạng thái online
# ===================================================================

class CheckOnlineWorker(BaseWorker):
    """Ping nhiều thiết bị song song để kiểm tra trạng thái."""

    # device_id, is_online
    device_status_signal = pyqtSignal(str, bool)

    def __init__(self, devices: List[dict]) -> None:
        super().__init__(max_workers=10)  # Ping nhanh nên dùng nhiều thread
        self.devices = devices

    def _check_device(self, device: dict) -> tuple:
        import socket
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(3)
            result = sock.connect_ex((device["ip"], int(device.get("port", 22))))
            sock.close()
            return device["id"], result == 0
        except Exception:
            return device["id"], False

    def run(self) -> None:
        self._log(f"Kiểm tra {len(self.devices)} thiết bị...")

        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = {
                executor.submit(self._check_device, dev): dev
                for dev in self.devices
                if not self._stop_flag
            }
            for future in as_completed(futures):
                if self._stop_flag:
                    break
                dev = futures[future]
                try:
                    device_id, online = future.result()
                    self.device_status_signal.emit(device_id, online)
                    status = "Online ✓" if online else "Offline ✗"
                    self._log(f"[PING] {dev['name']} ({dev['ip']}): {status}")
                except Exception as e:
                    self.device_status_signal.emit(dev["id"], False)
                    self._log(f"[PING] {dev['name']}: Lỗi - {e}")

        self.finished_signal.emit(True, "Kiểm tra hoàn tất")


# ===================================================================
# Worker: Upload file
# ===================================================================

class TransferWorker(BaseWorker):
    """Upload file/thư mục tới nhiều thiết bị."""

    # device_id, percent, status_text
    device_progress_signal = pyqtSignal(str, int, str)

    def __init__(
        self,
        devices: List[dict],
        local_path: str,
        remote_path: str,
        is_directory: bool = False,
        max_workers: int = 3,
    ) -> None:
        super().__init__(max_workers=max_workers)
        self.devices = devices
        self.local_path = local_path
        self.remote_path = remote_path
        self.is_directory = is_directory

    def _verify_remote(self, ssh: SSHClient, remote_path: str, is_directory: bool) -> tuple:
        """
        Xác nhận file/thư mục thực sự tồn tại trên thiết bị sau khi upload.
        Liệt kê thư mục chứa file để kiểm tra chắc chắn hơn.
        """
        try:
            remote_path = remote_path.replace("\\", "/")
            parts = remote_path.rstrip("/").split("/")

            if is_directory:
                # Kiểm tra thư mục tồn tại và đếm file bên trong
                out, err, code = ssh.run_command(
                    f"ls '{remote_path}/' 2>/dev/null | wc -l", timeout=10
                )
                if code == 0:
                    count = out.strip()
                    return True, f"{count} file trong {remote_path}"
                return False, f"Không tìm thấy thư mục {remote_path}"
            else:
                # Liệt kê thư mục cha và grep tên file — chắc chắn hơn check 1 file
                parent_dir = "/".join(parts[:-1]) or "/"
                filename = parts[-1]
                out, err, code = ssh.run_command(
                    f"ls -la '{parent_dir}/' 2>/dev/null | grep -F '{filename}'",
                    timeout=10,
                )
                if code == 0 and out.strip():
                    # Lấy dòng ls output (size + tên file)
                    line = out.strip().splitlines()[0]
                    fields = line.split()
                    size_str = fields[4] if len(fields) >= 5 else "?"
                    return True, f"{filename} ({size_str} bytes) trong {parent_dir}"

                # Fallback: thử stat trực tiếp
                _, _, code2 = ssh.run_command(
                    f"test -e '{remote_path}' && echo exists", timeout=10
                )
                if code2 == 0:
                    return True, f"File tồn tại: {remote_path}"

                return False, (
                    f"Không tìm thấy '{filename}' trong {parent_dir}/\n"
                    f"Kiểm tra bằng lệnh: ls -la '{parent_dir}/'"
                )
        except Exception as e:
            return False, str(e)

    def _transfer_to_device(self, device: dict) -> tuple:
        """Thực thi upload lên một thiết bị."""
        from core.file_transfer import FileTransfer

        dev_id = device["id"]
        dev_name = device["name"]

        self.device_progress_signal.emit(dev_id, 0, "Đang kết nối...")
        self._log(f"[UPLOAD] Bắt đầu tới {dev_name} ({device['ip']})")

        ssh = SSHClient(device)
        if not ssh.connect():
            self.device_progress_signal.emit(dev_id, -1, "Kết nối thất bại")
            return False, "Kết nối thất bại"

        try:
            ssh.detect_jailbreak_type()

            # ── RootHide: tự động phát hiện jbroot và remap đường dẫn ──────────
            # Files upload vào jbroot path sẽ hiển thị đúng trong Filza (RootHide)
            # và tất cả jailbreak app (AutoTouch, Sileo, …).
            actual_remote_path = self.remote_path
            jbroot = ssh.detect_roothide_jbroot()
            if jbroot:
                remapped = ssh.roothide_remap_path(self.remote_path)
                if remapped != self.remote_path:
                    actual_remote_path = remapped
                    self._log(
                        f"[UPLOAD] 🔍 RootHide jbroot: {jbroot}"
                    )
                    self._log(
                        f"[UPLOAD] 📂 Remap path: {self.remote_path}"
                        f"\n              → {actual_remote_path}"
                    )
                    self.device_progress_signal.emit(
                        dev_id, 1, f"🔍 RootHide → {actual_remote_path}"
                    )
            # ────────────────────────────────────────────────────────────────────

            transfer = FileTransfer(ssh)

            def progress(overall_pct, file_idx, total_files, filename, file_pct):
                if self._stop_flag:
                    return
                self.device_progress_signal.emit(
                    dev_id,
                    overall_pct,
                    f"[{file_idx}/{total_files}] {filename} ({file_pct}%)",
                )

            def single_progress(pct, b, t):
                if not self._stop_flag:
                    self.device_progress_signal.emit(
                        dev_id, pct, f"Uploading {pct}%..."
                    )

            if self.is_directory:
                success, msg = transfer.upload_directory(
                    self.local_path, actual_remote_path, progress
                )
            else:
                success, msg = transfer.upload_file(
                    self.local_path, actual_remote_path, single_progress
                )

            if success:
                self.device_progress_signal.emit(dev_id, 99, "Đang fix ownership...")
                chown_out, chown_err, chown_code = ssh.run_command(
                    f"chown -R mobile:mobile '{actual_remote_path}'", timeout=15
                )
                if chown_code != 0 and chown_err:
                    self._log(f"[UPLOAD] ⚠ {dev_name}: chown warning: {chown_err[:100]}")

                # Xác nhận qua SSH: kiểm tra file/thư mục thực sự tồn tại
                verify_ok, verify_msg = self._verify_remote(
                    ssh, actual_remote_path, self.is_directory
                )
                if verify_ok:
                    self.device_progress_signal.emit(
                        dev_id, 100, f"✓ Hoàn thành | {verify_msg}"
                    )
                    self._log(
                        f"[UPLOAD] ✓ {dev_name}: {msg} | Xác nhận: {verify_msg}"
                    )
                    # Ghi rõ đường dẫn thực tế để user biết vào đâu tìm file
                    if jbroot and actual_remote_path != self.remote_path:
                        self._log(
                            f"[UPLOAD] 📍 {dev_name}: File ở: {actual_remote_path}\n"
                            f"           (Filza: điều hướng tới đường dẫn trên)"
                        )
                else:
                    self.device_progress_signal.emit(
                        dev_id, -1,
                        f"✗ Upload xong nhưng không tìm thấy file: {verify_msg}"
                    )
                    self._log(
                        f"[UPLOAD] ✗ {dev_name}: Upload xong nhưng xác nhận thất bại: {verify_msg}"
                    )
            else:
                self.device_progress_signal.emit(dev_id, -1, f"✗ {msg}")
                self._log(f"[UPLOAD] ✗ {dev_name}: {msg}")

            return success, msg

        except Exception as e:
            self.device_progress_signal.emit(dev_id, -1, f"✗ Lỗi: {e}")
            self._log(f"[UPLOAD] ✗ {dev_name}: {e}")
            return False, str(e)
        finally:
            ssh.disconnect()

    def run(self) -> None:
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = {
                executor.submit(self._transfer_to_device, dev): dev
                for dev in self.devices
                if not self._stop_flag
            }
            for future in as_completed(futures):
                if self._stop_flag:
                    break
                try:
                    future.result()
                except Exception as e:
                    self._log(f"[UPLOAD] Unexpected error: {e}")

        self.finished_signal.emit(True, "Upload hoàn tất")


# ===================================================================
# Worker: Respring / Reboot
# ===================================================================

class CommandWorker(BaseWorker):
    """
    Chạy một hành động trên nhiều thiết bị.
    action: 'respring' | 'reboot_userspace' | 'reboot'

    Khi xác thực thất bại, tự động thử các mật khẩu phổ biến (FALLBACK_PASSWORDS).
    Nếu tìm được mật khẩu đúng → emit password_updated_signal để cập nhật vào DB.
    """

    # device_id, success, message
    device_result_signal = pyqtSignal(str, bool, str)
    # device_id, new_password — phát khi tìm được mật khẩu đúng khác với đã lưu
    password_updated_signal = pyqtSignal(str, str)

    # Mật khẩu thử khi xác thực thất bại (theo thứ tự ưu tiên)
    FALLBACK_PASSWORDS = ["1", "alpine", "0", "admin", "root", "1234", ""]

    def __init__(
        self,
        devices: List[dict],
        action: str,
        max_workers: int = 3,
    ) -> None:
        super().__init__(max_workers=max_workers)
        self.devices = devices
        self.action = action

    def _try_connect(self, device: dict):
        """
        Thử kết nối SSH với mật khẩu đã lưu, rồi fallback sang các mật khẩu phổ biến.
        Trả về (SSHClient đã connect, mật khẩu đã dùng) hoặc (None, None).
        """
        ssh = SSHClient(device)
        if ssh.connect():
            return ssh, device.get("password", "")

        # Auth thất bại — thử fallback
        tried = {device.get("password", "")}
        for pwd in self.FALLBACK_PASSWORDS:
            if pwd in tried:
                continue
            tried.add(pwd)
            test_dev = {**device, "password": pwd}
            test_ssh = SSHClient(test_dev)
            if test_ssh.connect():
                self._log(
                    f"[CMD] {device.get('name')} ({device.get('ip')}): "
                    f"✓ Kết nối bằng mật khẩu fallback '{pwd}'"
                )
                return test_ssh, pwd

        return None, None

    def _run_on_device(self, device: dict) -> tuple:
        dev_id  = device["id"]
        dev_name = device["name"]

        self._log(f"[CMD] {self.action} trên {dev_name}...")

        ssh, used_pwd = self._try_connect(device)
        if ssh is None:
            self.device_result_signal.emit(dev_id, False, "Kết nối thất bại (sai mật khẩu)")
            return False, "Kết nối thất bại"

        # Nếu phải dùng mật khẩu khác → báo để cập nhật DB
        if used_pwd != device.get("password", ""):
            self.password_updated_signal.emit(dev_id, used_pwd)

        try:
            ssh.detect_jailbreak_type()

            if self.action == "respring":
                success, msg = ssh.respring()
            elif self.action == "reboot_userspace":
                success, msg = ssh.reboot_userspace()
            elif self.action == "reboot":
                success, msg = ssh.reboot_device()
            else:
                success, msg = False, f"Action không xác định: {self.action}"

            self.device_result_signal.emit(dev_id, success, msg)
            self._log(f"[CMD] {dev_name}: {'✓' if success else '✗'} {msg}")
            return success, msg

        except Exception as e:
            self.device_result_signal.emit(dev_id, False, str(e))
            self._log(f"[CMD] {dev_name}: Lỗi - {e}")
            return False, str(e)
        finally:
            ssh.disconnect()

    def run(self) -> None:
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = {
                executor.submit(self._run_on_device, dev): dev
                for dev in self.devices
                if not self._stop_flag
            }
            for future in as_completed(futures):
                if self._stop_flag:
                    break
                try:
                    future.result()
                except Exception as e:
                    self._log(f"Unexpected error: {e}")

        self.finished_signal.emit(True, f"{self.action} hoàn tất")


# ===================================================================
# Worker: Lệnh tùy chỉnh
# ===================================================================

class CustomCommandWorker(BaseWorker):
    """Chạy lệnh shell tùy chỉnh trên nhiều thiết bị."""

    # device_id, stdout, stderr, exit_code
    device_result_signal = pyqtSignal(str, str, str, int)

    def __init__(
        self, devices: List[dict], command: str, max_workers: int = 3
    ) -> None:
        super().__init__(max_workers=max_workers)
        self.devices = devices
        self.command = command

    def _run_on_device(self, device: dict) -> None:
        dev_id = device["id"]
        dev_name = device["name"]

        self._log(f"[RUN] '{self.command}' trên {dev_name}...")
        ssh = SSHClient(device)

        if not ssh.connect():
            self.device_result_signal.emit(dev_id, "", "Kết nối thất bại", -1)
            return

        try:
            ssh.detect_jailbreak_type()
            out, err, code = ssh.run_command(self.command, timeout=60)
            self.device_result_signal.emit(dev_id, out, err, code)
            self._log(f"[RUN] {dev_name}: exit={code}")
        except Exception as e:
            self.device_result_signal.emit(dev_id, "", str(e), -1)
            self._log(f"[RUN] {dev_name}: Lỗi - {e}")
        finally:
            ssh.disconnect()

    def run(self) -> None:
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = {
                executor.submit(self._run_on_device, dev): dev
                for dev in self.devices
                if not self._stop_flag
            }
            for future in as_completed(futures):
                if self._stop_flag:
                    break
                try:
                    future.result()
                except Exception as e:
                    self._log(f"Unexpected error: {e}")

        self.finished_signal.emit(True, "Lệnh hoàn tất")


# ===================================================================
# Worker: Tweak / Repo / Package / Deb
# ===================================================================

class TweakWorker(BaseWorker):
    """
    Thực thi các hành động tweak trên nhiều thiết bị.
    action: 'add_repo' | 'remove_repo' | 'apt_update' |
            'install_packages' | 'install_deb'
    """

    # device_id, success, message
    device_result_signal = pyqtSignal(str, bool, str)

    def __init__(
        self,
        devices: List[dict],
        action: str,
        max_workers: int = 2,
        **kwargs,
    ) -> None:
        super().__init__(max_workers=max_workers)
        self.devices = devices
        self.action = action
        self.kwargs = kwargs  # repo_url, packages, deb_path...

    def _run_on_device(self, device: dict) -> None:
        from core.tweak_manager import TweakManager

        dev_id = device["id"]
        dev_name = device["name"]

        self._log(f"[TWK] '{self.action}' trên {dev_name}...")
        ssh = SSHClient(device)

        if not ssh.connect():
            self.device_result_signal.emit(dev_id, False, "Kết nối thất bại")
            return

        try:
            ssh.detect_jailbreak_type()
            tweak = TweakManager(ssh)

            def _cb(msg: str) -> None:
                self._log(f"[{dev_name}] {msg}")

            if self.action == "add_repo":
                run_update = self.kwargs.get("run_update", True)
                success, msg = tweak.add_repo(self.kwargs["repo_url"], _cb, run_update)

            elif self.action == "remove_repo":
                success, msg = tweak.remove_repo(self.kwargs["repo_url"], _cb)

            elif self.action == "apt_update":
                success, msg = tweak.apt_update(_cb)

            elif self.action == "install_packages":
                results = tweak.install_packages(self.kwargs["packages"], _cb)
                success = all(r[0] for r in results.values())
                lines = [
                    f"  {pkg}: {'✓ OK' if r[0] else '✗ FAIL'}"
                    for pkg, r in results.items()
                ]
                msg = "\n".join(lines)

            elif self.action == "install_deb":
                success, msg = tweak.install_deb(self.kwargs["deb_path"], _cb)

            else:
                success, msg = False, f"Action không xác định: {self.action}"

            self.device_result_signal.emit(dev_id, success, msg)
            self._log(f"[TWK] {dev_name}: {'✓' if success else '✗'}")

        except Exception as e:
            self.device_result_signal.emit(dev_id, False, str(e))
            self._log(f"[TWK] {dev_name}: Lỗi - {e}")
        finally:
            ssh.disconnect()

    def run(self) -> None:
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = {
                executor.submit(self._run_on_device, dev): dev
                for dev in self.devices
                if not self._stop_flag
            }
            for future in as_completed(futures):
                if self._stop_flag:
                    break
                try:
                    future.result()
                except Exception as e:
                    self._log(f"Unexpected error: {e}")

        self.finished_signal.emit(True, f"{self.action} hoàn tất")
