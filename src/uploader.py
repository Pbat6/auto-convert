# src/uploader.py
import requests
import src.config as config
import time


class TangThuvienClient:
    """
    Client để tương tác và upload chương lên Tang Thư Viện.
    """

    def __init__(self):
        """
        Khởi tạo session và thiết lập các giá trị mặc định.
        """
        if not config.TTV_API_URL or not config.TTV_TOKEN or not config.TTV_COOKIES:
            raise ValueError("Cấu hình TTV (API, Token, Cookies) bị thiếu. Vui lòng kiểm tra file .env")

        self.api_url = config.TTV_API_URL
        self.token = config.TTV_TOKEN

        # Khởi tạo một session để giữ cookies và headers
        self.session = requests.Session()

        # Cập nhật cookies và headers từ config
        self.session.cookies.update(config.TTV_COOKIES)

        # --- BẮT ĐẦU THAY ĐỔI ---
        self.session.headers.update({
            "Origin": "https://tangthuvien.net",
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
        })

    def upload_chapter(self, story_id: str, chapter_number: int, title: str, content: str) -> bool:
        """
        Upload một chương mới lên Tang Thư Viện.
        Thử lại tối đa 3 lần nếu có lỗi mạng hoặc lỗi HTTP.
        """

        MAX_RETRIES = 3
        RETRY_DELAY_SECONDS = 10

        # Xây dựng payload (data)
        data = {
            "_token": self.token,
            "story_id": story_id,
            "chap_stt[1]": str(chapter_number),
            "chap_number[1]": str(chapter_number),
            "vol[1]": "1",
            "vol_name[1]": "",
            "chap_name[1]": title,
            "adv[1]": ""
        }

        if not content or not content.strip():
            data["introduce[1]"] = "Nội dung đang được cập nhật..."
        else:
            data["introduce[1]"] = content

        for attempt in range(MAX_RETRIES):
            log_prefix = f"[Lần {attempt + 1}/{MAX_RETRIES}]"

            try:
                if attempt > 0:
                    print(f"{log_prefix} Upload thất bại. Đang chờ {RETRY_DELAY_SECONDS}s để thử lại...", flush=True)
                    time.sleep(RETRY_DELAY_SECONDS)

                print(f"{log_prefix} Đang tiến hành upload chương {chapter_number}: {title} (ID: {story_id})...",
                      flush=True)

                # --- BẮT ĐẦU THAY ĐỔI ---

                # 1. Tạo headers động VỚI ĐÚNG story_id
                dynamic_headers = {
                    "Referer": f"https://tangthuvien.net/dang-chuong/story/{story_id}"
                }

                response = self.session.post(
                    self.api_url,
                    data=data,
                    timeout=30,
                    headers=dynamic_headers  # 2. Gửi headers động
                )

                # 3. Chỉ kiểm tra lỗi 4xx và 5xx.
                # Nếu TTV bảo trì (500), nó sẽ bị bắt ở đây.
                response.raise_for_status()

                # 5. Nếu code chạy đến đây (KHÔNG có lỗi 4xx/5xx), coi như 100% thành công.
                print(f"{log_prefix} Upload thành công (HTTP {response.status_code}).", flush=True)
                return True

            except requests.exceptions.HTTPError as http_err:
                print(f"{log_prefix} Lỗi HTTP khi upload: {http_err}", flush=True)
                if http_err.response is not None:
                    # Log này bây giờ sẽ hiển thị trang "Bảo trì"
                    print(f"Response Body: {http_err.response.text[:500]}...", flush=True)

            except requests.exceptions.RequestException as e:
                print(f"{log_prefix} Lỗi nghiêm trọng (mạng/timeout?) khi gọi API upload: {e}", flush=True)

        print(f"LỖI: Upload thất bại vĩnh viễn cho chương {chapter_number} sau {MAX_RETRIES} lần thử.", flush=True)
        return False