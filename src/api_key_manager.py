# src/api_key_manager.py
import time
import json
import os
import sys
import random
from filelock import FileLock
from src.config import GEMINI_API_KEYS
from datetime import datetime, timedelta
import pytz

STATUS_FILE = "api_key_status.json"
LOCK_FILE = "api_key_status.json.lock"

# Thời gian "cho thuê" (2,5 phút)
LEASE_SECONDS = 150

# Ngưỡng thời gian unlock tối đa (3 giờ = 10800 giây)
MAX_UNLOCK_WAIT_SECONDS = 3 * 3600  # 10800 giây

# Circuit Breaker config
CIRCUIT_BREAKER_MAX_FAILURES = 5  # Số lần lỗi liên tiếp để kích hoạt circuit breaker
CIRCUIT_BREAKER_RESET_SECONDS = 300  # 5 phút để reset circuit breaker

# Thời gian khóa cho các loại lỗi (tính từ current_time, ghi đè không cộng dồn)
ERROR_LOCK_DURATIONS = {
    "server_error_500": 30,        # Lỗi 500: khóa 30 giây
    "service_unavailable_503": 180,  # Lỗi 503: khóa 3 phút (180 giây)
    "other_errors": 600,           # Các lỗi khác: khóa 10 phút (600 giây)
}


