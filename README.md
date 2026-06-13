# 📱 iPhone SSH Manager — Jailbreak Tool

Tool quản lý iPhone jailbreak qua SSH, hỗ trợ **rootless / roothide / rootful**.
Chạy trên **Windows** bằng **Python 3.11+** với giao diện **PyQt6**.

---

## 🚀 Tính Năng

| Tính năng | Chi tiết |
|-----------|----------|
| 📱 Quản lý thiết bị | Thêm/sửa/xóa, import từ file .txt |
| 📁 Truyền file | Upload file/thư mục đệ quy tới nhiều máy, progress realtime |
| ⚡ Lệnh nhanh | Respring, Reboot userspace, Reboot, lệnh tùy chỉnh |
| 🔧 Repo/Tweak | Thêm/xóa Cydia repo, apt install, upload & cài .deb |
| 📋 Log realtime | Ghi log file, xem trong UI, lưu ra file |
| 🔀 Đa luồng | Xử lý nhiều máy song song, không block UI |
| 🛡️ An toàn | Confirm dialog trước reboot/install, validate path |

---

## 🛠️ Cài Đặt

### Bước 1: Cài Python 3.11+

Tải từ: https://www.python.org/downloads/

Trong quá trình cài đặt, **tích vào "Add Python to PATH"**.

Kiểm tra:
```
python --version
```

### Bước 2: Cài dependencies

Mở terminal trong thư mục TOOL_SSH:

```bash
pip install -r requirements.txt
```

Hoặc cài thủ công:

```bash
pip install PyQt6 paramiko cryptography bcrypt
```

### Bước 3: Chạy tool

```bash
python main.py
```

---

## 🗂️ Cấu Trúc Project

```
TOOL_SSH/
├── main.py                     # Entry point
├── requirements.txt
├── README.md
│
├── core/                       # Logic nghiệp vụ
│   ├── ssh_client.py           # SSH/SFTP + detect jailbreak
│   ├── device_manager.py       # CRUD thiết bị (JSON)
│   ├── file_transfer.py        # Upload với retry/validation
│   ├── tweak_manager.py        # Repo/package/deb
│   ├── worker.py               # QThread + ThreadPoolExecutor
│   └── logger.py               # Logging + Qt signal
│
├── ui/                         # Giao diện PyQt6
│   ├── main_window.py          # Cửa sổ chính + stylesheet
│   ├── device_tab.py           # Tab thiết bị
│   ├── transfer_tab.py         # Tab truyền file
│   ├── command_tab.py          # Tab lệnh nhanh
│   ├── tweak_tab.py            # Tab repo/tweak
│   └── log_tab.py              # Tab log
│
├── data/
│   ├── devices.json            # Database thiết bị
│   └── favorite_repos.json     # Repo yêu thích
│
└── logs/
    └── tool.log                # File log (tự tạo)
```

---

## 📖 Hướng Dẫn Sử Dụng

### Tab 1 — Thiết Bị

1. Nhấn **➕ Thêm** để thêm iPhone mới
2. Điền: Tên, IP, Port (22), Username (root), Password (alpine)
3. Chọn **Jailbreak**: Auto / Rootless / Rootful
4. Nhấn **🔍 Ping tất cả** để kiểm tra kết nối
5. Import hàng loạt: tạo file .txt (mỗi dòng một IP), nhấn **📂 Import TXT**

**Format file IP.txt:**
```
192.168.1.100
192.168.1.101:22
192.168.1.102
```

---

### Tab 2 — Truyền File

1. Nhấn **📄 Chọn File** hoặc **📁 Chọn Thư Mục**
2. Chọn đường dẫn đích (hoặc nhập tay)
3. Tích chọn thiết bị đích
4. Nhấn **🚀 Bắt đầu Upload**

**Đường dẫn gợi ý cho Rootless:**
- `/var/mobile/Downloads/` — thư mục tải về
- `/var/jb/Library/` — thư viện jailbreak
- `/var/jb/usr/bin/` — binary tùy chỉnh

---

### Tab 3 — Lệnh Nhanh

| Nút | Lệnh thực thi |
|-----|---------------|
| Respring | `sbreload` → `killall SpringBoard` → `launchctl reboot userspace` |
| Userspace Reboot | `launchctl reboot userspace` |
| Reboot | `reboot` |

