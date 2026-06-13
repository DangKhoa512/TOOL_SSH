"""
tweak_tab.py - Tab quản lý repo, cài package, cài file .deb
"""
from __future__ import annotations

import os
from typing import List, Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from ui.device_picker import DevicePicker

import json

from core.device_manager import DeviceManager
from core.logger import logger
from core.tweak_manager import TweakManager, FAVORITE_REPOS_FILE, DEFAULT_REPOS
from core.worker import TweakWorker


# ===================================================================
# Helper functions cho favorite repos (không cần SSH)
# ===================================================================

def _load_fav_repos() -> List[str]:
    """Đọc danh sách repo yêu thích từ file local."""
    os.makedirs("data", exist_ok=True)
    if not os.path.exists(FAVORITE_REPOS_FILE):
        return list(DEFAULT_REPOS)
    try:
        with open(FAVORITE_REPOS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else list(DEFAULT_REPOS)
    except Exception:
        return list(DEFAULT_REPOS)


def _save_fav_repos(repos: List[str]) -> None:
    """Lưu danh sách repo yêu thích."""
    os.makedirs("data", exist_ok=True)
    try:
        with open(FAVORITE_REPOS_FILE, "w", encoding="utf-8") as f:
            json.dump(repos, f, indent=2, ensure_ascii=False)
    except Exception as e:
        logger.error(f"Lỗi lưu favorite repos: {e}")


class TweakTab(QWidget):
    """Tab quản lý repo / tweak / package / deb."""

    log_signal = pyqtSignal(str)

    def __init__(self, device_manager: DeviceManager) -> None:
        super().__init__()
        self.dm = device_manager
        self._worker: Optional[TweakWorker] = None
        self._build_ui()
        self.refresh_devices()

    # ---------------------------------------------------------------
    # Build UI
    # ---------------------------------------------------------------

    def _build_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        # ---- LEFT: Device selection ----
        left = QWidget()
        left.setMaximumWidth(300)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(0)

        self.device_picker = DevicePicker(
            self.dm,
            title="📱 Chọn thiết bị",
            show_workers=True,
            workers_range=(1, 5),
            workers_default=2,
        )
        self.device_picker.spin_workers.setToolTip("Số thiết bị xử lý cùng lúc")
        left_layout.addWidget(self.device_picker)
        layout.addWidget(left)

        # ---- RIGHT: Sub-tabs ----
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(8)

        self.sub_tabs = QTabWidget()
        self.sub_tabs.addTab(self._build_repo_tab(), "🌐 Repo")
        self.sub_tabs.addTab(self._build_package_tab(), "📦 Package")
        self.sub_tabs.addTab(self._build_deb_tab(), "🗃 File .deb")
        right_layout.addWidget(self.sub_tabs)

        # Output log
        grp_out = QGroupBox("📄 Kết quả")
        grp_out_layout = QVBoxLayout(grp_out)

        ctrl_row = QHBoxLayout()
        lbl_out = QLabel("Log kết quả:")
        lbl_out.setProperty("class", "subtitle")
        self.btn_clear = QPushButton("🗑 Xóa")
        self.btn_clear.setProperty("class", "secondary")
        self.btn_clear.setMaximumWidth(80)
        ctrl_row.addWidget(lbl_out)
        ctrl_row.addStretch()
        ctrl_row.addWidget(self.btn_clear)

        self.output_text = QPlainTextEdit()
        self.output_text.setReadOnly(True)
        self.output_text.setMinimumHeight(180)
        self.output_text.setPlaceholderText("Kết quả sẽ hiển thị ở đây...")

        grp_out_layout.addLayout(ctrl_row)
        grp_out_layout.addWidget(self.output_text)
        right_layout.addWidget(grp_out)

        # Stop button
        self.btn_stop = QPushButton("⏹ Dừng")
        self.btn_stop.setProperty("class", "danger")
        self.btn_stop.setEnabled(False)
        right_layout.addWidget(self.btn_stop)

        layout.addWidget(right, 1)

        # ---- Connect shared signals ----
        self.btn_stop.clicked.connect(self._on_stop)
        self.btn_clear.clicked.connect(self.output_text.clear)

    # ---------------------------------------------------------------
    # Sub-tab: Repo
    # ---------------------------------------------------------------

    def _build_repo_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setSpacing(10)

        # Danh sách repo yêu thích (local)
        grp_fav = QGroupBox("⭐ Repo yêu thích")
        grp_fav_layout = QVBoxLayout(grp_fav)

        self.fav_list = QListWidget()
        self.fav_list.setMaximumHeight(140)
        self.fav_list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self._populate_fav_repos()

        fav_btn_row = QHBoxLayout()
        self.btn_fav_add = QPushButton("➕ Lưu yêu thích")
        self.btn_fav_add.setProperty("class", "secondary")
        self.btn_fav_remove = QPushButton("🗑 Xóa yêu thích")
        self.btn_fav_remove.setProperty("class", "secondary")
        fav_btn_row.addWidget(self.btn_fav_add)
        fav_btn_row.addWidget(self.btn_fav_remove)

        grp_fav_layout.addWidget(self.fav_list)
        grp_fav_layout.addLayout(fav_btn_row)
        layout.addWidget(grp_fav)

        # Nhập repo URL
        grp_add = QGroupBox("➕ Thêm Repo")
        grp_add_layout = QVBoxLayout(grp_add)

        lbl_hint = QLabel("Nhập URL repo (mỗi dòng một repo):")
        lbl_hint.setProperty("class", "subtitle")

        self.repo_input = QPlainTextEdit()
        self.repo_input.setMaximumHeight(90)
        self.repo_input.setPlaceholderText(
            "https://repo.chariz.com/\nhttps://havoc.app/\nhttps://build.frida.re/"
        )

        # Checkbox tuỳ chọn update
        from PyQt6.QtWidgets import QCheckBox
        self.chk_update_after = QCheckBox("Tự update repo sau khi thêm (chỉ update repo mới — nhanh)")
        self.chk_update_after.setChecked(True)

        repo_btn_row = QHBoxLayout()
        self.btn_add_repo = QPushButton("🌐 Thêm Repo")
        self.btn_add_repo.setProperty("class", "success")
        self.btn_apt_update = QPushButton("🔄 apt update TẤT CẢ")
        self.btn_apt_update.setProperty("class", "secondary")
        self.btn_apt_update.setToolTip("Update toàn bộ repo — mất 1-3 phút")
        repo_btn_row.addWidget(self.btn_add_repo)
        repo_btn_row.addWidget(self.btn_apt_update)

        grp_add_layout.addWidget(lbl_hint)
        grp_add_layout.addWidget(self.repo_input)
        grp_add_layout.addWidget(self.chk_update_after)
        grp_add_layout.addLayout(repo_btn_row)
        layout.addWidget(grp_add)
        layout.addStretch()

        # Connect
        self.fav_list.itemDoubleClicked.connect(self._on_fav_use)
        self.btn_fav_add.clicked.connect(self._on_fav_add)
        self.btn_fav_remove.clicked.connect(self._on_fav_remove)
        self.btn_add_repo.clicked.connect(self._on_add_repo)
        self.btn_apt_update.clicked.connect(self._on_apt_update)

        return widget

    # ---------------------------------------------------------------
    # Sub-tab: Package
    # ---------------------------------------------------------------

    def _build_package_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setSpacing(10)

        grp = QGroupBox("📦 Cài Package qua apt")
        grp_layout = QVBoxLayout(grp)

        lbl = QLabel("Nhập tên package (mỗi dòng một package):")
        lbl.setProperty("class", "subtitle")

        self.pkg_input = QPlainTextEdit()
        self.pkg_input.setPlaceholderText(
            "filza\nopenssh\nsudo\nzip\nunzip\ncurl\nwget"
        )

        btn_row = QHBoxLayout()
        self.btn_install_pkg = QPushButton("📦 Cài Package")
        self.btn_install_pkg.setProperty("class", "success")
        self.btn_install_pkg.setMinimumHeight(38)

        lbl_warn = QLabel(
            "⚠️ Cần kết nối internet trên thiết bị và repo đã được thêm."
        )
        lbl_warn.setProperty("class", "warning")
        lbl_warn.setWordWrap(True)

        btn_row.addWidget(self.btn_install_pkg)

        grp_layout.addWidget(lbl)
        grp_layout.addWidget(self.pkg_input)
        grp_layout.addWidget(lbl_warn)
        grp_layout.addLayout(btn_row)
        layout.addWidget(grp)
        layout.addStretch()

        self.btn_install_pkg.clicked.connect(self._on_install_packages)

        return widget

    # ---------------------------------------------------------------
    # Sub-tab: Deb
    # ---------------------------------------------------------------

    def _build_deb_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setSpacing(10)

        grp = QGroupBox("🗃 Upload và cài file .deb")
        grp_layout = QVBoxLayout(grp)

        lbl_flow = QLabel(
            "Quy trình:\n"
            "1️⃣  Upload .deb vào /var/mobile/Downloads/\n"
            "2️⃣  Chạy: dpkg -i file.deb\n"
            "3️⃣  Fix dependency: apt -f install -y"
        )
        lbl_flow.setProperty("class", "subtitle")
        lbl_flow.setWordWrap(True)

        pick_row = QHBoxLayout()
        self.lbl_deb_path = QLabel("Chưa chọn file .deb")
        self.lbl_deb_path.setProperty("class", "subtitle")
        self.lbl_deb_path.setWordWrap(True)

        self.btn_pick_deb = QPushButton("📂 Chọn file .deb")
        self.btn_pick_deb.setProperty("class", "secondary")
        self.btn_pick_deb.setMaximumWidth(160)
        pick_row.addWidget(self.lbl_deb_path, 1)
        pick_row.addWidget(self.btn_pick_deb)

        self.btn_install_deb = QPushButton("🗃 Upload & Cài .deb")
        self.btn_install_deb.setProperty("class", "success")
        self.btn_install_deb.setMinimumHeight(40)

        lbl_warn = QLabel(
            "⚠️  Sẽ hiện confirm trước khi cài. Đảm bảo .deb tương thích với thiết bị."
        )
        lbl_warn.setProperty("class", "warning")
        lbl_warn.setWordWrap(True)

        grp_layout.addWidget(lbl_flow)
        grp_layout.addLayout(pick_row)
        grp_layout.addWidget(lbl_warn)
        grp_layout.addWidget(self.btn_install_deb)
        layout.addWidget(grp)
        layout.addStretch()

        self._deb_path: Optional[str] = None
        self.btn_pick_deb.clicked.connect(self._on_pick_deb)
        self.btn_install_deb.clicked.connect(self._on_install_deb)

        return widget

    # ---------------------------------------------------------------
    # Device list
    # ---------------------------------------------------------------

    def refresh_devices(self) -> None:
        self.device_picker.refresh()

    def _get_checked_devices(self) -> List[dict]:
        return self.device_picker.get_checked()

    @property
    def spin_workers(self):
        return self.device_picker.spin_workers

    # ---------------------------------------------------------------
    # Favorite repos
    # ---------------------------------------------------------------

    def _populate_fav_repos(self) -> None:
        """Đọc và hiển thị repo yêu thích từ file local."""
        self.fav_list.clear()
        try:
            repos = _load_fav_repos()
            for repo in repos:
                self.fav_list.addItem(repo)
        except Exception:
            pass

    def _on_fav_use(self, item: QListWidgetItem) -> None:
        """Điền repo từ yêu thích vào ô nhập."""
        url = item.text()
        current = self.repo_input.toPlainText().strip()
        if url not in current:
            self.repo_input.setPlainText(
                (current + "\n" + url).strip()
            )

    def _on_fav_add(self) -> None:
        """Lưu URL đang nhập vào yêu thích."""
        text = self.repo_input.toPlainText().strip()
        urls = [u.strip() for u in text.splitlines() if u.strip()]
        if not urls:
            QMessageBox.warning(self, "Lỗi", "Nhập URL repo trước!")
            return

        try:
            repos = _load_fav_repos()
            for url in urls:
                if url not in repos:
                    repos.append(url)
            _save_fav_repos(repos)
        except Exception:
            pass

        self._populate_fav_repos()
        QMessageBox.information(self, "Thành công", f"Đã lưu {len(urls)} repo yêu thích.")

    def _on_fav_remove(self) -> None:
        item = self.fav_list.currentItem()
        if not item:
            QMessageBox.information(self, "Thông báo", "Chọn repo để xóa khỏi yêu thích.")
            return

        url = item.text()
        try:
            repos = _load_fav_repos()
            repos = [r for r in repos if r != url]
            _save_fav_repos(repos)
        except Exception:
            pass
        self._populate_fav_repos()

    # ---------------------------------------------------------------
    # Repo actions
    # ---------------------------------------------------------------

    def _on_add_repo(self) -> None:
        devices = self._get_checked_devices()
        if not devices:
            QMessageBox.warning(self, "Lỗi", "Chưa chọn thiết bị!")
            return

        repos_text = self.repo_input.toPlainText().strip()
        urls = [u.strip() for u in repos_text.splitlines() if u.strip()]
        if not urls:
            QMessageBox.warning(self, "Lỗi", "Nhập ít nhất một URL repo!")
            return

        # Xác nhận
        names = "\n".join(f"  • {d['name']}" for d in devices)
        repos_list = "\n".join(f"  + {u}" for u in urls)
        reply = QMessageBox.question(
            self,
            "Xác nhận thêm repo",
            f"Thêm {len(urls)} repo vào {len(devices)} thiết bị?\n\nRepo:\n{repos_list}\n\nThiết bị:\n{names}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self._append_output(
            f"{'='*50}\n▶ Thêm {len(urls)} repo vào {len(devices)} thiết bị\n{'='*50}"
        )

        # Đọc tuỳ chọn update
        run_update = self.chk_update_after.isChecked()

        # Thêm từng repo lần lượt
        for url in urls:
            self._run_tweak_action(devices, "add_repo", repo_url=url, run_update=run_update)

    def _on_apt_update(self) -> None:
        devices = self._get_checked_devices()
        if not devices:
            QMessageBox.warning(self, "Lỗi", "Chưa chọn thiết bị!")
            return

        self._append_output(
            f"{'='*50}\n▶ apt update trên {len(devices)} thiết bị\n{'='*50}"
        )
        self._run_tweak_action(devices, "apt_update")

    # ---------------------------------------------------------------
    # Package actions
    # ---------------------------------------------------------------

    def _on_install_packages(self) -> None:
        devices = self._get_checked_devices()
        if not devices:
            QMessageBox.warning(self, "Lỗi", "Chưa chọn thiết bị!")
            return

        text = self.pkg_input.toPlainText().strip()
        packages = [p.strip() for p in text.splitlines() if p.strip()]
        if not packages:
            QMessageBox.warning(self, "Lỗi", "Nhập ít nhất một tên package!")
            return

        names = "\n".join(f"  • {d['name']}" for d in devices)
        pkg_list = "\n".join(f"  + {p}" for p in packages)
        reply = QMessageBox.question(
            self,
            "⚠️ Xác nhận cài package",
            f"Cài {len(packages)} package trên {len(devices)} thiết bị?\n\nPackage:\n{pkg_list}\n\nThiết bị:\n{names}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self._append_output(
            f"{'='*50}\n▶ Cài {len(packages)} package trên {len(devices)} thiết bị\n{'='*50}"
        )
        self._run_tweak_action(devices, "install_packages", packages=packages)

    # ---------------------------------------------------------------
    # Deb actions
    # ---------------------------------------------------------------

    def _on_pick_deb(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Chọn file .deb", "", "Debian Package (*.deb);;All Files (*)"
        )
        if path:
            self._deb_path = path
            fname = os.path.basename(path)
            size = os.path.getsize(path)
            size_mb = size / (1024 * 1024)
            self.lbl_deb_path.setText(f"📦 {fname}  ({size_mb:.1f} MB)")

    def _on_install_deb(self) -> None:
        if not self._deb_path or not os.path.exists(self._deb_path):
            QMessageBox.warning(self, "Lỗi", "Chưa chọn file .deb hợp lệ!")
            return

        devices = self._get_checked_devices()
        if not devices:
            QMessageBox.warning(self, "Lỗi", "Chưa chọn thiết bị!")
            return

        fname = os.path.basename(self._deb_path)
        names = "\n".join(f"  • {d['name']}" for d in devices)
        reply = QMessageBox.question(
            self,
            "⚠️ Xác nhận cài .deb",
            f"Upload và cài '{fname}' trên {len(devices)} thiết bị?\n\n{names}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self._append_output(
            f"{'='*50}\n▶ Cài '{fname}' trên {len(devices)} thiết bị\n{'='*50}"
        )
        self._run_tweak_action(devices, "install_deb", deb_path=self._deb_path)

    # ---------------------------------------------------------------
    # Worker helper
    # ---------------------------------------------------------------

    def _run_tweak_action(
        self, devices: List[dict], action: str, **kwargs
    ) -> None:
        """Khởi động TweakWorker cho một hành động."""
        if self._worker and self._worker.isRunning():
            self._worker.request_stop()
            self._worker.wait(2000)

        self._set_busy(True)

        self._worker = TweakWorker(
            devices=devices,
            action=action,
            max_workers=self.spin_workers.value(),
            **kwargs,
        )
        self._worker.log_signal.connect(self._append_output)
        self._worker.device_result_signal.connect(self._on_result)
        self._worker.finished_signal.connect(
            lambda ok, msg: self._set_busy(False)
        )
        self._worker.start()

    def _on_result(self, device_id: str, success: bool, msg: str) -> None:
        dev = self.dm.get_device(device_id)
        dev_name = dev["name"] if dev else device_id
        icon = "✅" if success else "❌"

        # Rút gọn output apt dài — chỉ giữ dòng quan trọng
        lines = msg.splitlines() if msg else []
        important = []
        for line in lines:
            l = line.strip()
            if not l:
                continue
            # Bỏ progress bar / dòng rác của apt
            if l.startswith(("Get:", "Hit:", "Ign:", "Fetched", "Reading",
                              "Building", "Selecting", "Preparing",
                              "Unpacking", "Setting up", "Processing")):
                important.append(l)
            elif any(kw in l.lower() for kw in ("error", "lỗi", "fail",
                                                  "warning", "unable",
                                                  "couldn't", "no such")):
                important.append(f"⚠ {l}")
            elif l.startswith(("===", "exit:")):
                important.append(l)

        summary = "\n".join(important) if important else (msg[:400] if msg else "")
        self._append_output(f"{icon} [{dev_name}]:\n{summary}\n{'─'*40}")

    def _on_stop(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.request_stop()
            self._append_output("[STOP] Đang dừng...")

    def _append_output(self, msg: str) -> None:
        self.output_text.appendPlainText(msg)
        sb = self.output_text.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _set_busy(self, busy: bool) -> None:
        for btn in [
            self.btn_add_repo, self.btn_apt_update,
            self.btn_install_pkg, self.btn_install_deb,
        ]:
            btn.setEnabled(not busy)
        self.btn_stop.setEnabled(busy)