class ApiKeyManager:
    def __init__(self):
        self.keys = GEMINI_API_KEYS
        if not self.keys:
            raise ValueError("Không tìm thấy GEMINI_API_KEYS trong file .env")

        self.status_file_path = STATUS_FILE
        self.lock_path = LOCK_FILE
        
        # Circuit Breaker state
        self.consecutive_failures = 0
        self.circuit_breaker_enabled = False
        self.circuit_breaker_enabled_until = 0
        
        self._initialize_status_file()

    def _get_key_id(self, key):
        """
        ID của key CHÍNH LÀ key đầy đủ.
        """
        return key

    def _get_key_display(self, key):
        """
        Dùng hàm này để IN RA LOG một cách an toàn.
        """
        if not key or len(key) < 8:
            return "key_invalid"
        return f"...{key[-8:]}"

    def _load_status(self):
        """Tải trạng thái từ file (không khóa)"""
        if not os.path.exists(self.status_file_path):
            return {}
        try:
            with open(self.status_file_path, 'r') as f:
                data = json.load(f)
                # Xử lý cả hai cấu trúc: {"keys": ...} và cấu trúc flat
                if isinstance(data, dict) and 'keys' in data and isinstance(data['keys'], dict):
                    return data['keys']  # Trả về phần lồng bên trong
                elif isinstance(data, dict):
                    # Đây có thể là file rỗng hoặc file flat
                    return data

            print(f"Cảnh báo: Không thể đọc api_key_status.json. Sẽ tạo lại.", file=sys.stderr, flush=True)
            return {}

        except (IOError, json.JSONDecodeError):
            print(f"Cảnh báo: Không thể đọc api_key_status.json. Sẽ tạo lại.", file=sys.stderr, flush=True)
            return {}

    def _save_status(self, status_data):
        """Lưu trạng thái vào file (không khóa)"""
        try:
            # Luôn lưu với cấu trúc {"keys": ...} để đồng bộ
            wrapper_data = {"keys": status_data}
            with open(self.status_file_path, 'w') as f:
                json.dump(wrapper_data, f, indent=4)
        except IOError as e:
            print(f"LỖI: Không thể ghi vào api_key_status.json: {e}", file=sys.stderr, flush=True)

    def _initialize_status_file(self):
        """
        Khởi tạo hoặc đồng bộ tệp trạng thái.
        """
        with FileLock(self.lock_path):
            status_data = self._load_status()
            file_changed = False

            current_key_ids = set(self.keys)

            # Xóa key cũ (không còn trong .env)
            keys_to_remove = [key_id for key_id in status_data if key_id not in current_key_ids]
            for key_id in keys_to_remove:
                del status_data[key_id]
                file_changed = True
                print(f"Đã xóa key cũ {self._get_key_display(key_id)} khỏi tệp trạng thái.", flush=True)

            # Thêm key mới
            for key in self.keys:
                if key not in status_data:
                    status_data[key] = {"locked_until": 0}
                    file_changed = True
                    print(f"Đã thêm key mới {self._get_key_display(key)} vào tệp trạng thái.", flush=True)

            if file_changed:
                self._save_status(status_data)

    def find_and_lease_available_key(self):
        """
        Tìm một key "rảnh" (hết hạn 24h hoặc hết hạn lease/phạt) và "thuê" nó.
        Tối ưu: Lọc keys rảnh trước, rồi mới shuffle trong tập rảnh để tránh duyệt không cần thiết.
        
        Raises:
            SystemExit: Nếu tất cả keys bị lock > 3 giờ
        """
        # Kiểm tra circuit breaker
        if self.should_circuit_break():
            wait_seconds = self.circuit_breaker_enabled_until - int(time.time())
            if wait_seconds > 0:
                print(f"[Circuit Breaker] Đang chờ {wait_seconds}s trước khi thử lại...", 
                      file=sys.stderr, flush=True)
                time.sleep(wait_seconds)
                # Sau khi chờ, reset và thử lại
                self.circuit_breaker_enabled = False
                self.consecutive_failures = 0
        
        with FileLock(self.lock_path):
            status_data = self._load_status()
            current_time = int(time.time())
            
            # Kiểm tra xem có key nào chưa được khởi tạo trong status không
            keys_missing_status = []
            for key in self.keys:
                key_id = self._get_key_id(key)
                if key_id not in status_data:
                    keys_missing_status.append(key)
            
            # Nếu có key chưa có status, khởi tạo lại
            if keys_missing_status:
                print(f"Cảnh báo: Phát hiện {len(keys_missing_status)} key chưa được đồng bộ. Đang khởi tạo lại...", 
                      file=sys.stderr, flush=True)
                self._initialize_status_file()
                status_data = self._load_status()  # Reload sau khi init
            
            # BƯỚC 1: Lọc keys rảnh trước (locked_until < current_time)
            available_keys = []
            locked_keys_with_time = []  # Lưu thông tin keys đang bị lock + thời gian unlock
            
            for key in self.keys:
                key_id = self._get_key_id(key)
                key_state = status_data.get(key_id)
                
                if not key_state:
                    # Key không tồn tại sau khi init (lỗi)
                    key_display = self._get_key_display(key)
                    print(f"LỖI: Key {key_display} không tồn tại trong status ngay cả sau khi init. Bỏ qua.", 
                          file=sys.stderr, flush=True)
                    continue
                
                locked_until = key_state.get("locked_until", 0)
                
                # Kiểm tra key có rảnh không
                if locked_until < current_time:
                    # Key rảnh → thêm vào danh sách
                    available_keys.append(key)
                else:
                    # Key đang bị lock → lưu thông tin để tính toán wait time
                    wait_seconds = locked_until - current_time
                    locked_keys_with_time.append({
                        'key': key,
                        'wait_seconds': wait_seconds,
                        'locked_until': locked_until
                    })
            
            # BƯỚC 2: Xử lý kết quả
            if available_keys:
                # CÓ keys rảnh → Shuffle và chọn ngẫu nhiên
                selected_key = random.choice(available_keys)
                key_id = self._get_key_id(selected_key)
                key_display = self._get_key_display(selected_key)
                
                # Lease key đã chọn
                status_data[key_id]["locked_until"] = current_time + LEASE_SECONDS
                if "leased_at" not in status_data[key_id]:
                    status_data[key_id]["leased_at"] = current_time
                self._save_status(status_data)
                
                print(f"Đã 'thuê' key {key_display} trong {LEASE_SECONDS} giây (đã lọc từ {len(available_keys)}/{len(self.keys)} keys rảnh).", 
                      flush=True)
                return selected_key
            
            # KHÔNG CÓ keys rảnh → Xử lý trường hợp này
            if locked_keys_with_time:
                # Tính toán thông tin về key unlock sớm nhất
                earliest_lock_info = min(locked_keys_with_time, key=lambda x: x['wait_seconds'])
                earliest_key = earliest_lock_info['key']
                wait_seconds = earliest_lock_info['wait_seconds']
                earliest_key_display = self._get_key_display(earliest_key)
                
                # Format thời gian dễ đọc hơn
                if wait_seconds < 60:
                    wait_time_str = f"{wait_seconds}s"
                elif wait_seconds < 3600:
                    wait_time_str = f"{wait_seconds // 60}m {wait_seconds % 60}s"
                else:
                    hours = wait_seconds // 3600
                    minutes = (wait_seconds % 3600) // 60
                    wait_time_str = f"{hours}h {minutes}m"
                
                # KIỂM TRA: Nếu thời gian unlock >= 3 giờ → return None (caller dừng thread)
                if wait_seconds >= MAX_UNLOCK_WAIT_SECONDS:
                    error_msg = (
                        f"\n{'='*60}\n"
                        f"LỖI: Tất cả API keys đều bị lock >= 3 giờ!\n"
                        f"{'='*60}\n"
                        f"Tổng số keys: {len(self.keys)}\n"
                        f"Số keys đang bị lock: {len(locked_keys_with_time)}\n"
                        f"Key unlock sớm nhất: {earliest_key_display}\n"
                        f"Thời gian cần chờ: {wait_time_str} ({wait_seconds}s)\n"
                        f"Ngưỡng tối đa: 3 giờ ({MAX_UNLOCK_WAIT_SECONDS}s)\n"
                        f"\nThread sẽ DỪNG để tránh chờ đợi quá lâu.\n"
                        f"{'='*60}\n"
                    )
                    print(error_msg, file=sys.stderr, flush=True)
                    return None  # Return None để caller dừng thread
                
                # Nếu < 3 giờ, log thông tin và return None (caller sẽ đợi và retry)
                print(f"Không có key rảnh. Key unlock sớm nhất: {earliest_key_display} (sau {wait_time_str} - {wait_seconds}s). "
                      f"Có {len(locked_keys_with_time)} key đang bị lock. Caller sẽ đợi và retry.", 
                      file=sys.stderr, flush=True)
            else:
                # Edge case: không có key nào trong danh sách hoặc tất cả đều có lỗi
                print(f"LỖI NGHIÊM TRỌNG: Không tìm thấy key hợp lệ nào trong danh sách {len(self.keys)} keys.", 
                      file=sys.stderr, flush=True)
            
            # Trả về None để caller biết không có key rảnh (chỉ khi wait_seconds <= 3h)
            return None

    def renew_lease(self, key):
        with FileLock(self.lock_path):
            status_data = self._load_status()
            key_id = self._get_key_id(key)
            if key_id in status_data:
                current_time = int(time.time())
                status_data[key_id]["locked_until"] = current_time + LEASE_SECONDS
                self._save_status(status_data)

    def mark_key_as_expired(self, key):
        """
        Đánh dấu một key là đã hết hạn (do lỗi RPD 429).
        Khóa đến 00:05 sáng (giờ PT) ngày hôm sau.
        """
        with FileLock(self.lock_path):
            status_data = self._load_status()
            key_id = self._get_key_id(key)
            key_display = self._get_key_display(key)

            if key_id not in status_data:
                print(f"Cảnh báo: Không thể đánh dấu hết hạn cho key {key_display} không tồn tại.", file=sys.stderr,
                      flush=True)
                return

            try:
                # Cố gắng dùng pytz nếu có
                pt_timezone = pytz.timezone('America/Los_Angeles')
                now_pt = datetime.now(pt_timezone)
                tomorrow_pt = now_pt + timedelta(days=1)
                expiration_datetime = tomorrow_pt.replace(hour=0, minute=5, second=0, microsecond=0)
                expiration_timestamp = int(expiration_datetime.timestamp())

                status_data[key_id]["locked_until"] = expiration_timestamp
                self._save_status(status_data)

                print(
                    f"Đánh dấu key {key_display} là hết hạn RPD. "
                    f"Sẽ rảnh trở lại vào: {expiration_datetime.strftime('%Y-%m-%d %H:%M:%S %Z')}",
                    flush=True
                )

            except Exception as e:
                print(f"LỖI nghiêm trọng khi tính toán thời gian hết hạn Pacific Time: {e}", file=sys.stderr,
                      flush=True)
                # Fallback: Khóa 24 giờ 10 phút
                fallback_timestamp = int(time.time()) + (24 * 60 * 60) + 600
                status_data[key_id]["locked_until"] = fallback_timestamp
                self._save_status(status_data)
                print(f"Cảnh báo: Đã dùng logic fallback: Khóa key {key_display} trong 24h 10m.", file=sys.stderr,
                      flush=True)

    def release_lease(self, key):
        """Nhả key ra ngay lập tức (chỉ dùng khi translator khởi tạo thất bại)"""
        with FileLock(self.lock_path):
            status_data = self._load_status()
            key_id = self._get_key_id(key)
            if key_id in status_data:
                status_data[key_id]["locked_until"] = 0
                self._save_status(status_data)
                print(f"Đã 'nhả' key {self._get_key_display(key)} về trạng thái rảnh.", flush=True)

    def should_circuit_break(self) -> bool:
        """
        Kiểm tra xem có nên kích hoạt circuit breaker không.
        Circuit breaker sẽ kích hoạt khi có quá nhiều lỗi liên tiếp.
        """
        current_time = int(time.time())
        
        # Nếu circuit breaker đã được reset (hết thời gian)
        if self.circuit_breaker_enabled and current_time >= self.circuit_breaker_enabled_until:
            print(f"[Circuit Breaker] Đã reset sau {CIRCUIT_BREAKER_RESET_SECONDS}s. Tiếp tục hoạt động.", flush=True)
            self.circuit_breaker_enabled = False
            self.consecutive_failures = 0
        
        # Kiểm tra xem có nên kích hoạt circuit breaker không
        if self.consecutive_failures >= CIRCUIT_BREAKER_MAX_FAILURES:
            if not self.circuit_breaker_enabled:
                self.circuit_breaker_enabled = True
                self.circuit_breaker_enabled_until = current_time + CIRCUIT_BREAKER_RESET_SECONDS
                print(f"[Circuit Breaker] ⚠️ KÍCH HOẠT: {self.consecutive_failures} lỗi liên tiếp. "
                      f"Tạm dừng {CIRCUIT_BREAKER_RESET_SECONDS}s để tránh spam lỗi.", 
                      file=sys.stderr, flush=True)
            return True
        
        return False
    
    def record_success(self):
        """Ghi nhận thành công - reset consecutive failures"""
        if self.consecutive_failures > 0:
            print(f"[Circuit Breaker] Reset consecutive failures: {self.consecutive_failures} → 0", flush=True)
        self.consecutive_failures = 0
    
    def record_failure(self):
        """Ghi nhận lỗi - tăng consecutive failures"""
        self.consecutive_failures += 1
        print(f"[Circuit Breaker] Ghi nhận lỗi. Consecutive failures: {self.consecutive_failures}/{CIRCUIT_BREAKER_MAX_FAILURES}", 
              flush=True)

    def lock_key_for_duration(self, key, duration_seconds: int, reason: str = ""):
        """
        Khóa key trong duration_seconds từ thời điểm hiện tại.
        GHI ĐÈ locked_until hiện tại (trừ khi đã bị khóa 24h).
        
        Args:
            key: API key cần khóa
            duration_seconds: Số giây cần khóa (tính từ current_time)
            reason: Lý do khóa (để log)
        """
        with FileLock(self.lock_path):
            status_data = self._load_status()
            key_id = self._get_key_id(key)
            key_display = self._get_key_display(key)
            
            if key_id not in status_data:
                print(f"Cảnh báo: Không thể khóa key {key_display} không tồn tại.", 
                      file=sys.stderr, flush=True)
                return
            
            current_time = int(time.time())
            new_locked_until = current_time + duration_seconds
            
            # Kiểm tra xem key có đang bị khóa 24h không (không ghi đè)
            current_locked_until = status_data[key_id].get("locked_until", 0)
            
            # Nếu đang bị khóa 24h (locked_until > 23 giờ từ bây giờ), không ghi đè
            if current_locked_until > current_time + (23 * 3600):  # > 23 giờ
                print(f"Cảnh báo: Key {key_display} đang bị khóa 24h, không ghi đè bằng khóa tạm thời.", 
                      file=sys.stderr, flush=True)
                return
            
            # Ghi đè locked_until (không cộng dồn)
            status_data[key_id]["locked_until"] = new_locked_until
            self._save_status(status_data)
            
            reason_text = f" ({reason})" if reason else ""
            print(f"Đã khóa key {key_display} trong {duration_seconds} giây từ bây giờ{reason_text}.", 
                  flush=True)
