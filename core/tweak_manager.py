"""
tweak_manager.py - Quản lý repo, package, và file .deb
"""
import json
import os
from typing import Callable, Dict, List, Optional, Tuple

from core.logger import logger
from core.ssh_client import SSHClient

DATA_DIR = "data"
FAVORITE_REPOS_FILE = os.path.join(DATA_DIR, "favorite_repos.json")

# Repo phổ biến cho jailbreak
DEFAULT_REPOS = [
    "https://repo.chariz.com/",
    "https://build.frida.re/",
    "https://havoc.app/",
    "https://apt.procurs.us/",
    "https://repo.packix.com/",
    "https://apt.alfhaily.me/",
]


class TweakManager:
    """Wrapper quản lý tweak, repo, và package."""

    def __init__(self, ssh: SSHClient) -> None:
        self.ssh = ssh
        os.makedirs(DATA_DIR, exist_ok=True)

    # ---------------------------------------------------------------
    # Repo management
    # ---------------------------------------------------------------

    def add_repo(
        self,
        repo_url: str,
        progress_callback: Optional[Callable[[str], None]] = None,
        run_update: bool = True,
    ) -> Tuple[bool, str]:
        """Thêm repo và tuỳ chọn chạy apt update."""
        if not repo_url.startswith(("http://", "https://")):
            return False, "URL repo không hợp lệ (phải bắt đầu bằng http/https)"
        return self.ssh.add_repo(repo_url, progress_callback, run_update)

    def remove_repo(
        self,
        repo_url: str,
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> Tuple[bool, str]:
        """Xóa repo."""
        return self.ssh.remove_repo(repo_url, progress_callback)

    def list_repos(self) -> List[str]:
        """Lấy danh sách repo trên thiết bị."""
        return self.ssh.list_repos()

    def apt_update(
        self,
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> Tuple[bool, str]:
        """Chạy apt update."""
        if progress_callback:
            progress_callback("Đang chạy apt update...")
        out, err, code = self.ssh.run_command("apt-get update", timeout=180)
        return code == 0, f"stdout:\n{out}\n\nstderr:\n{err}"

    # ---------------------------------------------------------------
    # Package installation
    # ---------------------------------------------------------------

    def install_packages(
        self,
        packages: List[str],
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Tuple[bool, str]]:
        """
        Cài danh sách package bằng một lệnh apt-get duy nhất (batch).
        Nhanh hơn nhiều so với cài lần lượt: apt chỉ đọc index 1 lần,
        giải quyết dependency 1 lần, tải xuống song song.
        Trả về dict {package: (success, msg)}.
        """
        packages = [p.strip() for p in packages if p.strip()]
        if not packages:
            return {}

        pkg_str = " ".join(packages)

        if progress_callback:
            progress_callback(
                f"🚀 Batch install {len(packages)} package: {pkg_str}"
            )

        out, err, code = self.ssh.run_command(
            f"apt-get install -y --allow-unauthenticated {pkg_str}",
            timeout=300,
        )

        success = code == 0
        full_output = ""
        if out:
            full_output += out
        if err:
            full_output += ("\n" if full_output else "") + err

        if progress_callback:
            status = "✓ Hoàn tất" if success else f"✗ Lỗi (exit={code})"
            progress_callback(f"{status}: {pkg_str}")

        # Ghi log tóm tắt từng package (tất cả cùng success/fail)
        for pkg in packages:
            logger.info(f"[TWK] {pkg}: {'OK' if success else 'FAIL'}")

        # Trả về cùng kết quả cho tất cả package (cài chung một lần)
        return {pkg: (success, full_output) for pkg in packages}

    # ---------------------------------------------------------------
    # .deb installation
    # ---------------------------------------------------------------

    def install_deb(
        self,
        local_deb_path: str,
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> Tuple[bool, str]:
        """Upload và cài file .deb."""
        if not os.path.exists(local_deb_path):
            return False, f"File không tồn tại: {local_deb_path}"
        if not local_deb_path.lower().endswith(".deb"):
            return False, "File phải có đuôi .deb"

        return self.ssh.install_deb(local_deb_path, progress_callback)

    def list_installed_packages(self) -> List[str]:
        """Lấy danh sách package đã cài."""
        out, _, code = self.ssh.run_command(
            "dpkg -l | grep '^ii' | awk '{print $2, $3}'", timeout=30
        )
        if code == 0:
            return [ln.strip() for ln in out.splitlines() if ln.strip()]
        return []

    # ---------------------------------------------------------------
    # Favorite repos (local JSON)
    # ---------------------------------------------------------------

    def load_favorite_repos(self) -> List[str]:
        """Đọc danh sách repo yêu thích từ local JSON."""
        if not os.path.exists(FAVORITE_REPOS_FILE):
            return list(DEFAULT_REPOS)
        try:
            with open(FAVORITE_REPOS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else list(DEFAULT_REPOS)
        except Exception:
            return list(DEFAULT_REPOS)

    def save_favorite_repos(self, repos: List[str]) -> None:
        """Lưu danh sách repo yêu thích."""
        try:
            with open(FAVORITE_REPOS_FILE, "w", encoding="utf-8") as f:
                json.dump(repos, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.error(f"[TWK] Lỗi lưu favorite repos: {e}")

    def add_favorite_repo(self, url: str) -> None:
        repos = self.load_favorite_repos()
        if url not in repos:
            repos.append(url)
            self.save_favorite_repos(repos)

    def remove_favorite_repo(self, url: str) -> None:
        repos = self.load_favorite_repos()
        repos = [r for r in repos if r != url]
        self.save_favorite_repos(repos)
