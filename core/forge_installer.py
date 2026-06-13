"""
forge_installer.py - Tự động tải, cài đặt, vá lỗi và chạy SD WebUI Forge
"""
from __future__ import annotations

import json
import os
import re
import ssl
import subprocess
import urllib.request
from typing import Optional

from PyQt6.QtCore import QThread, pyqtSignal

_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
_GITHUB_API = (
    "https://api.github.com/repos/lllyasviel/"
    "stable-diffusion-webui-forge/releases/latest"
)

CUDA_VARIANTS: dict[str, str] = {
    "CUDA 12.1  (Driver ≥ 527 — GTX 10xx, RTX 20/30/40xx)": "cu121",
    "CUDA 11.8  (Driver ≥ 452 — GTX 9xx+, driver cũ)":      "cu118",
}

# Fixes applied to requirements_versions.txt
_REQ_REPLACEMENTS: dict[str, str] = {
    "fastapi==0.104.1": "fastapi==0.115.12",
    "protobuf==3.20.0": "protobuf==3.20.3",
}
_REQ_ADDITIONS: list[str] = ["pydantic==2.9.2"]

# Commandline args for webui-user.bat
_WEBUI_ARGS = "--api --skip-torch-cuda-test"

# pip packages to install immediately after patching
_PIP_FIXES: list[str] = [
    "fastapi==0.115.12",
    "pydantic==2.9.2",
    "protobuf==3.20.3",
]


# ── Helpers ───────────────────────────────────────────────────────────

def _ssl_ctx() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode    = ssl.CERT_NONE
    return ctx


def _req(url: str, method: str = "GET") -> urllib.request.Request:
    return urllib.request.Request(url, headers={"User-Agent": _UA}, method=method)


def get_embedded_python(forge_path: str) -> Optional[str]:
    for sub in (
        os.path.join("system", "python", "python.exe"),
        os.path.join("python", "python.exe"),
        os.path.join("env", "python.exe"),
    ):
        p = os.path.join(forge_path, sub)
        if os.path.isfile(p):
            return p
    return None


def find_7zip() -> Optional[str]:
    for c in (
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
        "7z", "7z.exe",
    ):
        try:
            r = subprocess.run([c, "i"], capture_output=True, timeout=5)
            if r.returncode in (0, 1):
                return c
        except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
            continue
    return None


def detect_forge_root(base: str) -> Optional[str]:
    """Sau khi giải nén tìm thư mục có run.bat / webui.bat."""
    markers = {"run.bat", "webui.bat", "webui-user.bat"}
    try:
        if set(os.listdir(base)) & markers:
            return base
        for item in os.listdir(base):
            sub = os.path.join(base, item)
            if os.path.isdir(sub):
                try:
                    if set(os.listdir(sub)) & markers:
                        return sub
                except PermissionError:
                    pass
    except Exception:
        pass
    return None


