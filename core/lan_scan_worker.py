"""
lan_scan_worker.py - Worker thread cho LAN scanner
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List

from PyQt6.QtCore import pyqtSignal

from core.worker import BaseWorker
from core.logger import logger


class LanScanWorker(BaseWorker):
    """
    Quét LAN tìm thiết bị có port SSH mở.
    Hỗ trợ thử SSH auth với password phổ biến.

    Lưu ý về độ ổn định:
    - max_workers mặc định 50 (không phải 100) để tránh Windows throttle TCP
    - scan_timeout mặc định 1.2s (không phải 0.8s) để bắt iPhone ngủ
    - check_port_open có retry × 2 để tránh mất gói
    - _scanned dùng Lock để tránh race condition
    """

    # ip, port
    host_found_signal = pyqtSignal(str, int)
    # ip, HTTP port
    http_found_signal = pyqtSignal(str, int)
    # ip, port, username, password
    ssh_ok_signal = pyqtSignal(str, int, str, str)
    # scanned_count, total
    progress_signal = pyqtSignal(int, int)

    def __init__(
        self,
        ip_list: List[str],
        port: int = 22,
        try_auth: bool = False,
        scan_timeout: float = 1.2,
        max_workers: int = 50,
    ) -> None:
        super().__init__(max_workers=max_workers)
        self.ip_list = ip_list
        self.port = port
        self.try_auth = try_auth
        self.scan_timeout = scan_timeout
        self._scanned = 0
        self._scanned_lock = threading.Lock()   # Fix race condition

    def _scan_one(self, ip: str) -> None:
        from core.lan_scanner import check_port_open, try_ssh_auth

        if self._stop_flag:
            return

        is_open = check_port_open(ip, self.port, self.scan_timeout)
        if self.port == 8000:
            http_open = is_open
        else:
            http_open = check_port_open(
                ip, 8000, min(self.scan_timeout, 0.7), retries=1
            )

        # Thread-safe counter
        with self._scanned_lock:
            self._scanned += 1
            current = self._scanned

        self.progress_signal.emit(current, len(self.ip_list))

        if http_open:
            self.http_found_signal.emit(ip, 8000)
            self._log(f"[SCAN] HTTP/noVNC: {ip}:8000")

        if is_open:
            self.host_found_signal.emit(ip, self.port)
            self._log(f"[SCAN] ✓ Tìm thấy: {ip}:{self.port}")

            if self.try_auth and not self._stop_flag:
                user, pwd = try_ssh_auth(ip, self.port)
                if user is not None:
                    self.ssh_ok_signal.emit(ip, self.port, user, pwd or "")
                    self._log(
                        f"[SCAN] 🔑 SSH OK: {ip} | user={user} | pwd={pwd or '(empty)'}"
                    )

    def run(self) -> None:
        total = len(self.ip_list)
        self._scanned = 0
        self._log(
            f"[SCAN] Bắt đầu quét {total} IP "
            f"(port={self.port}, timeout={self.scan_timeout}s, "
            f"threads={self.max_workers})..."
        )

        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = [
                executor.submit(self._scan_one, ip)
                for ip in self.ip_list
                if not self._stop_flag
            ]
            for future in as_completed(futures):
                if self._stop_flag:
                    break
                try:
                    future.result()
                except Exception:
                    pass

        self._log(f"[SCAN] Hoàn tất! Đã quét {self._scanned}/{total} địa chỉ.")
        self.finished_signal.emit(True, f"Quét xong {self._scanned} IP")


class AutoTouchWorker(BaseWorker):
    """
    Chạy hành động AutoTouch trên nhiều thiết bị song song.

    action:
      'play'   — GET /control/start_playing?path=<script_path>  (HTTP → SSH fallback)
      'stop'   — GET /control/stop_playing                       (HTTP → SSH fallback)
      'status' — GET /control/is_playing                         (HTTP → SSH curl fallback)

    Lý do cần SSH fallback cho status:
      AutoTouch HTTP server thường bind vào localhost:8080 nên máy Windows
      không kết nối được từ bên ngoài. Giải pháp: SSH vào thiết bị rồi
      chạy `curl localhost:8080/control/is_playing` ngay trên máy iPhone.
    """

    # device_id, success, message
    device_result_signal = pyqtSignal(str, bool, str)

    def __init__(
        self,
        devices: List[dict],
        action: str,
        max_workers: int = 5,
        **kwargs,
    ) -> None:
        super().__init__(max_workers=max_workers)
        self.devices = devices
        self.action = action
        self.kwargs = kwargs

    # ------------------------------------------------------------------ #
    # SSH fallback cho status check                                        #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _parse_at_http_body(text: str):
        """
        Parse JSON trong HTTP response của AutoTouch.
        Trả về True (đang chạy) / False (không chạy) / None (không parse được).
        """
        import json as _json
        if not text or "{" not in text:
            return None
        body = text[text.find("{"):]
        # Cắt đến hết object JSON đầu tiên
        try:
            data = _json.loads(body.strip())
            inner = data.get("data", {})
            playing = (
                inner.get("isPlaying", False) if isinstance(inner, dict)
                else data.get("isPlaying", False)
            )
            return bool(playing)
        except Exception:
            # Không parse JSON nhưng có "isPlaying":true trong raw text
            if "isPlaying" in text:
                if '"isPlaying":true' in text or "'isPlaying':true" in text:
                    return True
                if '"isPlaying":false' in text or "'isPlaying':false" in text:
                    return False
            return None

    @staticmethod
    def _check_status_via_ssh(device: dict):
        """
        SSH vào thiết bị để kiểm tra AT status qua 3 bước:

        1. bash /dev/tcp  — raw HTTP không cần tool, hoạt động kể cả khi
                            shell là sh (ta gọi bash -c '...')
        2. curl           — với PATH jailbreak đầy đủ (auto-detect rootless/rootful)
        3. nc -z          — chỉ kiểm tra port 8080 có mở không:
                            • Port ĐÓNG  → AT server không chạy → ⏸ Không chạy
                            • Port MỞ   → AT server đang chạy; nếu không đọc được
                              HTTP response → server bận (đang thực thi script) → ▶ Đang chạy

        Lý do tại sao HTTP timeout khi đang chạy:
          AutoTouch dùng single-thread HTTP server; khi đang thực thi touch/delay
          nặng, server bị block và không thể respond kịp thời.
          nc -z chỉ check TCP handshake (không đợi response) → vẫn thành công.
        """
        import json as _json
        from core.ssh_client import SSHClient

        ssh = SSHClient(device)
        if not ssh.connect():
            return False, "SSH offline"

        try:
            parse = AutoTouchWorker._parse_at_http_body

            # ── Bước 1: bash /dev/tcp raw HTTP (không cần curl/wget) ──────
            # Dùng bash -c '...' để chắc chắn có /dev/tcp dù shell mặc định là sh
            out1, _, _ = ssh.run_command(
                r"bash -c '"
                r"exec 3<>/dev/tcp/127.0.0.1/8080 2>/dev/null || exit 2;"
                r"printf \"GET /control/is_playing HTTP/1.0\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n\" >&3;"
                r"head -c 512 <&3 2>/dev/null;"
                r"exec 3>&-"
                r"' 2>/dev/null",
                timeout=8,
                use_path_prefix=False,
            )
            result1 = parse(out1)
            if result1 is not None:
                return True, "▶ Đang chạy" if result1 else "⏸ Không chạy"

            # ── Bước 2: curl với PATH jailbreak đầy đủ ───────────────────
            # use_path_prefix=True (mặc định) → tự thêm /var/jb/usr/bin vào PATH
            out2, _, _ = ssh.run_command(
                "curl -s --connect-timeout 3 --max-time 5 "
                "'http://127.0.0.1:8080/control/is_playing' 2>/dev/null",
                timeout=8,
            )
            result2 = parse(out2)
            if result2 is not None:
                return True, "▶ Đang chạy" if result2 else "⏸ Không chạy"

            # ── Bước 3: nc -z — chỉ check TCP handshake, không đợi response ──
            # nc -z thành công nghĩa là port 8080 đang có server lắng nghe.
            # Nếu bước 1+2 fail nhưng port MỞ → server bận (script đang chạy).
            _, _, nc_code = ssh.run_command(
                "nc -z -w2 127.0.0.1 8080 2>/dev/null",
                timeout=5,
                use_path_prefix=False,
            )
            if nc_code == 0:
                # Port mở → AT server đang hoạt động nhưng bận → đang chạy script
                return True, "▶ Đang chạy"

            # Port đóng hoàn toàn → AT server không chạy
            return True, "⏸ Không chạy"

        except Exception as e:
            return False, f"SSH err: {str(e)[:40]}"
        finally:
            ssh.disconnect()

    # ------------------------------------------------------------------ #
    # Main dispatcher                                                       #
    # ------------------------------------------------------------------ #

    def _run_on_device(self, device: dict) -> None:
        from core.autotouch import AutoTouchManager

        dev_id = device["id"]
        dev_name = device["name"]

        self._log(f"[AT] '{self.action}' → {dev_name} ({device['ip']})")

        # AutoTouchManager chỉ cần ip từ ssh.device cho HTTP calls
        class _MinimalSSH:
            def __init__(self, dev):
                self.device = dev

        at = AutoTouchManager(_MinimalSSH(device))

        try:
            if self.action == "play":
                script_path = self.kwargs.get("script_path", "")
                ok, msg = at.play_http(script_path)

            elif self.action == "stop":
                script_path = self.kwargs.get("script_path", "")
                ok, msg = at.stop_http(script_path)

            elif self.action == "status":
                # ── Thử HTTP trực tiếp (nhanh, không cần SSH) ────────
                ok, msg = at.get_status()

                if not ok:
                    # ── HTTP từ Windows bị block → SSH fallback ───────
                    self._log(
                        f"[AT] {dev_name}: HTTP thất bại ({msg[:60]}), "
                        f"thử SSH curl localhost..."
                    )
                    ok, msg = self._check_status_via_ssh(device)

            else:
                ok, msg = False, f"Action không xác định: {self.action}"

        except Exception as e:
            ok, msg = False, str(e)

        self.device_result_signal.emit(dev_id, ok, msg)
        self._log(f"[AT] {dev_name}: {'✓' if ok else '✗'} {msg[:120]}")

    def run(self) -> None:
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = [
                executor.submit(self._run_on_device, dev)
                for dev in self.devices
                if not self._stop_flag
            ]
            for future in as_completed(futures):
                if self._stop_flag:
                    break
                try:
                    future.result()
                except Exception as e:
                    self._log(f"Unexpected error: {e}")

        self.finished_signal.emit(True, f"{self.action} hoàn tất trên {len(self.devices)} thiết bị")
