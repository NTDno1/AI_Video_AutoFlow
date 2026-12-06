# Kế hoạch Triển khai Dự án: AI Video AutoFlow v2.1 (Windows Local-First)

Tài liệu này mô tả kiến trúc, luồng xử lý, hợp đồng dữ liệu, cơ chế quản trị ngân sách/quota và lộ trình xây dựng hệ thống sản xuất video AI 100% và tự động đăng tải lên **YouTube & TikTok** chạy trực tiếp trên máy tính Windows (**Local-First**), tối ưu cho phần cứng phổ thông (**iGPU Intel UHD / 16GB RAM / ổ đĩa gọn nhẹ**) và không sử dụng API của nền tảng mạng xã hội.

---

## 1. Mục tiêu & 5 Nguyên tắc Kiến trúc Cốt lõi

### Mục tiêu chính
- **100% Video do AI tạo:** Tự động từ khâu lên ý tưởng, viết kịch bản phân cảnh, kiểm duyệt SEO, thu âm giọng đọc AI, căn phụ đề từng từ, sinh hình ảnh/video AI và hậu kỳ render hoàn chỉnh.
- **Trang Quản trị (Admin Dashboard):** Giao diện web local trực quan theo dõi pipeline, token 9Router, ngân sách ngày và trạng thái các worker theo thời gian thực.
- **Kết nối 9Router:** Theo dõi lượng token còn lại, tiêu thụ theo từng API Key / Provider / Tier và định tuyến LLM qua `http://localhost:20128`.
- **Quản trị Ngân sách & Swarm Pool:** Kiểm soát chặt tốc độ gọi (RPM) và trần chi tiêu ngày; tự động xoay vòng tài khoản Media/Video Gen và Browser Profile khi chạm ngưỡng hoặc gặp `429` mà không làm mất tiến trình đang chạy.
- **Giả lập hành vi người dùng (Không dùng API YouTube/TikTok):** Chạy trình duyệt thật (`Playwright` Headed + Persistent Chrome/Edge Profile) thao tác đăng tải lên YouTube Studio và TikTok Studio, tự tạm dừng an toàn khi gặp xác thực.

### 5 Nguyên tắc Kiến trúc Cốt lõi
1. **Single Source of Truth (`SQLite WAL`):** `SQLite` (bật `PRAGMA journal_mode=WAL` và `busy_timeout=5000`) là nguồn chuẩn duy nhất lưu trạng thái job, shot checkpoint, và sổ cái quota. Thư mục `media_workspace/` chỉ chứa file media và snapshot phục vụ kiểm tra.
2. **Process & Resource Isolation trên Windows:** Tách riêng Control Plane (`FastAPI` bind `127.0.0.1`, `WindowsProactorEventLoopPolicy`) khỏi tác vụ nặng (FFmpeg, Playwright). Khóa cứng **`MAX_CONCURRENT_BROWSERS = 1`** và **`MAX_CONCURRENT_FFMPEG = 1`** để không làm quá tải RAM/iGPU và tiết kiệm dung lượng ổ `C:` (giới hạn `WORKSPACE_MAX_GB = 3.0`, giới hạn cache trình duyệt `50 MB/profile`).
3. **Strict Responsibility Boundary:** `9Router` chịu trách nhiệm xoay vòng tài khoản LLM & 3-Tier Fallback; **Backend Swarm Pool** chỉ chịu trách nhiệm xoay vòng tài khoản **Media/Video Gen (Stage 5)** và **Channel Profiles (Stage 7)**.
4. **Audio-First Timing & Keyframe-First Visual:**
   - Stage 4 đo chính xác `actual_duration` từng scene qua `Edge-TTS WordBoundary` + `ffmpeg -i` trước khi sang Stage 5.
   - Stage 5 tách thành **`5A (Keyframe T2I)` → `5B (I2V / Motion)`** kết hợp **`last_frame.png` chaining**, giúp xoay vòng tài khoản hoặc swap model tại điểm chuyển cảnh mà **không bị lệch nhân vật/bối cảnh**.
5. **Safe Human-in-the-Loop & Idempotency:** Tuyệt đối không vượt/giải CAPTCHA hay 2FA tự động (`PAUSED_AUTH_REQUIRED`). Mọi thao tác đăng tải đều qua trạng thái kiểm tra chống đăng trùng (`UPLOAD_SUBMITTED_UNVERIFIED`).

---

## 2. Kiến trúc Tổng thể (Local-First Architecture)

