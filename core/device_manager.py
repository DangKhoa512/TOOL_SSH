"""
device_manager.py - Quản lý danh sách thiết bị iPhone
Lưu trữ dữ liệu bằng JSON
"""
import json
import os
import uuid
from typing import Dict, List, Optional

from core.logger import logger

DATA_DIR = "data"
DEVICES_FILE = os.path.join(DATA_DIR, "devices.json")


class DeviceManager:
    """CRUD thiết bị, lưu/đọc từ file JSON."""

    def __init__(self) -> None:
        os.makedirs(DATA_DIR, exist_ok=True)
        self._devices: List[dict] = []
        self.load()

    # ---------------------------------------------------------------
    # Load / Save
    # ---------------------------------------------------------------

    def load(self) -> None:
        """Đọc danh sách thiết bị từ file JSON."""
        if not os.path.exists(DEVICES_FILE):
            self._devices = []
            return

        try:
            with open(DEVICES_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                self._devices = data
                logger.info(f"[DM] Đã load {len(self._devices)} thiết bị")
            else:
                logger.error("[DM] File devices.json không hợp lệ")
                self._devices = []
        except Exception as e:
            logger.error(f"[DM] Lỗi đọc file: {e}")
            self._devices = []

    def save(self) -> None:
        """Lưu danh sách thiết bị ra file JSON."""
        try:
            with open(DEVICES_FILE, "w", encoding="utf-8") as f:
                json.dump(self._devices, f, indent=2, ensure_ascii=False)
            logger.debug(f"[DM] Đã lưu {len(self._devices)} thiết bị")
        except Exception as e:
            logger.error(f"[DM] Lỗi ghi file: {e}")

    # ---------------------------------------------------------------
    # CRUD
    # ---------------------------------------------------------------

    def add_device(self, data: dict) -> dict:
        """
        Thêm thiết bị mới. Tự động điền giá trị mặc định.
        :return: dict thiết bị đã tạo (có trường 'id')
        """
        device = {
            "id": str(uuid.uuid4()),
            "name": data.get("name", "iPhone"),
            "ip": data.get("ip", ""),
            "port": int(data.get("port", 22)),
            "username": data.get("username", "root"),
            "password": data.get("password", "alpine"),
            "jailbreak_type": data.get("jailbreak_type", "auto"),
            "notes": data.get("notes", ""),
            "online": False,
        }
        self._devices.append(device)
        self.save()
        logger.info(f"[DM] Thêm thiết bị: {device['name']} ({device['ip']})")
        return device

    def update_device(self, device_id: str, data: dict) -> bool:
        """Cập nhật thông tin thiết bị theo ID."""
        for i, dev in enumerate(self._devices):
            if dev.get("id") == device_id:
                # Không cho phép thay đổi ID
                data.pop("id", None)
                self._devices[i].update(data)
                self.save()
                logger.info(f"[DM] Cập nhật: {self._devices[i]['name']}")
                return True
        logger.warning(f"[DM] Không tìm thấy device_id: {device_id}")
        return False

    def remove_device(self, device_id: str) -> bool:
        """Xóa thiết bị theo ID."""
        before = len(self._devices)
        self._devices = [d for d in self._devices if d.get("id") != device_id]
        if len(self._devices) < before:
            self.save()
            logger.info(f"[DM] Đã xóa thiết bị ID: {device_id}")
            return True
        return False

    def get_device(self, device_id: str) -> Optional[dict]:
        """Tìm thiết bị theo ID."""
        for dev in self._devices:
            if dev.get("id") == device_id:
                return dict(dev)
        return None

    def get_all_devices(self) -> List[dict]:
        """Lấy toàn bộ danh sách thiết bị (bản sao)."""
        return [dict(d) for d in self._devices]

    def set_online_status(self, device_id: str, online: bool) -> None:
        """Cập nhật trạng thái online/offline."""
        for dev in self._devices:
            if dev.get("id") == device_id:
                dev["online"] = online
                return

    def import_from_txt(self, txt_path: str) -> List[dict]:
        """
        Import nhiều IP từ file text (mỗi dòng một IP hoặc IP:port).
        Hỗ trợ comment bằng #
        """
        imported = []
        try:
            with open(txt_path, "r", encoding="utf-8") as f:
                lines = f.readlines()

            for line in lines:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue

                parts = line.split(":")
                ip = parts[0].strip()
                port = int(parts[1].strip()) if len(parts) > 1 else 22

                if not ip:
                    continue

                device = self.add_device(
                    {
                        "name": f"iPhone ({ip})",
                        "ip": ip,
                        "port": port,
                    }
                )
                imported.append(device)

            logger.info(f"[DM] Import {len(imported)} thiết bị từ {txt_path}")

        except Exception as e:
            logger.error(f"[DM] Lỗi import: {e}")

        return imported

    # ---------------------------------------------------------------
    # Properties
    # ---------------------------------------------------------------

    @property
    def count(self) -> int:
        return len(self._devices)
