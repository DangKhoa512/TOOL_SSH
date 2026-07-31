# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec file - iPhone SSH Manager
Build command : pyinstaller build.spec --noconfirm
Output folder : dist\iPhone_SSH_Manager\
Run           : dist\iPhone_SSH_Manager\iPhone_SSH_Manager.exe
"""

from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

block_cipher = None

# ------------------------------------------------------------------ #
#  PyQt6 – thu thập đầy đủ: DLL, plugins (platforms, styles, ...)   #
# ------------------------------------------------------------------ #
try:
    pyqt6_datas, pyqt6_binaries, pyqt6_hidden = collect_all('PyQt6')
except Exception as e:
    print(f"[WARN] collect_all('PyQt6') failed: {e}")
    pyqt6_datas, pyqt6_binaries, pyqt6_hidden = [], [], []

try:
    weng_datas, weng_binaries, weng_hidden = collect_all('PyQt6.QtWebEngineCore')
except Exception:
    weng_datas, weng_binaries, weng_hidden = [], [], []

# ------------------------------------------------------------------ #
#  Data files                                                         #
# ------------------------------------------------------------------ #
# Lưu ý: data/ KHÔNG bundle vào _internal vì main.py đọc từ cạnh exe.
# Build.bat sẽ copy data/ vào dist/iPhone_SSH_Manager/ sau khi build.
# icon.ico được copy sang cạnh exe trong bước post-build.
import os as _os
datas = []
if _os.path.exists('icon.ico'):
    datas += [('icon.ico', '.')]   # copy icon.ico vào root của dist folder
if _os.path.exists('update_config.json'):
    datas += [('update_config.json', '.')]
datas += pyqt6_datas
datas += weng_datas

for package in (
    'paramiko',
    'cryptography',
    'bcrypt',
    'cffi',
    'PyNaCl',
):
    try:
        datas += copy_metadata(package)
    except Exception as e:
        print(f"[WARN] copy_metadata('{package}') failed: {e}")

# ------------------------------------------------------------------ #
#  Binaries (Qt DLLs, OpenSSL, ...)                                  #
# ------------------------------------------------------------------ #
binaries = []
binaries += pyqt6_binaries
binaries += weng_binaries

# ------------------------------------------------------------------ #
#  Hidden imports                                                     #
# ------------------------------------------------------------------ #
hiddenimports = [
    # ---- PyQt6 ----
    'PyQt6',
    'PyQt6.QtCore',
    'PyQt6.QtWidgets',
    'PyQt6.QtGui',
    'PyQt6.QtNetwork',
    'PyQt6.sip',
    'PyQt6.QtWebEngineWidgets',
    'PyQt6.QtWebEngineCore',
    'PyQt6.QtWebChannel',

    # ---- Paramiko SSH ----
    'paramiko',
    'paramiko.transport',
    'paramiko.auth_handler',
    'paramiko.sftp',
    'paramiko.sftp_client',
    'paramiko.sftp_handle',
    'paramiko.sftp_server',
    'paramiko.ssh_exception',
    'paramiko.channel',
    'paramiko.agent',
    'paramiko.hostkeys',
    'paramiko.packet',
    'paramiko.message',
    'paramiko.kex_ecdh_nist',
    'paramiko.kex_curve25519',
    'paramiko.kex_gss_gex',
    'paramiko.kex_gss_group1',
    'paramiko.kex_gss_group14',

    # ---- Cryptography ----
    'cryptography',
    'cryptography.hazmat.primitives',
    'cryptography.hazmat.primitives.ciphers',
    'cryptography.hazmat.primitives.ciphers.algorithms',
    'cryptography.hazmat.primitives.ciphers.modes',
    'cryptography.hazmat.primitives.asymmetric',
    'cryptography.hazmat.primitives.asymmetric.rsa',
    'cryptography.hazmat.primitives.asymmetric.dsa',
    'cryptography.hazmat.primitives.asymmetric.ec',
    'cryptography.hazmat.primitives.asymmetric.ed25519',
    'cryptography.hazmat.primitives.asymmetric.ed448',
    'cryptography.hazmat.primitives.asymmetric.x25519',
    'cryptography.hazmat.primitives.asymmetric.x448',
    'cryptography.hazmat.primitives.hashes',
    'cryptography.hazmat.primitives.hmac',
    'cryptography.hazmat.primitives.kdf',
    'cryptography.hazmat.primitives.kdf.pbkdf2',
    'cryptography.hazmat.primitives.serialization',
    'cryptography.hazmat.primitives.serialization.ssh',
    'cryptography.hazmat.backends',
    'cryptography.hazmat.backends.openssl',
    'cryptography.hazmat.bindings.openssl.binding',
    'cryptography.fernet',
    'cryptography.x509',

    # ---- BCrypt ----
    'bcrypt',

    # ---- CFFI / OpenSSL runtime ----
    '_cffi_backend',
    'cffi',

    # ---- PyNaCl (dùng bởi paramiko cho Ed25519) ----
    'nacl',
    'nacl.bindings',
    'nacl.exceptions',
    'nacl.public',
    'nacl.signing',

    # ---- Requests (image downloader) ----
    'requests',
    'requests.adapters',
    'requests.sessions',
    'urllib3',
    'urllib3.util',
    'urllib3.util.retry',
    'certifi',
    'charset_normalizer',
    'idna',

    # ---- Stdlib dùng trong forge_installer / ai_generator ----
    'urllib.request',
    'urllib.parse',
    'urllib.error',
    'ssl',
    'subprocess',
    'json',
    're',

    # ---- OpenCV + NumPy (age filter) ----
    'cv2',
    'numpy',
    'numpy.core',
    'numpy.core._multiarray_umath',

    # ---- Core modules ----
    'core.ai_generator',
    'core.model_downloader',
    'core.forge_installer',
    'core.image_downloader',
    'core.age_filter',
    'core.vnc_client',

    # ---- UI modules ----
    'ui.ai_image_tab',
    'ui.tiktok_tab',
    'ui.autotouch_tab',
    'ui.lan_scan_tab',
    'ui.viewphone_tab',
]

# Thêm toàn bộ submodule của paramiko và cryptography
hiddenimports += pyqt6_hidden
hiddenimports += weng_hidden
hiddenimports += collect_submodules('paramiko')
hiddenimports += collect_submodules('cryptography')

# Loại bỏ duplicate
hiddenimports = list(dict.fromkeys(hiddenimports))

# ------------------------------------------------------------------ #
#  Analysis                                                           #
# ------------------------------------------------------------------ #
a = Analysis(
    ['main.py'],
    pathex=['.'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter', '_tkinter',
        'matplotlib', 'scipy',
        'pandas', 'IPython', 'jupyter',
        'test', 'unittest',
        'curses', 'readline',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(
    a.pure,
    a.zipped_data,
    cipher=block_cipher,
)

# ------------------------------------------------------------------ #
#  EXE  (--onedir mode: exe + folder)                                #
# ------------------------------------------------------------------ #
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,          # onedir: binaries trong COLLECT
    name='iPhone_SSH_Manager',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,                      # Tắt UPX để tránh AV false-positive
    console=False,                  # Không hiện cửa sổ console đen
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='icon.ico' if _os.path.exists('icon.ico') else None,
)

# ------------------------------------------------------------------ #
#  COLLECT – gom tất cả vào một thư mục                             #
# ------------------------------------------------------------------ #
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='iPhone_SSH_Manager',
)