**Lệnh tùy chỉnh:** nhập lệnh bất kỳ, PATH jailbreak được tự động export.

---

### Tab 4 — Repo / Tweak

**Thêm repo:**
1. Nhập URL vào ô text (nhiều dòng = nhiều repo)
2. Nhấn **🌐 Thêm Repo**

**Cài package:**
```
filza
openssh
sudo
zip
unzip
curl
```

**Cài file .deb:**
1. Nhấn **📂 Chọn file .deb**
2. Nhấn **🗃 Upload & Cài .deb**

---

## 📦 Build EXE bằng PyInstaller

### Cài PyInstaller

```bash
pip install pyinstaller
```

### Build

```bash
pyinstaller --onefile --windowed --name "iPhone_SSH_Manager" main.py
```

Hoặc build với icon:

```bash
pyinstaller --onefile --windowed --name "iPhone_SSH_Manager" --icon=icon.ico main.py
```

File exe sẽ nằm trong thư mục `dist/`.

### Build script (build.bat)

Tạo file `build.bat`:
```bat
@echo off
echo Building iPhone SSH Manager...
pip install pyinstaller
pyinstaller --onefile --windowed ^
    --name "iPhone_SSH_Manager" ^
    --add-data "data;data" ^
    --hidden-import "paramiko" ^
    --hidden-import "cryptography" ^
    main.py
echo Done! File: dist\iPhone_SSH_Manager.exe
pause
```

---

## 🐛 Xử Lý Lỗi Thường Gặp

### Lỗi: `ModuleNotFoundError: No module named 'PyQt6'`
```bash
pip install PyQt6
```

### Lỗi: `No module named '_lzma'` (Python 3.11 trên Windows)
```bash
pip install backports.lzma
```

### Lỗi: Kết nối SSH bị từ chối
- Kiểm tra iPhone và PC cùng mạng WiFi
- Kiểm tra OpenSSH đã cài trên thiết bị
- Mặc định password: `alpine`
- Thử ping IP từ cmd: `ping 192.168.1.xxx`

### Lỗi: `Authentication failed`
- Sai password SSH
- Thử đổi password: `passwd` trên thiết bị
- Hoặc dùng Filza → settings SSH

### Lỗi: `dpkg: error processing package`
- Thường do .deb không tương thích với iOS version / kiến trúc
- Kiểm tra: arm64 (iPhone 5s trở lên)
- Với rootless: cần .deb được build cho rootless

### Lỗi PyInstaller: `Failed to execute script`
```bash
pyinstaller --onefile --console main.py
```
Chạy console version để xem lỗi, sau đó sửa rồi build windowed.

### Lỗi: File exe chạy nhưng không tìm thấy data/
Thêm `--add-data "data;data"` vào lệnh pyinstaller.

---

## 🔐 Hỗ Trợ Rootless / Rootful

### Rootless / Roothide (Dopamine, Palera1n rootless, XinaA15...)

- Prefix: `/var/jb`
- Binaries: `/var/jb/usr/bin/`, `/var/jb/usr/sbin/`
- Sources: `/var/jb/etc/apt/sources.list.d/`
- PATH export tự động:
  ```
  export PATH=/var/jb/usr/bin:/var/jb/usr/sbin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH
  ```

### Rootful (Palera1n rootful, checkra1n, unc0ver...)

- Prefix: (rỗng)
- Binaries: `/usr/bin/`, `/usr/sbin/`
- Sources: `/etc/apt/sources.list.d/`

**Tool tự detect:** khi kết nối, tool kiểm tra `/var/jb` để xác định loại jailbreak.

---

## ⚙️ Cấu Hình Mặc Định

| Tham số | Giá trị mặc định |
|---------|-----------------|
| SSH Port | 22 |
| Username | root |
| Password | alpine |
| Timeout | 15 giây |
| Retry | 3 lần |
| SSH Threads | 3 luồng song song |

---

## 📄 License

Tool này được tạo cho mục đích quản lý thiết bị cá nhân.
Chỉ sử dụng trên thiết bị bạn sở hữu.

---

*Made for jailbreak enthusiasts — rootless & rootful supported* 🍎
