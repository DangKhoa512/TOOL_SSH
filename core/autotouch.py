"""
autotouch.py - Quản lý AutoTouch trên iPhone jailbreak
API chính xác theo tài liệu AutoTouch:
  Play:   GET /control/start_playing?path=/scriptPath
  Stop:   GET /control/stop_playing
  Status: GET /control/is_playing
"""
import json
import os
import urllib.request
import urllib.error
import urllib.parse
from typing import List, Optional, Tuple

from core.logger import logger
from core.ssh_client import SSHClient

# Thư mục script mặc định
AT_SCRIPTS_DIR = "/var/mobile/Library/AutoTouch/Scripts"
AT_HTTP_PORT = 8080
HTTP_TIMEOUT = 8


class AutoTouchManager:
    """
    Quản lý AutoTouch trên một thiết bị qua HTTP API (port 8080).
    SSH chỉ dùng khi upload file.

    Tài liệu API AutoTouch:
      GET /control/start_playing?path=<script_path>
      GET /control/stop_playing
      GET /control/is_playing
    """

    def __init__(self, ssh: SSHClient) -> None:
        self.ssh = ssh
        self.ip = ssh.device.get("ip", "")

    # ---------------------------------------------------------------
    # Low-level HTTP helpers
    # ---------------------------------------------------------------

    def _http_get(self, endpoint: str, params: dict = None) -> Tuple[bool, str]:
        """
        Gửi GET request tới AutoTouch HTTP API.

        QUAN TRỌNG: Dùng quote(safe='/') thay vì urlencode() mặc định —
        urlencode() encode cả dấu '/' → '%2F' khiến AutoTouch không nhận
        được đường dẫn đúng (path=%2Fvar%2F... thay vì path=/var/...).
        """
        url = f"http://{self.ip}:{AT_HTTP_PORT}{endpoint}"
        if params:
            # Giữ nguyên '/' trong value (đường dẫn iOS)
            parts = [
                f"{urllib.parse.quote(str(k), safe='')}="
                f"{urllib.parse.quote(str(v), safe='/')}"
                for k, v in params.items()
            ]
            url += "?" + "&".join(parts)

        logger.debug(f"[AT] GET {url}")
        try:
            req = urllib.request.Request(url, method="GET")
            req.add_header("User-Agent", "iPhoneSSHManager/1.0")
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                logger.debug(f"[AT] Response ({resp.status}): {body[:300]}")
                return True, body
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace") if e.fp else ""
            logger.warning(f"[AT] HTTPError {e.code}: {body[:200]}")
            return False, f"HTTP {e.code}: {e.reason} — {body[:120]}"
        except urllib.error.URLError as e:
            logger.warning(f"[AT] URLError: {e.reason}")
            return False, f"Không kết nối HTTP API (port {AT_HTTP_PORT}): {e.reason}"
        except Exception as e:
            logger.warning(f"[AT] Error: {e}")
            return False, str(e)

    # ---------------------------------------------------------------
    # Play script
    # ---------------------------------------------------------------

    @staticmethod
    def _to_api_path(script_path: str) -> str:
        """
        Chuyển đổi script_path sang dạng API AutoTouch chấp nhận.

        Theo tài liệu AutoTouch:
            GET /control/start_playing?path=/scriptPath
        path là đường dẫn TƯƠNG ĐỐI so với thư mục Scripts, bắt đầu bằng '/'.

        Ví dụ:
            /var/mobile/Library/AutoTouch/Scripts/game.ate  →  /game.ate
            /var/mobile/Library/AutoTouch/Scripts/sub/g.ate →  /sub/g.ate
            game.ate                                         →  /game.ate
            /game.ate                                        →  /game.ate
        """
        # Nếu chứa AT_SCRIPTS_DIR, bóc phần đó ra
        if AT_SCRIPTS_DIR in script_path:
            rel = script_path[script_path.index(AT_SCRIPTS_DIR) + len(AT_SCRIPTS_DIR):]
        else:
            rel = script_path

        # Đảm bảo có '/' đứng đầu
        if not rel.startswith("/"):
            rel = "/" + rel

        return rel

    def play_http(self, script_path: str) -> Tuple[bool, str]:
        """
        Chạy script qua HTTP API.
        Endpoint: GET /control/start_playing?path=/scriptName
        path là tên file tương đối (không cần full path), VD: /game.ate
        Response thành công: {"status": "success"}
        Response lỗi:       {"status": "fail", "info": "..."}
        """
        fname    = os.path.basename(script_path)
        api_path = self._to_api_path(script_path)   # /game.ate
        logger.info(
            f"[AT] play_http → {self.ip}:{AT_HTTP_PORT}"
            f"  api_path={api_path}  (original: {script_path})"
        )

        ok, body = self._http_get("/control/start_playing", {"path": api_path})

        if ok:
            try:
                data = json.loads(body)
                status = data.get("status", "")
                info   = data.get("info",   "").strip()
                if status == "success":
                    logger.info(f"[AT] ✅ Playing: {fname}")
                    return True, f"▶ Playing: {fname}"
                else:
                    # Dịch các lỗi phổ biến của AutoTouch
                    info_lower = info.lower()
                    if "doesn't exist" in info_lower or "not exist" in info_lower:
                        hint = (
                            f"Script không tồn tại: {script_path}\n"
                            "→ Upload script lên thiết bị trước (tab Truyền File)\n"
                            "→ Hoặc bấm 🔍 trong tab Thiết Bị để xem script đang có"
                        )
                        logger.warning(f"[AT] ❌ Script not found: {script_path}")
                        return False, hint
                    logger.warning(f"[AT] ❌ AutoTouch error: {info or body}")
                    return False, f"AutoTouch lỗi: {info or body}"
            except Exception:
                # Body không phải JSON — HTTP 200 = thành công
                logger.info(f"[AT] ✅ Playing (non-JSON): {fname}")
                return True, f"▶ Playing: {fname} | {body[:80]}"

        logger.error(f"[AT] ❌ HTTP fail: {body}")
        return False, f"HTTP API lỗi: {body}"

    def play_ssh(self, script_path: str, progress_callback=None) -> Tuple[bool, str]:
        """Fallback chạy script qua SSH (khi HTTP API không dùng được)."""
        if progress_callback:
            progress_callback(f"Chạy script via SSH: {os.path.basename(script_path)}")

        cmds = [
            f"autotouch play '{script_path}'",
            f"/usr/local/autotouch/autotouch play '{script_path}'",
            f"/var/jb/usr/local/autotouch/autotouch play '{script_path}'",
        ]
        for cmd in cmds:
            out, err, code = self.ssh.run_command(cmd, timeout=10)
            if code == 0:
                return True, f"▶ Playing via SSH: {os.path.basename(script_path)}"

        return False, "Không thể chạy script qua SSH lẫn HTTP API"

    def play(self, script_path: str, progress_callback=None) -> Tuple[bool, str]:
        """Chạy script — ưu tiên HTTP API, fallback SSH."""
        if progress_callback:
            progress_callback(f"Đang chạy: {os.path.basename(script_path)}")
        ok, msg = self.play_http(script_path)
        if ok:
            return True, msg
        logger.warning(f"[AT] HTTP play thất bại ({msg}), thử SSH...")
        return self.play_ssh(script_path, progress_callback)

    # ---------------------------------------------------------------
    # Stop script
    # ---------------------------------------------------------------

    def stop_http(self, script_path: str = "") -> Tuple[bool, str]:
        """
        Dừng script qua HTTP API.
        Endpoint: GET /control/stop_playing  (không cần path parameter)
        Response thành công: {"status": "success"}
        Response lỗi:       {"status": "fail", "info": "..."}
        """
        logger.info(f"[AT] stop_http → {self.ip}:{AT_HTTP_PORT}")
        ok, body = self._http_get("/control/stop_playing")
        if ok:
            try:
                data = json.loads(body)
                status = data.get("status", "")
                info = data.get("info", "")
                if status == "success":
                    return True, "⏹ Đã dừng script"
                else:
                    return False, f"AutoTouch lỗi: {info or body}"
            except Exception:
                return True, f"⏹ Đã dừng | {body}"
        return False, f"Không kết nối được HTTP API: {body}"

    def stop_ssh(self) -> Tuple[bool, str]:
        """Fallback dừng script qua SSH."""
        cmds = [
            "autotouch stop",
            "/usr/local/autotouch/autotouch stop",
            "killall -9 autotouch 2>/dev/null; true",
        ]
        for cmd in cmds:
            out, err, code = self.ssh.run_command(cmd, timeout=5)
            if code == 0:
                return True, "⏹ Đã dừng via SSH"
        return True, "⏹ Đã gửi lệnh dừng (SSH)"

    def stop(self, script_path: str = "") -> Tuple[bool, str]:
        """Dừng script — ưu tiên HTTP, fallback SSH."""
        ok, msg = self.stop_http(script_path)
        if ok:
            return True, msg
        return self.stop_ssh()

    # ---------------------------------------------------------------
    # Status / Is playing
    # ---------------------------------------------------------------

    def get_status(self) -> Tuple[bool, str]:
        """
        Lấy trạng thái AutoTouch.
        Endpoint: GET /control/is_playing
        Response: {"status": "success", "data": {"isPlaying": true/false}}
        """
        ok, body = self._http_get("/control/is_playing")
        if ok:
            try:
                data = json.loads(body)
                status = data.get("status", "")
                inner = data.get("data", {})
                is_playing = inner.get("isPlaying", False) if isinstance(inner, dict) else False
                state_str = "▶ Đang chạy" if is_playing else "⏸ Không chạy"
                return True, state_str
            except Exception:
                return True, body
        return False, f"Không kết nối được HTTP API: {body}"

    # ---------------------------------------------------------------
    # Danh sách script
    # ---------------------------------------------------------------

    def list_scripts_ssh(self) -> List[str]:
        """Lấy danh sách script qua SSH."""
        out, err, code = self.ssh.run_command(
            f"find '{AT_SCRIPTS_DIR}' -maxdepth 3 "
            f"\\( -name '*.lua' -o -name '*.ate' -o -name '*.at' \\) 2>/dev/null | sort",
            use_path_prefix=False,
        )
        if code == 0 and out:
            return [s.strip() for s in out.splitlines() if s.strip()]
        return []

    # ---------------------------------------------------------------
    # Upload script (SSH)
    # ---------------------------------------------------------------

    def upload_script(
        self,
        local_path: str,
        remote_subpath: str = "",
        progress_callback=None,
    ) -> Tuple[bool, str]:
        """Upload script lên thiết bị vào thư mục AutoTouch (dùng SSH/SFTP)."""
        fname = os.path.basename(local_path)
        if remote_subpath:
            remote_path = f"{AT_SCRIPTS_DIR}/{remote_subpath.lstrip('/')}"
        else:
            remote_path = f"{AT_SCRIPTS_DIR}/{fname}"

        remote_dir = os.path.dirname(remote_path).replace("\\", "/")
        self.ssh.run_command(f"mkdir -p '{remote_dir}'", use_path_prefix=False)

        def _cb(pct, b, t):
            if progress_callback:
                progress_callback(f"Upload {fname}: {pct}%")

        ok = self.ssh.upload_file(local_path, remote_path, _cb)
        if ok:
            self.ssh.run_command(f"chmod +x '{remote_path}'", use_path_prefix=False)
            return True, f"✅ Uploaded: {fname} -> {remote_path}"
        return False, f"❌ Upload thất bại: {fname}"

    def upload_and_play(
        self,
        local_path: str,
        progress_callback=None,
    ) -> Tuple[bool, str]:
        """Upload rồi chạy script ngay."""
        def _cb(msg):
            if progress_callback:
                progress_callback(msg)

        ok, msg = self.upload_script(local_path, progress_callback=_cb)
        if not ok:
            return False, msg

        fname = os.path.basename(local_path)
        remote_path = f"{AT_SCRIPTS_DIR}/{fname}"
        _cb(f"Đang chạy: {fname}")
        return self.play(remote_path, _cb)
