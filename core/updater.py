"""GitHub Releases updater that preserves user data and logs."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QThread, pyqtSignal

from core.app_info import (
    APP_VERSION,
    UPDATE_ASSET_NAME,
    UPDATE_CHECKSUM_NAME,
)


SETTINGS_FILE = Path("data") / "update_settings.json"
DEFAULT_CONFIG_FILE = Path("update_config.json")
INTERNAL_CONFIG_FILE = Path("_internal") / "update_config.json"
PRESERVED_DIRS = {"data", "logs"}


def load_repository() -> str:
    value = os.environ.get("IPHONE_SSH_GITHUB_REPOSITORY", "").strip()
    if value:
        return value
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        value = str(data.get("github_repository", "")).strip()
        if value:
            return value
    except (OSError, ValueError, TypeError):
        pass
    for config_file in (DEFAULT_CONFIG_FILE, INTERNAL_CONFIG_FILE):
        try:
            data = json.loads(config_file.read_text(encoding="utf-8-sig"))
            value = str(data.get("github_repository", "")).strip()
            if value:
                return value
        except (OSError, ValueError, TypeError):
            pass
    return ""


def save_repository(repository: str) -> None:
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(
        json.dumps(
            {"github_repository": repository.strip()},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def _version_tuple(value: str) -> tuple[int, ...]:
    value = value.strip().lower().lstrip("v")
    parts: list[int] = []
    for item in value.split("."):
        digits = "".join(ch for ch in item if ch.isdigit())
        parts.append(int(digits or 0))
    return tuple(parts or [0])


def is_newer_version(version: str) -> bool:
    return _version_tuple(version) > _version_tuple(APP_VERSION)


def _request_json(url: str) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "iPhone-SSH-Manager-Updater",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_latest_release(repository: str) -> dict[str, Any]:
    repository = repository.strip().strip("/")
    if repository.count("/") != 1:
        raise ValueError("Repository phải có dạng owner/repository")
    return _request_json(
        f"https://api.github.com/repos/{repository}/releases/latest"
    )


def _asset_url(release: dict[str, Any], name: str) -> str:
    for asset in release.get("assets", []):
        if asset.get("name") == name:
            return str(asset.get("browser_download_url", ""))
    return ""


def _download(
    url: str,
    destination: Path,
    progress_callback=None,
) -> None:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "iPhone-SSH-Manager-Updater"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        total = int(response.headers.get("Content-Length", "0") or 0)
        received = 0
        with destination.open("wb") as output:
            while True:
                chunk = response.read(1024 * 256)
                if not chunk:
                    break
                output.write(chunk)
                received += len(chunk)
                if progress_callback and total:
                    progress_callback(min(100, received * 100 // total))


def _safe_extract(archive: Path, destination: Path) -> None:
    destination_resolved = destination.resolve()
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            target = (destination / member.filename).resolve()
            if (
                target != destination_resolved
                and destination_resolved not in target.parents
            ):
                raise ValueError("Gói cập nhật chứa đường dẫn không an toàn")
        bundle.extractall(destination)


def download_release(
    release: dict[str, Any],
    progress_callback=None,
) -> Path:
    archive_url = _asset_url(release, UPDATE_ASSET_NAME)
    checksum_url = _asset_url(release, UPDATE_CHECKSUM_NAME)
    if not archive_url:
        raise ValueError(
            f"Release thiếu file {UPDATE_ASSET_NAME}"
        )
    if not checksum_url:
        raise ValueError(
            f"Release thiếu file kiểm tra {UPDATE_CHECKSUM_NAME}"
        )

    update_dir = Path(tempfile.mkdtemp(prefix="iphone_ssh_update_"))
    archive = update_dir / UPDATE_ASSET_NAME
    checksum_file = update_dir / UPDATE_CHECKSUM_NAME
    _download(archive_url, archive, progress_callback)
    _download(checksum_url, checksum_file)

    expected = checksum_file.read_text(encoding="utf-8").split()[0].lower()
    digest = hashlib.sha256()
    with archive.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    actual = digest.hexdigest().lower()
    if expected != actual:
        shutil.rmtree(update_dir, ignore_errors=True)
        raise ValueError("SHA-256 của gói cập nhật không khớp")

    extracted = update_dir / "package"
    extracted.mkdir()
    _safe_extract(archive, extracted)

    candidates = list(extracted.rglob("iPhone_SSH_Manager.exe"))
    if not candidates:
        shutil.rmtree(update_dir, ignore_errors=True)
        raise ValueError("Không tìm thấy EXE trong gói cập nhật")
    return candidates[0].parent


def launch_installer(package_dir: Path) -> None:
    if not getattr(sys, "frozen", False):
        raise RuntimeError("Chỉ có thể tự cập nhật từ bản EXE")

    target_dir = Path(sys.executable).resolve().parent
    executable_name = Path(sys.executable).name
    script_dir = package_dir.parent
    script_path = script_dir / "install_update.ps1"
    script_path.write_text(
        r"""