def apply_fixes(forge_path: str) -> list[str]:
    """Vá requirements_versions.txt và webui-user.bat. Trả về list mô tả bước."""
    done: list[str] = []

    # 1. requirements_versions.txt
    req = os.path.join(forge_path, "webui", "requirements_versions.txt")
    if os.path.isfile(req):
        with open(req, "r", encoding="utf-8") as f:
            txt = f.read()
        orig = txt
        for old, new in _REQ_REPLACEMENTS.items():
            txt = txt.replace(old, new)
        for line in _REQ_ADDITIONS:
            pkg = line.split("==")[0]
            if not re.search(rf"^{re.escape(pkg)}[=<>!]", txt, re.MULTILINE):
                txt = txt.rstrip("\n") + f"\n{line}\n"
        if txt != orig:
            with open(req, "w", encoding="utf-8") as f:
                f.write(txt)
            done.append("requirements_versions.txt — vá fastapi / pydantic / protobuf")

    # 2. webui-user.bat
    bat = os.path.join(forge_path, "webui", "webui-user.bat")
    if os.path.isfile(bat):
        with open(bat, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        new_lines, patched = [], False
        for line in lines:
            s = line.strip()
            if (
                re.match(r"^set\s+COMMANDLINE_ARGS\s*=\s*$", s, re.IGNORECASE)
                and not s.startswith("@REM") and not s.startswith("REM")
            ):
                new_lines.append(f"set COMMANDLINE_ARGS={_WEBUI_ARGS}\n")
                patched = True
            else:
                new_lines.append(line)
        if patched:
            with open(bat, "w", encoding="utf-8") as f:
                f.writelines(new_lines)
            done.append(f"webui-user.bat — thêm {_WEBUI_ARGS}")

    return done


def launch_forge(forge_path: str) -> subprocess.Popen:
    """Mở SD WebUI Forge trong terminal mới."""
    for rel in ("run.bat", os.path.join("webui", "webui.bat")):
        bat = os.path.join(forge_path, rel)
        if os.path.isfile(bat):
            return subprocess.Popen(
                ["cmd", "/c", bat],
                cwd=os.path.dirname(bat),
                creationflags=subprocess.CREATE_NEW_CONSOLE,
            )
    raise FileNotFoundError(f"Không tìm thấy run.bat hoặc webui.bat trong: {forge_path}")


# ── Workers ───────────────────────────────────────────────────────────

class ForgeInfoWorker(QThread):
    """Lấy danh sách file release từ GitHub API."""
    result = pyqtSignal(bool, str, list)  # ok, msg, [(display, url, size_mb)]

    def run(self) -> None:
        try:
            with urllib.request.urlopen(_req(_GITHUB_API), timeout=15, context=_ssl_ctx()) as r:
                rel = json.loads(r.read())
            tag  = rel.get("tag_name", "?")
            rows = []
            for a in rel.get("assets", []):
                if not a["name"].endswith(".7z"):
                    continue
                mb  = a["size"] // (1024 * 1024)
                rows.append((a["name"], a["browser_download_url"], mb))
            if rows:
                self.result.emit(True, f"Release {tag}", rows)
            else:
                self.result.emit(False, "Không tìm thấy file .7z", [])
        except Exception as e:
            self.result.emit(False, str(e), [])


class ForgeDownloadWorker(QThread):
    progress_signal = pyqtSignal(int, int)         # bytes_done, bytes_total
    log_signal      = pyqtSignal(str)
    finished_signal = pyqtSignal(bool, str, str)   # ok, msg, file_path

    def __init__(self, url: str, dest_folder: str, filename: str) -> None:
        super().__init__()
        self.url    = url
        self.dest   = dest_folder
        self.fname  = filename
        self._stop  = False

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        dest = os.path.join(self.dest, self.fname)
        part = dest + ".part"
        os.makedirs(self.dest, exist_ok=True)
        try:
            resume = 0
            mode   = "wb"
            if os.path.isfile(part):
                resume = os.path.getsize(part)
                mode   = "ab"
                self.log_signal.emit(f"⏩ Tiếp tục từ {resume // (1024*1024)} MB...")

            req = _req(self.url)
            if resume:
                req.add_header("Range", f"bytes={resume}-")

            with urllib.request.urlopen(req, timeout=60, context=_ssl_ctx()) as r:
                total = int(r.headers.get("Content-Length", 0)) + resume
                done  = resume
                with open(part, mode) as f:
                    while not self._stop:
                        chunk = r.read(524_288)   # 512 KB
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        self.progress_signal.emit(done, total)

            if self._stop:
                self.log_signal.emit("⏸ Dừng tải — file .part được giữ để tiếp tục sau")
                self.finished_signal.emit(False, "Dừng tải", "")
                return

            os.rename(part, dest)
            gb = os.path.getsize(dest) / 1024 ** 3
            self.log_signal.emit(f"✅ Tải xong: {self.fname} ({gb:.2f} GB)")
            self.finished_signal.emit(True, "Tải xong", dest)

        except Exception as e:
            self.log_signal.emit(f"❌ Lỗi tải: {e}")
            self.finished_signal.emit(False, str(e), "")


class ForgeExtractWorker(QThread):
    log_signal      = pyqtSignal(str)
    finished_signal = pyqtSignal(bool, str, str)   # ok, msg, forge_root

    def __init__(self, archive: str, dest: str, zip7: str) -> None:
        super().__init__()
        self.archive = archive
        self.dest    = dest
        self.zip7    = zip7

    def run(self) -> None:
        try:
            os.makedirs(self.dest, exist_ok=True)
            gb = os.path.getsize(self.archive) / 1024 ** 3
            self.log_signal.emit(
                f"📦 Giải nén {os.path.basename(self.archive)} ({gb:.1f} GB)..."
            )
            self.log_signal.emit(f"   → {self.dest}")
            self.log_signal.emit("   Có thể mất 10–30 phút, vui lòng chờ...")

            proc = subprocess.run(
                [self.zip7, "x", self.archive, f"-o{self.dest}", "-y"],
                capture_output=True, text=True,
                encoding="utf-8", errors="replace",
            )
            if proc.returncode not in (0, 1):
                raise RuntimeError(proc.stderr or proc.stdout or f"exit {proc.returncode}")

            forge = detect_forge_root(self.dest) or self.dest
            self.log_signal.emit(f"✅ Giải nén xong → {forge}")
            self.finished_signal.emit(True, "Giải nén xong", forge)

        except Exception as e:
            self.log_signal.emit(f"❌ Lỗi giải nén: {e}")
            self.finished_signal.emit(False, str(e), "")


class ForgeSetupWorker(QThread):
    """Vá file config + cài đúng pip packages."""
    log_signal      = pyqtSignal(str)
    finished_signal = pyqtSignal(bool, str)

    def __init__(self, forge_path: str) -> None:
        super().__init__()
        self.forge_path = forge_path

    def run(self) -> None:
        try:
            # Step 1: file patches
            self.log_signal.emit("🔧 Vá file cấu hình...")
            steps = apply_fixes(self.forge_path)
            if steps:
                for s in steps:
                    self.log_signal.emit(f"   ✅ {s}")
            else:
                self.log_signal.emit("   (requirements đã đúng, không cần vá)")

            # Step 2: pip fixes
            python = get_embedded_python(self.forge_path)
            if python:
                self.log_signal.emit("🔧 Cài đúng phiên bản package qua pip...")
                for pkg in _PIP_FIXES:
                    self.log_signal.emit(f"   pip install {pkg} ...")
                    r = subprocess.run(
                        [python, "-m", "pip", "install", pkg, "-q"],
                        capture_output=True, text=True, timeout=180,
                    )
                    if r.returncode == 0:
                        self.log_signal.emit(f"   ✅ {pkg}")
                    else:
                        err = (r.stderr or r.stdout or "").strip()[:120]
                        self.log_signal.emit(f"   ⚠ {pkg}: {err}")

                # Verify no broken deps
                rv = subprocess.run(
                    [python, "-m", "pip", "check"],
                    capture_output=True, text=True, timeout=60,
                )
                msg = rv.stdout.strip()
                if "No broken" in msg:
                    self.log_signal.emit("✅ pip check: Không conflict")
                elif msg:
                    self.log_signal.emit(f"⚠ pip check: {msg[:200]}")
            else:
                self.log_signal.emit("⚠ Không tìm thấy Python nhúng — bỏ qua pip fix")

            self.finished_signal.emit(True, "Vá lỗi hoàn tất — sẵn sàng chạy!")

        except Exception as e:
            self.log_signal.emit(f"❌ {e}")
            self.finished_signal.emit(False, str(e))