```mermaid
flowchart TB
    UI["Admin Dashboard (React + Vite + TypeScript) - 127.0.0.1:5173"]
    CTRL["Control Plane (FastAPI 127.0.0.1:8000 + SQLite WAL + State Machine + Budget Ledger + Profile Mutex + APScheduler)"]
    ROUTER["9Router Gateway (localhost:20128 - OpenAI Proxy /v1 + 3-Tier LLM Fallback + Telemetry)"]
    MEDIA["Media Pipeline (Edge-TTS WordBoundary + 5A Keyframe T2I + 5B Swarm I2V/KenBurns + FFmpeg Slot)"]
    BROWSER["Browser Worker Slot (System Chrome/Edge Headed + Per-Profile Mutex + Platform Adapters)"]

    UI <-->|REST API + SSE| CTRL
    CTRL <-->|LLM Routing & Usage Stats| ROUTER
    CTRL -->|FFmpeg Slot = 1| MEDIA
    CTRL -->|Browser Slot = 1 & Mutex| BROWSER
```

### Tech Stack (Tối ưu Python 3.13 & Máy Không GPU Rời)
| Thành phần | Công nghệ chốt | Vai trò |
| :--- | :--- | :--- |
| **Control Plane & DB** | Python 3.13, `FastAPI` (`127.0.0.1`), `SQLite` (WAL + sync `SQLAlchemy`), `APScheduler` | State Machine, Crash Recovery, Token Bucket + Daily Budget Ledger, Profile Mutex |
| **Frontend (Admin)** | `React 18 + Vite + TypeScript`, `TailwindCSS`, `@xyflow/react`, `Recharts` | Giao diện quản trị local gọn nhẹ, sơ đồ DAG, phễu chuyển đổi, điều khiển duyệt/resume |
| **AI Gateway (LLM)** | `9Router` (`http://localhost:20128`) + Local Fallback Template | Proxy LLM đa tài khoản, 3-Tier Fallback, theo dõi token theo từng role key |
| **Media & Hậu kỳ** | `Edge-TTS` (`WordBoundary` → `.ass`), `Pillow` / Cloud T2I, `imageio-ffmpeg` (`H.264 yuv420p` + `AAC` + `faststart`) | Giọng đọc nhanh nhẹ trên CPU, phụ đề chuẩn 100% chính tả, chuẩn hóa màu `bt709` & `30fps` |
| **Browser Automation** | `Playwright` dùng **Chrome/Edge sẵn có trên máy** (`--disk-cache-size=50MB`) | Tiết kiệm ~400MB ổ C:, giả lập thao tác người dùng lên YouTube Studio & TikTok Studio |

---

## 3. Cấu trúc Thư mục Dự án & Bảo mật Local

```text
AI_Video_AutoFlow/
├── IMPLEMENTATION_PLAN.md          # Tài liệu kế hoạch triển khai v2.1
├── README.md                       # Hướng dẫn cài đặt & vận hành
├── start_autoflow.bat              # Script khởi chạy nhanh trên Windows
├── .env.example                    # Mẫu biến môi trường (127.0.0.1)
├── .gitignore                      # Chặn .venv/, browser_profiles/, media_workspace/, *.db*, .env
├── assets/
│   └── music/                      # Nhạc nền sạch bản quyền gắn nhãn theo mood
├── backend/
│   ├── app/
│   │   ├── main.py                 # Entry point FastAPI (ProactorEventLoop) + Recovery + API Routes
│   │   ├── config.py               # Cấu hình, Format Presets, resolve_ffmpeg_exe()
│   │   ├── database.py             # SQLite WAL engine & SessionLocal
│   │   ├── models.py               # SQLAlchemy models (Job, SceneShot, SwarmAccount, Ledger...)
│   │   ├── orchestrator/           # State Machine, Crash Recovery, SSE Broadcaster, Scheduler
│   │   ├── quota/                  # Token Bucket (RPM) + Daily Budget Ledger (Reserve/Commit/Refund)
│   │   ├── swarm/                  # Weighted Round-Robin Pool + Browser/FFmpeg Semaphores + Profile Mutex
│   │   ├── router9/                # Client kết nối 9Router (:20128) + Fallback an toàn
│   │   ├── agents/                 # Ideator (Dedup), Scriptwriter (Style Bible), Critique & SEO (max 2)
│   │   ├── media/                  # Edge-TTS WordBoundary, 5A Keyframe, 5B I2V/KenBurns, FFmpeg & Cleanup
│   │   └── uploader/
│   │       ├── human.py            # Bezier mouse, typing delay, Diagnostic Bundle saver
│   │       ├── adapters/           # YouTube Studio & TikTok Studio upload adapters
│   │       └── selectors/          # File JSON DOM selectors tách rời
│   ├── tests/
│   │   └── test_autoflow_e2e.py    # Bộ test tự động State Machine, Quota, Swarm & Pipeline E2E
│   └── requirements.txt
├── frontend/                       # Admin Dashboard (React + Vite + TypeScript)
├── browser_profiles/               # [IGNORED IN GIT] Chrome/Edge Persistent Profiles
└── media_workspace/                # [IGNORED IN GIT] Tài nguyên media theo job_id (trần 3GB)
```

---

## 4. State Machine, Crash Recovery & Hợp đồng Dữ liệu