param(
    [Parameter(Mandatory=$true)][string]$Source,
    [Parameter(Mandatory=$true)][string]$Target,
    [Parameter(Mandatory=$true)][string]$Executable,
    [Parameter(Mandatory=$true)][int]$ProcessId
)
$ErrorActionPreference = "Stop"
$oldInternal = Join-Path $Target "_internal.update-old"
$currentInternal = Join-Path $Target "_internal"
$currentExe = Join-Path $Target $Executable
$oldExe = "$currentExe.update-old"
try {
    Wait-Process -Id $ProcessId -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 600

    if (Test-Path -LiteralPath $oldInternal) {
        Remove-Item -LiteralPath $oldInternal -Recurse -Force
    }
    if (Test-Path -LiteralPath $oldExe) {
        Remove-Item -LiteralPath $oldExe -Force
    }
    if (Test-Path -LiteralPath $currentInternal) {
        Move-Item -LiteralPath $currentInternal -Destination $oldInternal
    }
    if (Test-Path -LiteralPath $currentExe) {
        Move-Item -LiteralPath $currentExe -Destination $oldExe
    }

    Get-ChildItem -LiteralPath $Source -Force | ForEach-Object {
        if ($_.Name -notin @("data", "logs")) {
            $destination = Join-Path $Target $_.Name
            if ($_.PSIsContainer) {
                Copy-Item -LiteralPath $_.FullName -Destination $destination `
                    -Recurse -Force
            } else {
                Copy-Item -LiteralPath $_.FullName -Destination $destination `
                    -Force
            }
        }
    }

    if (Test-Path -LiteralPath $oldInternal) {
        Remove-Item -LiteralPath $oldInternal -Recurse -Force
    }
    if (Test-Path -LiteralPath $oldExe) {
        Remove-Item -LiteralPath $oldExe -Force
    }

    Start-Process -FilePath $currentExe `
        -WorkingDirectory $Target
} catch {
    if (Test-Path -LiteralPath $currentInternal) {
        Remove-Item -LiteralPath $currentInternal -Recurse -Force `
            -ErrorAction SilentlyContinue
    }
    if (Test-Path -LiteralPath $oldInternal) {
        Move-Item -LiteralPath $oldInternal -Destination $currentInternal `
            -Force -ErrorAction SilentlyContinue
    }
    if (Test-Path -LiteralPath $oldExe) {
        Copy-Item -LiteralPath $oldExe -Destination $currentExe `
            -Force -ErrorAction SilentlyContinue
    }
    $_ | Out-File -FilePath (Join-Path $Target "update_error.log") `
        -Encoding utf8
    if (Test-Path -LiteralPath $currentExe) {
        Start-Process -FilePath $currentExe -WorkingDirectory $Target
    }
}
""".strip(),
        encoding="utf-8",
    )

    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_path),
            "-Source",
            str(package_dir),
            "-Target",
            str(target_dir),
            "-Executable",
            executable_name,
            "-ProcessId",
            str(os.getpid()),
        ],
        creationflags=creation_flags,
        close_fds=True,
    )


class UpdateWorker(QThread):
    checked = pyqtSignal(object)
    progress = pyqtSignal(int)
    package_ready = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(
        self,
        repository: str,
        release: dict[str, Any] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.repository = repository
        self.release = release

    def run(self) -> None:
        try:
            if self.release is None:
                release = fetch_latest_release(self.repository)
                self.checked.emit(release)
            else:
                package = download_release(
                    self.release, self.progress.emit
                )
                self.package_ready.emit(package)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                self.failed.emit(
                    "Không tìm thấy release hoặc repository đang để private"
                )
            else:
                self.failed.emit(f"GitHub trả về HTTP {exc.code}")
        except Exception as exc:
            self.failed.emit(str(exc))
