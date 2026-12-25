# wwm-data — Bộ thu thập dữ liệu tự phục hồi cho Where Winds Meet

Kho dữ liệu tĩnh và bộ thu thập tự động (self-healing crawler) phục vụ cập nhật **Giftcode** và **Ghi chú bản vá (Patch Notes)** tiếng Việt cho ứng dụng Where Winds Meet.

Dữ liệu đầu ra được lưu tại `data/codes.json` và `data/patch.json` theo định dạng `schema_version: 1`, tự động cập nhật mỗi ngày 1 lần lúc 02:00 sáng (giờ VN, 19:00 UTC) qua GitHub Actions.

---

## Cơ chế tự phục hồi 4 tầng (Self-healing Tiers)

Mỗi nguồn dữ liệu chạy tuần tự các tầng từ nhẹ đến nặng, dừng ngay tại tầng đầu tiên trả về dữ liệu hợp lệ:

### 1. Giftcode (`codes.yar.gg`)
1. **`api`**: Gọi trực tiếp các endpoint JSON (`codes.yar.gg/api/codes` và worker dự phòng) để lấy danh sách `active` và `expired`.
2. **`html`**: Tải HTML bằng `Fetcher` (impersonate Chrome) và trích xuất thẻ `[data-code]` với **Scrapling adaptive selector** (`data/adaptive.db` lưu dấu vết DOM để tự thích ứng khi giao diện thay đổi).
3. **`dynamic`**: Khi bị chặn JS/challenge hoặc cần render động, dùng trình duyệt không đầu `StealthyFetcher` (Patchright Chromium) chờ `network_idle` và `[data-code]`.
4. **`text`**: Trích xuất mã quà tặng từ văn bản hiển thị bằng regex gần từ khóa `code`, hoặc gọi **Gemini** (`gemini-3.5-flash-lite` → `gemini-3.1-flash-lite`) nếu có `GEMINI_API_KEY`.

### 2. Patch Notes (`wherewindsmeetgame.com` + Steam)
1. **Nguồn:** Kiểm tra Steam News API (App ID `3564740`) và danh sách tin chính thức trong mỗi lượt. Xếp bài cập nhật Global theo ngày đăng và ưu tiên bản văn Steam khi hai nguồn có cùng bài.
2. **OCR:** Nếu bài mới chỉ có ảnh, dùng công cụ Rust `wwm-patch-ocr` với `oar-ocr` 0.11.1 và PP-OCRv6 Small trên CPU. Lượt chạy ghi kết quả trong tổng kết GitHub Actions. Giữ bản vá đã công bố nếu ảnh thiếu nội dung, OCR không đạt kiểm định hoặc bản dịch gặp lỗi.

Nếu phát hiện URL bài viết mới chưa có trong `patch.sources`, crawler dùng Gemini dịch và chuẩn hóa nội dung sang tiếng Việt; nếu `GEMINI_API_KEY` thiếu hoặc kiểm định thất bại, dữ liệu cũ được giữ nguyên an toàn.

---

## Cấu trúc `data/*.json` (`schema_version: 1`)

### Khối `health` (có trong cả hai file)
```json
{
  "status": "ok | degraded | failing",
  "last_attempt_at": "2026-11-22T09:00:00Z",
  "last_success_at": "2026-11-22T09:00:00Z",
  "sources": [
    { "name": "codes.yar.gg", "tier": "api", "result": "ok", "message": "ok" }
  ]
}
```
- **`ok`**: Lần chạy gần nhất thành công và vượt qua bộ kiểm định (`validate_codes` / `validate_patch`).
- **`degraded`**: Lần gần nhất lỗi nhưng lần thành công gần nhất vẫn trong vòng `24` giờ (`STALE_HOURS`).
- **`failing`**: Chưa từng thành công hoặc đã quá `24` giờ chưa cập nhật được.

### `data/codes.json`
- `schema_version`: `1`
- `health`: Trạng thái thu thập giftcode.
- `items`: Danh sách object `{ "code": string, "reward_text": string | null, "added_at": string | null }`.
- `expired`: Danh sách chuỗi mã đã hết hạn.
- Bộ kiểm định từ chối cập nhật nếu danh sách rỗng hoặc số mã còn hiệu lực sụt giảm dưới `50%` (`SHRINK_RATIO = 0.5`).

### `data/patch.json`
- `schema_version`: `1`
- `health`: Trạng thái thu thập và dịch tin tức bản vá.
- `currentVersion`: Phiên bản chính hiện tại (`X.Y`, ví dụ `"2.5"`).
- `campaignTitle`: Tên chủ đề phiên bản (ví dụ `"Blossoms in Bloom"`).
- `patch`: Bản tóm tắt tương thích ngược tạo từ bài chính mới nhất.
- `articles`: Danh sách đầy đủ các bài viết chính thức thuộc chu kỳ bản vá hiện tại (`id`, `category`, `version`, `publishedDate`, `effectiveDate`, `title`, `originalTitle`, `summary`, `sections`, `coverImage`, `images`, `source`, `contentHash`, `isRolling`, `ocrPending`).
- Bộ đệm dịch sử dụng `contentHash` (bắt được cả bài nối dồn cùng URL như `BlossomsinBloomPatchNotes.html`), tự chia đoạn theo mốc ngày và giữ nguyên dữ liệu cũ khi nguồn hoặc OCR lỗi tạm thời.

---

## Chạy thử trên máy cục bộ (Local)

```powershell
# 1. Cài đặt thư viện và trình duyệt cho Scrapling / Patchright
pip install -r requirements.txt
scrapling install
python -m patchright install chromium

# 2. Chạy toàn bộ unit test
.venv\Scripts\python -m pytest -q

# 3. Chạy crawler (tùy chọn đặt GEMINI_API_KEY để dịch patch notes mới)
$env:GEMINI_API_KEY="your-gemini-api-key"
.venv\Scripts\python -m crawler.main
```

Lưu ý: Tệp `data/adaptive.db` được theo dõi và commit cùng `data/codes.json`, `data/patch.json` để GitHub Actions giữ lại dấu vết DOM thích ứng giữa các lần chạy; các tệp tạm SQLite (`data/adaptive.db-wal`, `data/adaptive.db-shm`, `data/adaptive.db-journal`) được loại trừ trong `.gitignore`.

---

## Thiết lập GitHub & Tự động hóa

Workflow `.github/workflows/crawl.yml` chạy mỗi 24 giờ vào lúc 02:00 giờ Việt Nam (`0 19 * * *`, UTC) hoặc kích hoạt thủ công qua `workflow_dispatch`. Workflow kiểm thử `verify.yml` chạy OCR trên các ảnh thật ở runner Linux và chỉ báo kết quả; quyền của workflow là đọc repo.

**Các bước thiết lập thủ công lần đầu trên GitHub:**
1. Tạo repository public **`VNov92/wwm-data`** trên GitHub.
2. Vào **Settings → Secrets and variables → Actions**, thêm Repository Secret tên **`GEMINI_API_KEY`**.
3. Push nhánh local lên `origin/main` và kiểm tra tab **Actions** bằng nút **Run workflow**.
