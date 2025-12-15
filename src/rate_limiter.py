# src/rate_limiter.py
import time
import threading
from collections import deque


class KeyRateLimiter:
    """
    Theo dõi việc sử dụng RPM (Request Per Minute) và TPM (Tokens Per Minute)
    cho từng API key bằng cơ chế cửa sổ trượt (sliding window).
    """

    def __init__(self, rpm_limit=9, tpm_limit=240000):
        # Đặt giới hạn thấp hơn một chút so với thực tế để an toàn
        print(f"Khởi tạo RateLimiter: {rpm_limit} RPM, {tpm_limit} TPM cho mỗi key.")
        self.rpm_limit = rpm_limit
        self.tpm_limit = tpm_limit
        self.key_stats = {}
        self.lock = threading.Lock()

    def _get_stats(self, key_hash: str):
        """Lấy hoặc tạo mới bộ theo dõi cho một key."""
        if key_hash not in self.key_stats:
            self.key_stats[key_hash] = {
                "requests": deque(),  # Lưu (timestamp)
                "tokens": deque(),  # Lưu (timestamp, token_count)
            }
        return self.key_stats[key_hash]

    def _prune(self, stats: dict, now: float):
        """Loại bỏ các bản ghi cũ hơn 60 giây khỏi cửa sổ trượt."""
        while stats["requests"] and stats["requests"][0] < now - 60:
            stats["requests"].popleft()

        while stats["tokens"] and stats["tokens"][0][0] < now - 60:
            stats["tokens"].popleft()

    def get_wait_time(self, key_hash: str, estimated_input_tokens: float) -> float:
        """
        Kiểm tra xem key có thể thực hiện yêu cầu mới không.
        Trả về 0.0 nếu OK, hoặc số giây cần chờ nếu key đang "nóng".
        """
        with self.lock:
            stats = self._get_stats(key_hash)
            now = time.time()

            # Logic RPM/TPM 60 giây
            self._prune(stats, now)

            # 1. Kiểm tra RPM
            current_rpm = len(stats["requests"])
            if current_rpm >= self.rpm_limit:
                oldest_request_time = stats["requests"][0]
                wait_for_rpm = (oldest_request_time + 60.1) - now
                return max(0, wait_for_rpm)  # Trả về thời gian chờ

            # 2. Kiểm tra TPM
            current_tpm = sum(count for _, count in stats["tokens"])
            if current_tpm + estimated_input_tokens > self.tpm_limit:
                # Nếu TPM đầu vào ước tính đã vượt, chờ cho token cũ nhất hết hạn
                if stats["tokens"]:
                    oldest_token_time = stats["tokens"][0][0]
                    wait_for_tpm = (oldest_token_time + 60.1) - now
                    return max(0, wait_for_tpm)
                else:
                    # Trường hợp này hiếm, (ước tính > giới hạn)
                    return 1.0  # Chờ 1s rồi thử lại

            # Nếu tất cả đều ổn
            return 0.0

    def register_request(self, key_hash: str, estimated_input_tokens: float, request_time: float):
        """
        Đăng ký một yêu cầu (trước khi gọi API).
        Chúng ta chỉ đăng ký token ĐẦU VÀO ước tính.
        """
        with self.lock:
            stats = self._get_stats(key_hash)
            stats["requests"].append(request_time)
            stats["tokens"].append((request_time, estimated_input_tokens))

    def update_on_success(self, key_hash: str, request_time: float, estimated_input_tokens: float,
                          usage_metadata: dict):
        """
        Cập nhật khi API gọi thành công.
        Chúng ta dùng dữ liệu thật từ 'usage_metadata' để điều chỉnh.
        """
        try:
            # Lấy số token thực tế
            actual_input = usage_metadata.prompt_token_count
            actual_output = usage_metadata.candidates_token_count

            with self.lock:
                stats = self._get_stats(key_hash)

                try:
                    # 1. Xóa token "ước tính" (tuple) mà chúng ta đã đăng ký
                    value_to_remove = (request_time, estimated_input_tokens)
                    stats["tokens"].remove(value_to_remove)
                except ValueError:
                    # Lỗi này xảy ra nếu không tìm thấy tuple
                    # (có thể do nó đã bị _prune, hoặc lỗi logic)
                    print(f"Cảnh báo RateLimiter: Không tìm thấy token ước tính {value_to_remove} để xóa.", flush=True)

                # 2. Thêm lại token ĐẦU VÀO thực tế (tại thời điểm request)
                stats["tokens"].append((request_time, actual_input))

                # 3. Thêm token ĐẦU RA (tại thời điểm response - tức là 'bây giờ')
                stats["tokens"].append((time.time(), actual_output))

        except Exception as e:
            print(f"Lỗi khi cập nhật RateLimiter: {e}", flush=True)
