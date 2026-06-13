"""
ssh_client.py - Quản lý kết nối SSH/SFTP tới thiết bị iPhone jailbreak
Hỗ trợ: rootless/roothide (/var/jb) và rootful
"""
import os
import re
import socket
import stat
import time
from typing import Callable, Optional, Tuple

import paramiko

from core.logger import logger

# Các lệnh respring theo thứ tự ưu tiên
RESPRING_COMMANDS = [
    "sbreload",
    "killall SpringBoard",
    "launchctl reboot userspace",
]

# PATH đầy đủ cho rootless/roothide
ROOTLESS_PATH = "/var/jb/usr/bin:/var/jb/usr/sbin:/usr/bin:/bin:/usr/sbin:/sbin"
ROOTFUL_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"


class SSHClient:
    """
    Client SSH/SFTP kết nối tới một thiết bị iPhone jailbreak.
    Mỗi instance tương ứng một thiết bị.
    """

    def __init__(self, device: dict, timeout: int = 15):
        """
        :param device: dict chứa {ip, port, username, password, jailbreak_type, ...}
        :param timeout: Timeout kết nối SSH (giây)
        """
        self.device = device
        self.timeout = timeout
        self._client: Optional[paramiko.SSHClient] = None
        self._sftp: Optional[paramiko.SFTPClient] = None
        self.connected = False
        # 'rootless', 'rootful', hoặc None (chưa detect)
        self.jailbreak_type: Optional[str] = None

    # ---------------------------------------------------------------
    # Kết nối / Ngắt kết nối
    # ---------------------------------------------------------------

    def connect(self) -> bool:
        """Kết nối SSH tới thiết bị. Trả về True nếu thành công."""
        ip = self.device.get("ip", "")
        port = int(self.device.get("port", 22))
        username = self.device.get("username", "root")
        password = self.device.get("password", "alpine")

        try:
            self._client = paramiko.SSHClient()
            self._client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            self._client.connect(
                hostname=ip,
                port=port,
                username=username,
                password=password,
                timeout=self.timeout,
                banner_timeout=self.timeout,
                auth_timeout=self.timeout,
                look_for_keys=False,
                allow_agent=False,
            )
            self.connected = True
            logger.info(f"[SSH] Đã kết nối: {self.device.get('name')} ({ip}:{port})")
            return True

        except paramiko.AuthenticationException:
            logger.error(f"[SSH] Xác thực thất bại: {ip} (sai username/password)")
        except paramiko.SSHException as e:
            logger.error(f"[SSH] Lỗi SSH: {ip} - {e}")
        except socket.timeout:
            logger.error(f"[SSH] Timeout kết nối: {ip}:{port}")
        except ConnectionRefusedError:
            logger.error(f"[SSH] Kết nối bị từ chối: {ip}:{port}")
        except OSError as e:
            logger.error(f"[SSH] Lỗi mạng: {ip} - {e}")
        except Exception as e:
            logger.error(f"[SSH] Lỗi không xác định: {ip} - {e}")

        self.connected = False
        return False

    def disconnect(self) -> None:
        """Đóng kết nối SSH và SFTP."""
        try:
            if self._sftp:
                self._sftp.close()
                self._sftp = None
            if self._client:
                self._client.close()
                self._client = None
            self.connected = False
        except Exception as e:
            logger.warning(f"[SSH] Lỗi khi ngắt kết nối: {e}")

    def get_sftp(self) -> paramiko.SFTPClient:
        """Lấy (hoặc tạo mới) SFTP session."""
        if not self._sftp:
            if not self._client:
                raise RuntimeError("Chưa có kết nối SSH")
            self._sftp = self._client.open_sftp()
        return self._sftp

    # ---------------------------------------------------------------
    # Detect jailbreak
    # ---------------------------------------------------------------

    def detect_jailbreak_type(self) -> str:
        """
        Tự động phát hiện loại jailbreak.
        Ưu tiên giá trị đã lưu trong device dict (nếu không phải 'auto').
        Trả về: 'rootless' | 'rootful'
        """
        stored = self.device.get("jailbreak_type", "auto")
        if stored in ("rootless", "rootful"):
            self.jailbreak_type = stored
            logger.debug(f"[JB] Dùng loại đã cấu hình: {stored}")
            return self.jailbreak_type

        # Auto-detect: kiểm tra /var/jb
        out, _, _ = self.run_command(
            "test -d /var/jb && echo __rootless__ || echo __rootful__",
            use_path_prefix=False,
        )
        if "__rootless__" in out:
            self.jailbreak_type = "rootless"
        else:
            self.jailbreak_type = "rootful"

        logger.info(
            f"[JB] Phát hiện: {self.device.get('name')} -> {self.jailbreak_type}"
        )
        return self.jailbreak_type

    def get_prefix(self) -> str:
        """Trả về prefix đường dẫn jailbreak (/var/jb hoặc rỗng)."""
        if self.jailbreak_type is None:
            self.detect_jailbreak_type()
        return "/var/jb" if self.jailbreak_type == "rootless" else ""

    def detect_roothide_jbroot(self) -> Optional[str]:
        """
        Phát hiện đường dẫn jbroot của RootHide jailbreak.

        Algorithm dựa trên _getJbroot() trong AutoTouch / RootHide JS:
            ls -al /var/mobile/Containers/Shared/AppGroup/
            → tìm entry .jbroot-XXXXXXXXXXXXXXXX (tổng 24 ký tự)

        Trả về đường dẫn jbroot đầy đủ, ví dụ:
            /var/mobile/Containers/Shared/AppGroup/.jbroot-AC87784A1614A5BE
        Trả về None nếu thiết bị không dùng RootHide.
        """
        if hasattr(self, "_jbroot_cache"):
            return self._jbroot_cache  # type: ignore[attr-defined]

        app_group = "/var/mobile/Containers/Shared/AppGroup"
        out, err, code = self.run_command(
            f"ls -al '{app_group}/'", timeout=10, use_path_prefix=False
        )

        if code != 0:
            logger.debug(f"[JB] Không đọc được AppGroup (exit={code}): {err[:120]}")
            self._jbroot_cache: Optional[str] = None
            return None

        # Tìm .jbroot-<16 ký tự hex>  ←  giống x.slice(i, i+24) trong JS
        m = re.search(r"\.jbroot-([A-Fa-f0-9]{16})", out)
        if not m:
            logger.debug("[JB] Không tìm thấy .jbroot-* → không phải RootHide")
            self._jbroot_cache = None
            return None

        dir_name = f".jbroot-{m.group(1)}"
        jbroot = f"{app_group}/{dir_name}"
        logger.info(f"[JB] ✅ Phát hiện RootHide jbroot: {jbroot}")
        self._jbroot_cache = jbroot
        return jbroot

    def roothide_remap_path(self, path: str) -> str:
        """
        Nếu thiết bị dùng RootHide, chuyển đổi đường dẫn upload:

            /var/mobile/Downloads/
            → /var/mobile/Containers/Shared/AppGroup/.jbroot-{HASH}/var/mobile/Downloads/

        Files ở path này hiển thị đúng trong Filza (RootHide-patched) và
        tất cả jailbreak-aware app (AutoTouch, Sileo, …).

        Hàm xử lý cả 2 dạng input:
            /var/mobile/...
            /private/var/mobile/...   (cùng kết quả)

        Nếu không phải RootHide, trả về path gốc không thay đổi.
        """
        jbroot = self.detect_roothide_jbroot()
        if not jbroot:
            return path  # Không phải RootHide → giữ nguyên

        # Normalize về /var/mobile/... (bỏ /private prefix nếu có)
        norm = path
        if norm.startswith("/private/var/mobile"):
            norm = "/var/mobile" + norm[len("/private/var/mobile"):]

        if norm.startswith("/var/mobile"):
            suffix = norm[len("/var/mobile"):]          # VD: /Downloads/file.txt
            remapped = f"{jbroot}/var/mobile{suffix}"
            logger.info(f"[JB] RootHide remap: {path}\n           → {remapped}")
            return remapped

        # Path không thuộc /var/mobile (VD: /tmp/, /var/jb/…) → giữ nguyên
        return path

    def _build_path_export(self) -> str:
        """Tạo lệnh export PATH phù hợp với jailbreak type."""
        if self.jailbreak_type == "rootless":
            path = ROOTLESS_PATH
        else:
            path = ROOTFUL_PATH
        return f"export PATH={path}:$PATH"

    # ---------------------------------------------------------------
    # Chạy lệnh
    # ---------------------------------------------------------------

    def run_command(
        self,
        command: str,
        timeout: int = 30,
        use_path_prefix: bool = True,
    ) -> Tuple[str, str, int]:
        """
        Chạy lệnh shell trên thiết bị.
        :return: (stdout, stderr, exit_code)
        """
        if not self.connected or not self._client:
            return "", "Chưa kết nối SSH", -1

        try:
            if use_path_prefix:
                full_cmd = f"{self._build_path_export()} && {command}"
            else:
                full_cmd = command

            stdin, stdout, stderr = self._client.exec_command(
                full_cmd, timeout=timeout
            )
            out = stdout.read().decode("utf-8", errors="replace").strip()
            err = stderr.read().decode("utf-8", errors="replace").strip()
            code = stdout.channel.recv_exit_status()

            logger.debug(f"[CMD] {command!r} -> exit={code}")
            if err:
                logger.debug(f"[CMD] stderr: {err[:300]}")

            return out, err, code

        except socket.timeout:
            logger.error(f"[CMD] Timeout: {command!r}")
            return "", "Command timeout", -1
        except Exception as e:
            logger.error(f"[CMD] Lỗi: {e}")
            return "", str(e), -1

    # ---------------------------------------------------------------
    # Upload file / thư mục
    # ---------------------------------------------------------------

    @staticmethod
    def _normalize_remote_path(path: str) -> str:
        """
        Bypass RootHide VFS symlink hook: /var/mobile/ → /private/var/mobile/
        /var là symlink → /private/var trên mọi iOS, nên thay thế này luôn đúng.

        KHÔNG áp dụng cho jbroot path (đã là physical path rồi):
            /var/mobile/Containers/Shared/AppGroup/.jbroot-… → giữ nguyên
        """
        # Jbroot path là physical path — không cần normalize
        if "/Containers/Shared/AppGroup/.jbroot-" in path:
            return path
        if path.startswith("/var/mobile"):
            return "/private" + path
        return path

    def upload_file(
        self,
        local_path: str,
        remote_path: str,
        progress_callback: Optional[Callable] = None,
    ) -> bool:
        """
        Upload một file lên thiết bị.
        progress_callback(percent: int, transferred: int, total: int)
        """
        try:
            sftp = self.get_sftp()

            # Đảm bảo dùng forward slash và bypass RootHide hook
            remote_path = remote_path.replace("\\", "/")
            remote_path = self._normalize_remote_path(remote_path)
            remote_dir = "/".join(remote_path.split("/")[:-1]) or "/"

            logger.info(f"[SFTP] Chuẩn bị upload: {local_path}")
            logger.info(f"[SFTP] Remote dir: {remote_dir}  |  Remote file: {remote_path}")

            self._sftp_mkdir_p(sftp, remote_dir)

            total_size = os.path.getsize(local_path)
            logger.info(f"[SFTP] Kích thước: {total_size:,} bytes")

            def _cb(transferred: int, total: int) -> None:
                if progress_callback and total > 0:
                    pct = int(transferred * 100 / total)
                    progress_callback(pct, transferred, total)

            sftp.put(local_path, remote_path, callback=_cb)

            # Xác nhận file thực sự tồn tại và đúng kích thước
            try:
                remote_stat = sftp.stat(remote_path)
                if remote_stat.st_size != total_size:
                    logger.error(
                        f"[SFTP] Kích thước không khớp! "
                        f"Local={total_size:,} bytes, Remote={remote_stat.st_size:,} bytes"
                    )
                    return False
                logger.info(
                    f"[SFTP] ✓ Xác nhận thành công: {remote_path} ({remote_stat.st_size:,} bytes)"
                )
            except Exception as verify_e:
                logger.warning(f"[SFTP] Không thể xác nhận remote file: {verify_e}")
                # File có thể đã upload xong, không fail vì lý do này

            # Đặt permission 644 và ownership mobile:mobile
            # (iOS/Filza chỉ thấy file owned by mobile)
            try:
                sftp.chmod(remote_path, 0o644)
            except Exception:
                pass
            try:
                # UID 501 = mobile, GID 501 = mobile trên iOS
                sftp.chown(remote_path, 501, 501)
                logger.debug(f"[SFTP] chown 501:501: {remote_path}")
            except Exception:
                pass  # Non-fatal, worker sẽ dùng SSH chown

            return True

        except Exception as e:
            logger.error(f"[SFTP] Lỗi upload {os.path.basename(local_path)}: {e}")
            return False

    def upload_directory(
        self,
        local_dir: str,
        remote_dir: str,
        progress_callback: Optional[Callable] = None,
    ) -> Tuple[bool, str]:
        """
        Upload toàn bộ thư mục đệ quy.
        progress_callback(overall_pct, file_idx, total_files, filename, file_pct)
        """
        try:
            sftp = self.get_sftp()

            # Đảm bảo dùng forward slash và bypass RootHide hook
            remote_dir = remote_dir.replace("\\", "/")
            remote_dir = self._normalize_remote_path(remote_dir)

            # Thu thập danh sách file
            all_files = []
            for root, dirs, files in os.walk(local_dir):
                for fname in sorted(files):
                    all_files.append(os.path.join(root, fname))

            total = len(all_files)
            if total == 0:
                return True, "Thư mục rỗng (0 file)"

            logger.info(f"[SFTP] Bắt đầu upload {total} file -> {remote_dir}")
            failed = []
            success_count = 0

            for idx, local_file in enumerate(all_files):
                # Chuyển relative path sang forward slash (Windows dùng backslash)
                rel = os.path.relpath(local_file, local_dir).replace("\\", "/")
                remote_file = f"{remote_dir.rstrip('/')}/{rel}"
                # Đảm bảo không có double-slash
                remote_file = remote_file.replace("//", "/")
                remote_file_dir = "/".join(remote_file.split("/")[:-1]) or "/"

                # Tạo thư mục đích nếu chưa có
                self._sftp_mkdir_p(sftp, remote_file_dir)

                file_size = os.path.getsize(local_file)
                logger.debug(
                    f"[SFTP] Upload [{idx+1}/{total}]: "
                    f"{os.path.basename(local_file)} ({file_size:,} B) -> {remote_file}"
                )

                def _cb(
                    transferred: int,
                    total_size: int,
                    i=idx,
                    fn=local_file,
                ) -> None:
                    if progress_callback and total_size > 0:
                        file_pct = int(transferred * 100 / total_size)
                        overall = int((i + transferred / total_size) * 100 / total)
                        progress_callback(
                            overall, i + 1, total, os.path.basename(fn), file_pct
                        )

                try:
                    sftp.put(local_file, remote_file, callback=_cb)
                    # Đặt permission đọc được
                    try:
                        sftp.chmod(remote_file, 0o644)
                    except Exception:
                        pass
                    success_count += 1
                    logger.info(
                        f"[SFTP] ✓ [{idx+1}/{total}] {os.path.basename(local_file)}"
                    )
                except Exception as e:
                    logger.error(
                        f"[SFTP] ✗ [{idx+1}/{total}] {os.path.basename(local_file)}: {e}"
                    )
                    failed.append(f"{os.path.basename(local_file)} ({e})")

            if failed:
                return (
                    False,
                    f"Upload {success_count}/{total} file.\nLỗi:\n" + "\n".join(failed),
                )
            return True, f"✅ Upload thành công {total} file vào {remote_dir}"

        except Exception as e:
            logger.error(f"[SFTP] Lỗi upload thư mục: {e}")
            return False, str(e)

    def _sftp_mkdir_p(self, sftp: paramiko.SFTPClient, remote_path: str) -> None:
        """Tạo thư mục đệ quy trên thiết bị (tương đương mkdir -p)."""
        parts = remote_path.replace("\\", "/").split("/")
        path = ""
        for part in parts:
            if not part:
                path = "/"
                continue
            path = f"{path}/{part}".replace("//", "/")
            try:
                info = sftp.stat(path)
                # Nếu tồn tại nhưng không phải thư mục, bỏ qua (sẽ fail sau ở put)
            except OSError:
                # Thư mục chưa tồn tại (hay không đọc được) → tạo mới
                try:
                    sftp.mkdir(path)
                    logger.debug(f"[SFTP] mkdir: {path}")
                except OSError:
                    pass  # Có thể đã tồn tại (race) hoặc quyền đặc biệt

    # ---------------------------------------------------------------
    # Cài file .deb
    # ---------------------------------------------------------------

    def install_deb(
        self,
        local_deb_path: str,
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> Tuple[bool, str]:
        """
        Upload và cài file .deb lên thiết bị.
        Dùng /tmp/ làm staging — luôn writable, không phụ thuộc jailbreak type,
        không bị ảnh hưởng bởi RootHide VFS hook (dpkg chạy trong jb-context).
        :return: (success, output_message)
        """
        filename = os.path.basename(local_deb_path)
        # /tmp/ luôn accessible và writable trên mọi jailbreak type
        remote_path = f"/tmp/{filename}"

        def _cb(msg: str) -> None:
            if progress_callback:
                progress_callback(msg)

        # 1. Upload lên /tmp/
        _cb(f"📤 Uploading {filename} → /tmp/...")
        ok = self.upload_file(
            local_deb_path,
            remote_path,
            lambda p, b, t: _cb(f"Upload: {p}%"),
        )
        if not ok:
            return False, "Upload thất bại"

        _cb(f"✓ Upload xong: /tmp/{filename}")

        # 2. Cài bằng dpkg
        _cb("📦 Đang chạy dpkg -i...")
        out, err, code = self.run_command(
            f"dpkg -i '/tmp/{filename}'", timeout=120
        )
        output = f"=== dpkg -i ===\n{out}"
        if err:
            output += f"\nstderr: {err}"
        output += f"\nexit: {code}\n"

        # 3. Fix dependencies nếu cần
        if code != 0:
            _cb("🔧 Fix dependency: apt-get -f install -y...")
            out2, err2, code2 = self.run_command(
                "apt-get -f install -y", timeout=180
            )
            output += f"\n=== apt -f install ===\n{out2}"
            if err2:
                output += f"\nstderr: {err2}"
            output += f"\nexit: {code2}\n"
            ok2 = code2 == 0
            _cb(f"{'✓ Fix OK' if ok2 else '✗ Fix thất bại'}")
            # Dọn file tạm
            self.run_command(f"rm -f '/tmp/{filename}'", timeout=5)
            return ok2, output

        # 4. Dọn file tạm sau khi cài xong
        self.run_command(f"rm -f '/tmp/{filename}'", timeout=5)
        _cb(f"✅ Đã cài {filename}")
        return True, output

    # ---------------------------------------------------------------
    # Cài package qua apt
    # ---------------------------------------------------------------

    def install_package(
        self,
        package_name: str,
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> Tuple[bool, str]:
        """Cài package bằng apt install."""
        if progress_callback:
            progress_callback(f"Đang cài: {package_name}...")

        out, err, code = self.run_command(
            f"apt-get install -y {package_name}", timeout=180
        )
        output = f"stdout: {out}\nstderr: {err}\nexit: {code}"

        if code == 0:
            logger.info(f"[APT] Đã cài: {package_name}")
        else:
            logger.error(f"[APT] Lỗi cài {package_name}: {err[:200]}")

        return code == 0, output

    # ---------------------------------------------------------------
    # Quản lý Repo
    # ---------------------------------------------------------------

    def add_repo(
        self,
        repo_url: str,
        progress_callback: Optional[Callable[[str], None]] = None,
        run_update: bool = True,
    ) -> Tuple[bool, str]:
        """Thêm repo vào sources list và chạy apt update."""
        prefix = self.get_prefix()
        sources_dir = f"{prefix}/etc/apt/sources.list.d"
        sources_file = f"{sources_dir}/cydia-custom.list"

        def _cb(msg: str) -> None:
            if progress_callback:
                progress_callback(msg)

        _cb(f"Thêm repo: {repo_url}")

        try:
            sftp = self.get_sftp()
            self._sftp_mkdir_p(sftp, sources_dir)

            # Đọc nội dung hiện tại
            existing = ""
            try:
                with sftp.open(sources_file, "r") as f:
                    existing = f.read().decode("utf-8", errors="replace")
            except FileNotFoundError:
                pass

            repo_line = f"deb {repo_url} ./"
            if repo_line in existing:
                return True, "Repo đã tồn tại"

            new_content = existing.rstrip("\n") + "\n" + repo_line + "\n"
            with sftp.open(sources_file, "w") as f:
                f.write(new_content.encode("utf-8"))

        except Exception as e:
            return False, f"Lỗi ghi sources: {e}"

        if not run_update:
            return True, f"✅ Đã thêm repo: {repo_url} (chưa update)"

        # Chỉ update đúng repo vừa thêm — nhanh hơn update toàn bộ nhiều
        _cb("Đang update repo vừa thêm...")
        update_cmd = (
            f'apt-get update'
            f' -o Dir::Etc::sourcelist="{sources_file}"'
            f' -o Dir::Etc::sourceparts="-"'
            f' -o APT::Get::List-Cleanup="0"'
        )
        out, err, code = self.run_command(update_cmd, timeout=60)
        result = f"✅ Đã thêm repo: {repo_url}\n{out}\n{err}".strip()
        return True, result

    def remove_repo(
        self,
        repo_url: str,
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> Tuple[bool, str]:
        """Xóa repo khỏi sources list."""
        prefix = self.get_prefix()
        sources_file = f"{prefix}/etc/apt/sources.list.d/cydia-custom.list"

        if progress_callback:
            progress_callback(f"Xóa repo: {repo_url}")

        try:
            sftp = self.get_sftp()
            try:
                with sftp.open(sources_file, "r") as f:
                    content = f.read().decode("utf-8", errors="replace")
            except FileNotFoundError:
                return False, "File sources không tồn tại"

            lines = [
                line for line in content.splitlines() if repo_url not in line
            ]
            new_content = "\n".join(lines) + "\n"

            with sftp.open(sources_file, "w") as f:
                f.write(new_content.encode("utf-8"))

            self.run_command("apt-get update", timeout=180)
            return True, "Đã xóa repo"

        except Exception as e:
            return False, f"Lỗi: {e}"

    def list_repos(self) -> list:
        """Lấy danh sách repo đã thêm."""
        prefix = self.get_prefix()
        sources_file = f"{prefix}/etc/apt/sources.list.d/cydia-custom.list"

        try:
            sftp = self.get_sftp()
            with sftp.open(sources_file, "r") as f:
                content = f.read().decode("utf-8", errors="replace")
            return [
                ln.strip()
                for ln in content.splitlines()
                if ln.strip() and not ln.startswith("#")
            ]
        except FileNotFoundError:
            return []
        except Exception as e:
            logger.warning(f"[REPO] Không đọc được sources: {e}")
            return []

    # ---------------------------------------------------------------
    # Respring / Reboot
    # ---------------------------------------------------------------

    def respring(
        self,
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> Tuple[bool, str]:
        """
        Respring thiết bị, thử tuần tự các phương pháp.
        """
        for cmd in RESPRING_COMMANDS:
            if progress_callback:
                progress_callback(f"Thử: {cmd}")
            out, err, code = self.run_command(cmd, timeout=15)
            # sbreload đôi khi trả code != 0 nhưng vẫn hoạt động
            if code == 0 or "sbreload" in cmd:
                logger.info(f"[RESPRING] Thành công bằng: {cmd}")
                return True, f"Đã respring bằng: {cmd}"

        return False, "Tất cả phương pháp respring thất bại"

    def reboot_userspace(
        self,
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> Tuple[bool, str]:
        """Reboot userspace (nhẹ hơn full reboot)."""
        if progress_callback:
            progress_callback("Reboot userspace...")
        self.run_command("launchctl reboot userspace", timeout=10)
        return True, "Đã gửi lệnh reboot userspace"

    def reboot_device(
        self,
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> Tuple[bool, str]:
        """Reboot toàn bộ thiết bị."""
        if progress_callback:
            progress_callback("Đang reboot thiết bị...")
        self.run_command("reboot", timeout=10)
        return True, "Đã gửi lệnh reboot"

    # ---------------------------------------------------------------
    # Kiểm tra kết nối
    # ---------------------------------------------------------------

    def check_online(self) -> bool:
        """Kiểm tra nhanh xem thiết bị có online không (TCP port check)."""
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(3)
            result = sock.connect_ex(
                (self.device["ip"], int(self.device.get("port", 22)))
            )
            sock.close()
            return result == 0
        except Exception:
            return False

    def get_device_info(self) -> dict:
        """Lấy thông tin cơ bản về thiết bị."""
        info = {}

        out, _, _ = self.run_command("uname -a", timeout=10)
        info["uname"] = out

        out, _, _ = self.run_command(
            "sw_vers -productVersion 2>/dev/null || cat /etc/os-release 2>/dev/null | head -3",
            timeout=10,
        )
        info["version"] = out

        out, _, _ = self.run_command("df -h / | tail -1", timeout=10)
        info["disk"] = out

        return info
