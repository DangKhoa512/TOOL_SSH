# Deploy và cập nhật

## Thiết lập lần đầu

1. Tạo repository GitHub.
2. Thêm remote và push source:

```powershell
git remote add origin https://github.com/OWNER/REPOSITORY.git
git branch -M main
git push -u origin main
```

GitHub Actions sẽ tự ghi đúng `OWNER/REPOSITORY` vào
`update_config.json` khi build bản phát hành.

## Phát hành phiên bản

1. Đổi `APP_VERSION` trong `core/app_info.py`.
2. Commit thay đổi.
3. Tạo tag trùng với phiên bản:

```powershell
git tag v1.1.0
git push origin main --tags
```

Workflow sẽ build và tạo GitHub Release gồm:

- `iPhone_SSH_Manager-windows.zip`
- `iPhone_SSH_Manager-windows.zip.sha256`

## Dữ liệu được giữ lại

Updater không đóng gói và không thay đổi:

- `data/`
- `logs/`

Khi cập nhật, EXE, `_internal/`, icon và các tài nguyên ứng dụng được thay
thế. Tool tự đóng, cập nhật, rồi mở lại.