### 4.1. Các Trạng thái Job & Shot
- **Job States:** `QUEUED`, `RUNNING`, `WAITING_APPROVAL`, `PAUSED_QUOTA`, `SCHEDULED_NEXT_WINDOW`, `PAUSED_AUTH_REQUIRED`, `UPLOAD_SUBMITTED_UNVERIFIED`, `FAILED_RETRYABLE`, `FAILED_FATAL`, `COMPLETED`, `CANCELLED`.
- **Shot-Level Checkpoints (`SceneShot`):** `PENDING` → `KEYFRAME_READY` → `SUBMITTED` (lưu `external_task_id` chống mất credit 2 lần) → `DONE` (lưu `clip_path` + `last_frame_path`) / `FAILED`.

### 4.2. Cơ chế Crash Recovery khi khởi động lại Windows
1. FastAPI `startup` chạy `startup_recovery_sweep(db)` trên SQLite.
2. Các Job bị ngắt ở `RUNNING` có `heartbeat_at` quá hạn (hoặc `Stage 7` trước khi xác minh URL) được chuyển về trạng thái phục hồi an toàn (`FAILED_RETRYABLE` hoặc `UPLOAD_SUBMITTED_UNVERIFIED`) và giải phóng các Profile Lock bị treo.

---

## 5. Luồng Sản xuất & Đăng tải 7 Giai đoạn (Audio-First + Keyframe-First)

```mermaid
flowchart LR
    S1["1. Ideation (Dedup)"] --> S2["2. Script + Style Bible"]
    S2 --> S3["3. Critique & SEO"]
    S3 -->|"Sua (max 2)"| S2
    S3 -->|"Approval Gate"| S4["4. Edge-TTS WordBoundary"]
    S4 --> S5A["5A. Keyframe T2I (1 Model)"]
    S5A --> S5B["5B. Swarm I2V / KenBurns"]
    S5B --> S6["6. FFmpeg Render + Look"]
    S6 --> S7["7. Upload (Mutex + Idempotent)"]
    S7 -.->|"Captcha / 2FA"| AUTH["PAUSED_AUTH_REQUIRED"]
    AUTH -.->|"User Resume"| S7
```

1. **`STAGE 1 - Ideation`:** Đối chiếu bảng `topic_history` để chống trùng ý tưởng.
2. **`STAGE 2 - Scriptwriting`:** Sinh `script.json` kèm `style_bible` (art style, bảng màu, mô tả nhân vật).
3. **`STAGE 3 - Critique & SEO`:** Kiểm tra chính sách, sinh metadata YouTube & TikTok (`ai_disclosure: true`), giới hạn sửa tối đa `max_revisions = 2`, hỗ trợ dừng tại `WAITING_APPROVAL`.
4. **`STAGE 4 - Voice & Subtitles`:** Dùng `Edge-TTS` ghi nhận sự kiện `WordBoundary` xuất phụ đề `.ass` chuẩn 100% chính tả; đo `actual_duration` từng scene qua `ffmpeg -i`.
5. **`STAGE 5 - Visual Generation (`5A Keyframe → 5B I2V/Motion`):**
   - **Pre-flight Check** ngân sách qua Daily Budget Ledger; tự tách các scene dài (>5.5s) thành nhiều `shots` (`is_scene_cut`).
   - **5A (Keyframe T2I):** Sinh toàn bộ ảnh gốc cho các shot bằng **1 nguồn thống nhất** theo `style_bible`.
   - **5B (Swarm I2V / Ken Burns):** Dùng `external_task_id` chống gen trùng, trích `last_frame.png` cho shot nối tiếp, chỉ swap provider tại điểm chuyển cảnh (`is_scene_cut=True`), áp dụng thang xử lý 4 cấp khi hết quota (đổi account cùng provider → đổi provider I2V → chờ reset `SCHEDULED_NEXT_WINDOW` → fallback `Ken Burns` mượt mà).
6. **`STAGE 6 - Auto Render & Cleanup`:** Chạy dưới `FFMPEG_SEMAPHORE = 1`, chuẩn hóa toàn bộ clip về `30fps`, `bt709`, `yuv420p`, phủ color grading nhẹ (`eq`), trộn nhạc nền theo `music_mood` (ducking `-18dB`), đốt cứng `subtitles.ass` (relative `cwd=job_dir`), xuất `output_final.mp4` (`+faststart`) + `thumbnail.jpg`, và tự dọn clip nháp để giữ `media_workspace <= 3 GB`.
7. **`STAGE 7 - Browser Upload`:** Chạy dưới `BROWSER_SEMAPHORE = 1` + `ProfileMutexManager`, dùng Chrome/Edge sẵn có (`--disk-cache-size=50MB`), tách `selectors/*.json`, xuất **Diagnostic Bundle** khi lỗi DOM, bật nhãn AI Disclosure, Upload Jitter, kiểm tra `UPLOAD_SUBMITTED_UNVERIFIED` chống đăng trùng, và tạm dừng an toàn sang `PAUSED_AUTH_REQUIRED` khi gặp xác thực.
