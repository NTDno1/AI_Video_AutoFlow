# AI Video AutoFlow (v2.1 — Windows Local-First)

Hệ thống tự động sản xuất video AI 100% và đăng tải giả lập người dùng lên **YouTube Studio & TikTok Studio** trực tiếp trên Windows (không dùng API YouTube/TikTok), tích hợp **9Router (`:20128`)**, **Daily Budget Ledger**, **Swarm Round-Robin**, **Audio-First (`Edge-TTS WordBoundary`)**, **Keyframe-First (`5A → 5B`)**, và **Admin Dashboard (`React + Vite`)**.

## Yêu cầu Hệ thống
- Windows 10/11, Python 3.11+ (đã test trên Python 3.13.14), Node.js 20+
- Google Chrome hoặc Microsoft Edge cài sẵn trên máy (tận dụng trực tiếp, không tải thêm Chromium nặng ổ `C:`)
- `9Router` chạy ở `http://localhost:20128` (tùy chọn; có sẵn Fallback Template nội bộ nếu `9Router` đang tắt)

## Cài đặt & Khởi chạy nhanh

1. Tạo file cấu hình môi trường:
   ```powershell
   Copy-Item .env.example .env
   ```
2. Cài đặt Backend (nếu chưa chạy):
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\pip.exe install -r backend\requirements.txt
   ```
3. Cài đặt Frontend:
   ```powershell
   cd frontend
   npm install
   cd ..
   ```
4. Khởi chạy toàn hệ thống bằng 1 click:
   - Chạy `start_autoflow.bat`, sau đó mở trình duyệt tại `http://127.0.0.1:5173`.

## Chạy Kiểm thử Tự động
```powershell
.\.venv\Scripts\pytest.exe backend\tests -v
```
