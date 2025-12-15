# src/translator.py
import re
import time
import sys
import os
import random
import threading
import requests
import textwrap

from google import genai
from google.genai import types

from .rate_limiter import KeyRateLimiter
from .dictionary_manager import DictionaryManager
from .api_key_manager import ApiKeyManager, MAX_UNLOCK_WAIT_SECONDS, ERROR_LOCK_DURATIONS

# Import cấu hình Telegram
try:
    from .config import GEMINI_MODEL_NAME, SAFETY_SETTINGS, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
except ImportError:
    from .config import GEMINI_MODEL_NAME, SAFETY_SETTINGS
    TELEGRAM_BOT_TOKEN = None
    TELEGRAM_CHAT_ID = None


class Translator:
    """
    Lớp này xử lý việc xây dựng prompt và gọi Gemini API.
    """

    def __init__(self,
                 dictionary_manager: DictionaryManager,
                 api_key_manager: ApiKeyManager,
                 rate_limiter: KeyRateLimiter):
        """
        Khởi tạo Translator bằng cách "inject" (tiêm) các dịch vụ dùng chung.
        """
        self.api_key_manager = api_key_manager
        self.rate_limiter = rate_limiter
        self.dictionary_manager = dictionary_manager

        self.model_name = GEMINI_MODEL_NAME
        self.fallback_model_name = "gemini-2.5-flash-lite" # Model dự phòng khi 503

        # Biến trạng thái của Translator (mỗi thread sẽ có 1 bộ riêng)
        self.current_key = None
        self.client = None
        self.current_key_request_time = None

        self.current_key_network_retries = 0
        self.MAX_NETWORK_RETRIES_PER_KEY = 3

        # Số lần thử tối đa  dựa trên tổng số key
        self.max_retries = len(self.api_key_manager.keys)

        # Logic từ điển
        print("Đang lấy từ điển từ DictionaryManager...", flush=True)
        self.full_term_map = self.dictionary_manager.get_term_map()

        # Lấy danh sách đã sắp xếp sẵn từ Singleton
        self.sorted_term_keys = self.dictionary_manager.get_sorted_term_keys()

        # Xây dựng cấu hình Safety Settings 1 lần
        self.safety_config_list = self._build_safety_config()

        print(f"Trình dịch AI (SDK MỚI) sẵn sàng ({self.max_retries} keys, model: {self.model_name}, fallback: {self.fallback_model_name}).", flush=True)

    def _send_telegram_alert(self, message):
        """Gửi thông báo lỗi về Telegram."""
        if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
            print(">> [TELEGRAM] Không gửi được vì thiếu Config.", file=sys.stderr)
            return

        try:
            url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
            payload = {
                "chat_id": TELEGRAM_CHAT_ID,
                "text": message,
                # "parse_mode": "Markdown" # Tắt markdown để tránh lỗi ký tự lạ
            }
            requests.post(url, json=payload, timeout=5)
            print(">> [TELEGRAM] Đã gửi cảnh báo.", flush=True)
        except Exception as e:
            print(f">> [TELEGRAM] Lỗi gửi: {e}", file=sys.stderr)

    def _smart_sleep(self, seconds: float, stop_event: threading.Event = None):
        """Thay thế time.sleep. Nếu có stop_event và được set, sẽ raise Exception ngay."""
        if seconds <= 0: return
        if stop_event:
            # wait trả về True nếu event được set, False nếu timeout (hết giờ sleep)
            if stop_event.wait(timeout=seconds):
                raise Exception("STOP_SIGNAL_RECEIVED")
        else:
            time.sleep(seconds)

    def _build_safety_config(self):
        """
        Helper: Chuyển đổi SAFETY_SETTINGS từ config sang định dạng 'types' mới.
        """
        safety_settings_list = []
        
        # Ánh xạ từ config (str) sang category HARM
        category_map = {
            'HATE_SPEECH': types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
            'HARASSMENT': types.HarmCategory.HARM_CATEGORY_HARASSMENT,
            'SEXUALLY_EXPLICIT': types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT,
            'DANGEROUS_CONTENT': types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT,
        }

        # Ánh xạ từ config (str) sang threshold HARM (đối tượng Enum)
        threshold_map = {
            'OFF': types.HarmBlockThreshold.OFF,
            'BLOCK_NONE': types.HarmBlockThreshold.BLOCK_NONE,
            'BLOCK_ONLY_HIGH': types.HarmBlockThreshold.BLOCK_ONLY_HIGH,
            'BLOCK_MEDIUM_AND_ABOVE': types.HarmBlockThreshold.BLOCK_MEDIUM_AND_ABOVE,
            'BLOCK_LOW_AND_ABOVE': types.HarmBlockThreshold.BLOCK_LOW_AND_ABOVE,
        }

        try:
            for category_str, threshold_str in SAFETY_SETTINGS.items():
                if category_str in category_map and threshold_str in threshold_map:
                    safety_settings_list.append(
                        types.SafetySetting(
                            category=category_map[category_str],
                            threshold=threshold_map[threshold_str] 
                        )
                    )
                else:
                    print(f"Cảnh báo: Bỏ qua safety setting không hợp lệ: {category_str}={threshold_str}", file=sys.stderr, flush=True)

            print(f"Đã cấu hình {len(safety_settings_list)} safety settings.", flush=True)
            return safety_settings_list
        except Exception as e:
            print(f"LỖI: Không thể xây dựng safety settings: {e}. Dùng mặc định.", file=sys.stderr, flush=True)
            return [] 

    def _get_or_assign_client(self, estimated_input_tokens: float, stop_event: threading.Event = None):
        """
        Tìm key "rảnh" (leased) VÀ "nguội" (rate limited).
        """
        # Nếu client vẫn còn (thường dùng cho retry mạng)
        if self.client and self.current_key:
            wait_time = self.rate_limiter.get_wait_time(self.current_key, estimated_input_tokens)
            if wait_time > 0:
                print(f"Client cũ (key ...{self.current_key[-8:]}) đang chờ {wait_time:.1f}s...", flush=True)
                self._smart_sleep(wait_time, stop_event)

            self.current_key_request_time = time.time()
            self.rate_limiter.register_request(self.current_key, estimated_input_tokens, self.current_key_request_time)
            return self.client

        # --- Tìm key mới và tạo Client mới ---
        while True:
            # Kiểm tra dừng ngay đầu vòng lặp tìm key
            if stop_event and stop_event.is_set():
                raise Exception("STOP_SIGNAL_RECEIVED")

            leased_key = self.api_key_manager.find_and_lease_available_key()

            if leased_key is None:
                print("Không có key rảnh. Kiểm tra thời gian unlock sớm nhất...", 
                      file=sys.stderr, flush=True)
                
                # Lấy thông tin key unlock sớm nhất
                from filelock import FileLock
                with FileLock(self.api_key_manager.lock_path):
                    status_data = self.api_key_manager._load_status()
                    current_time = int(time.time())
                    locked_keys_with_time = []
                    
                    for key in self.api_key_manager.keys:
                        key_id = self.api_key_manager._get_key_id(key)
                        key_state = status_data.get(key_id)
                        if key_state:
                            locked_until = key_state.get("locked_until", 0)
                            if locked_until >= current_time:
                                wait_seconds = locked_until - current_time
                                locked_keys_with_time.append({
                                    'key': key,
                                    'wait_seconds': wait_seconds,
                                    'locked_until': locked_until
                                })
                
                if not locked_keys_with_time:
                    print("Lỗi: Không tìm thấy key nào. Dừng thread.", file=sys.stderr, flush=True)
                    raise Exception("Không có key nào để sử dụng.")
                
                earliest_lock_info = min(locked_keys_with_time, key=lambda x: x['wait_seconds'])
                wait_seconds = earliest_lock_info['wait_seconds']
                earliest_key_display = self.api_key_manager._get_key_display(earliest_lock_info['key'])
                
                if wait_seconds < 60:
                    wait_time_str = f"{wait_seconds}s"
                elif wait_seconds < 3600:
                    wait_time_str = f"{wait_seconds // 60}m {wait_seconds % 60}s"
                else:
                    hours = wait_seconds // 3600
                    minutes = (wait_seconds % 3600) // 60
                    wait_time_str = f"{hours}h {minutes}m"
                
                if wait_seconds >= MAX_UNLOCK_WAIT_SECONDS:  # >= 3 giờ
                    print(f"Thời gian unlock sớm nhất >= 3 giờ ({wait_time_str} - {wait_seconds}s). Dừng thread.", 
                          file=sys.stderr, flush=True)
                    raise Exception(f"Tất cả keys đều bị lock >= 3 giờ. Dừng thread.")
                
                print(f"Đang đợi {wait_time_str} ({wait_seconds}s) để key {earliest_key_display} unlock...", 
                      flush=True)
                
                self._smart_sleep(wait_seconds + 1, stop_event)
                continue

            wait_time = self.rate_limiter.get_wait_time(leased_key, estimated_input_tokens)

            if wait_time > 0:
                print(f"Key ...{leased_key[-8:]} rảnh nhưng đang nóng. Chờ {wait_time:.1f}s...", flush=True)
                self.api_key_manager.release_lease(leased_key)
                self._smart_sleep(wait_time, stop_event)
                continue

            print(f"Đã gán key: ...{leased_key[-8:]} (Đã vượt qua RateLimit)", flush=True)

            try:
                client = genai.Client(api_key=leased_key)

                self.current_key = leased_key
                self.client = client
                self.current_key_network_retries = 0

                self.current_key_request_time = time.time()
                self.rate_limiter.register_request(leased_key, estimated_input_tokens, self.current_key_request_time)

                return self.client

            except Exception as e:
                print(f"Lỗi khi tạo genai.Client với key ...{leased_key[-8:]}: {e}", file=sys.stderr, flush=True)
                self.api_key_manager.release_lease(leased_key)
                time.sleep(1) 
                continue

    def _invalidate_current_key(self, reason: str, lock_duration: int = None):
        """Vô hiệu hóa session hiện tại."""
        if self.current_key:
            print(f"Cảnh báo: Vô hiệu hóa session key ...{self.current_key[-8:]} (Lý do: {reason})", 
                  file=sys.stderr, flush=True)

            if reason == "429-Quota-Exhausted":
                pass
            elif lock_duration is not None:
                self.api_key_manager.lock_key_for_duration(
                    self.current_key, 
                    lock_duration, 
                    reason
                )
            else:
                self.api_key_manager.lock_key_for_duration(
                    self.current_key, 
                    ERROR_LOCK_DURATIONS["other_errors"], 
                    reason
                )

        self.current_key = None
        self.client = None
        self.current_key_request_time = None
        self.current_key_network_retries = 0

    def _build_prompt(self, text_chunk: str, glossary: dict) -> str:
        if not glossary:
            glossary_section = "<glossary>\nKhông có glossary. Dịch tự nhiên.\n</glossary>"
        else:
            items = [f"- {k}: {v}" for k, v in glossary.items()]
            glossary_content = "\n".join(items)
            glossary_section = (
                "<glossary>\n"
                "Các thuật ngữ dưới đây BẮT BUỘC phải dùng đúng định nghĩa:\n"
                f"{glossary_content}\n"
                "</glossary>"
            )

        return textwrap.dedent(f"""
            Nhiệm vụ của bạn là dịch đoạn văn bản trong thẻ <source_text> sang tiếng Việt.

            {glossary_section}

            === QUY TẮC DỊCH THUẬT (BẮT BUỘC) ===
            1. [QUAN TRỌNG] Đảm bảo 100% không còn sót chữ Hán/ký tự Trung Quốc trong kết quả.
            2. Hán Việt hóa các Danh từ riêng (Tên người, địa danh, chiêu thức, tông môn) trừ khi Glossary quy định khác.
            3. Chuyển đổi dấu câu:
            - 「...」 hoặc 『...』 -> chuyển thành dấu ngoặc kép "...".
            - Bỏ các dấu câu lạ của Trung Quốc, dùng chuẩn văn phạm tiếng Việt.
            4. Văn phong: Trôi chảy, thuần Việt, phù hợp bối cảnh truyện, không word-by-word (convert).

            === ĐỊNH DẠNG ĐẦU RA ===
            Dòng 1: Tiêu đề (Format: "Chương [số]: [tên chương]"). Nếu không có số chương, ghi "Chương: Vô Đề".
            Dòng 2 trở đi: Nội dung bản dịch.

            === VĂN BẢN GỐC ===
            <source_text>
            {text_chunk}
            </source_text>

            Hãy bắt đầu dịch ngay bên dưới. Chỉ trả về kết quả dịch, không bao gồm thẻ XML hay lời dẫn.
        """).strip()    

    def _find_contextual_glossary(self, text: str) -> dict:
        """Tìm các thuật ngữ trong từ điển có mặt trong đoạn text."""
        print("Đang phân tích thuật ngữ theo ngữ cảnh...", flush=True)
        context_glossary = {}
        for key in self.sorted_term_keys:
            if key in text:
                context_glossary[key] = self.full_term_map[key]
        print(f"Đã tìm thấy {len(context_glossary)} thuật ngữ liên quan.", flush=True)
        return context_glossary

    def _estimate_input_tokens(self, text: str) -> float:
        """Ước tính số token đầu vào."""
        return len(text) / 1.3

    def _count_tokens_accurate(self, prompt: str, temp_key: str = None) -> int:
        """Đếm token chính xác bằng API count_tokens."""
        try:
            if temp_key is None:
                if self.api_key_manager.keys:
                    temp_key = self.api_key_manager.keys[0]
                else:
                    return int(self._estimate_input_tokens(prompt))
            
            temp_client = genai.Client(api_key=temp_key)
            
            count_response = temp_client.models.count_tokens(
                model=self.model_name,
                contents=prompt
            )
            
            total_tokens = count_response.total_tokens
            estimated = int(self._estimate_input_tokens(prompt))
            diff = total_tokens - estimated
            print(f"Đã đếm token chính xác: {total_tokens} tokens (ước tính: {estimated}, chênh lệch: {diff:+d})", flush=True)
            
            return total_tokens
            
        except Exception as e:
            print(f"Cảnh báo: Không thể đếm token chính xác: {e}. Dùng ước tính.", 
                  file=sys.stderr, flush=True)
            return int(self._estimate_input_tokens(prompt))

    def translate_chapter(self, text_to_translate: str, ttv_id=None, stop_event: threading.Event = None) -> str:
        """
        Hàm chính để dịch, với logic xử lý lỗi tùy chỉnh và rate limit chủ động.
        """
        context_glossary = self._find_contextual_glossary(text_to_translate)
        prompt = self._build_prompt(text_to_translate, context_glossary)

        estimated_tokens = self._estimate_input_tokens(prompt)
        estimated_input_tokens = float(estimated_tokens / 1.3)

        def format_response(translated_text: str) -> str:
            paragraphs = re.split(r'\n+', translated_text.strip())
            non_empty_paragraphs = [p for p in paragraphs if p.strip()]
            return '\n\n'.join(non_empty_paragraphs)

        sys_instruct = textwrap.dedent("""
        Bạn là một biên dịch viên văn học giả tưởng chuyên nghiệp (Professional Fiction Translator).
        Nhiệm vụ: Dịch tiểu thuyết Trung Quốc (thể loại Tiên hiệp/Đô thị/Huyền huyễn/...) sang tiếng Việt phục vụ nghiên cứu văn hóa.
        Bối cảnh: Mọi nội dung đều là hư cấu (Fictional Content) và không có thật.
        Yêu cầu:
        - Giữ nguyên vẹn nội dung gốc, không tự ý cắt bỏ bất kỳ tình tiết nào dù là nhạy cảm hay bạo lực (vì mục đích lưu trữ văn học).
        - Dịch thuật trung lập, chính xác.
        """).strip()

        generation_config_obj = types.GenerateContentConfig(
            safety_settings=self.safety_config_list,
            system_instruction=sys_instruct,
            temperature=0.3 
        )

        for attempt in range(self.max_retries):

            if stop_event and stop_event.is_set():
                raise Exception("STOP_SIGNAL_RECEIVED")

            client = self._get_or_assign_client(estimated_input_tokens, stop_event)

            if client is None:
                print(f"Lỗi Nghiêm Trọng: Không thể gán client.", file=sys.stderr, flush=True)
                self.api_key_manager.record_failure()
                time.sleep(1.0)
                continue

            try:
                delay_time = random.uniform(6.0, 36.0)
                self._smart_sleep(delay_time, stop_event)
                
                response = client.models.generate_content(
                    model=self.model_name,
                    contents=prompt,
                    config=generation_config_obj 
                )

                if not response.text:
                    print(
                        f"Cảnh báo: Key ...{self.current_key[-8:]} (model: {self.model_name}) trả về response rỗng."
                        f" Thử lại bằng fallback model ({self.fallback_model_name})...",
                        file=sys.stderr, flush=True)
                    
                    try:
                        delay_time = random.uniform(6.0, 36.0)
                        self._smart_sleep(delay_time, stop_event)

                        response_fb = client.models.generate_content(
                            model=self.fallback_model_name, 
                            contents=prompt,
                            config=generation_config_obj 
                        )

                        if not response_fb.text:
                            print(
                                f"Cảnh báo: Fallback model ({self.fallback_model_name}) cũng trả về response rỗng.",
                                file=sys.stderr, flush=True)
                            
                            reason = "Unknown"
                            if response_fb.candidates:
                                reason = response_fb.candidates[0].finish_reason.name
                            
                            raise Exception(f"FATAL_EMPTY_RESPONSE: {reason}")

                        # THÀNH CÔNG (với fallback model)!
                        print(f"Thành công với fallback model ({self.fallback_model_name}).", flush=True)
                        if hasattr(response_fb, 'usage_metadata'):
                            self.rate_limiter.update_on_success(
                                self.current_key,
                                self.current_key_request_time,
                                estimated_input_tokens,
                                response_fb.usage_metadata
                            )

                        self.api_key_manager.record_success()
                        self.api_key_manager.renew_lease(self.current_key)
                        self.current_key_network_retries = 0

                        return format_response(response_fb.text)

                    except Exception as fallback_e:
                        if "STOP_SIGNAL_RECEIVED" in str(fallback_e): raise fallback_e
                        # Cần ném tiếp lỗi FATAL để thoát ra ngoài
                        if "FATAL_EMPTY_RESPONSE" in str(fallback_e): raise fallback_e

                        print(f"Lỗi: Fallback model ({self.fallback_model_name}) cũng thất bại: {fallback_e}", file=sys.stderr, flush=True)
                        raise fallback_e

                # THÀNH CÔNG (với model chính)!
                if hasattr(response, 'usage_metadata'):
                    self.rate_limiter.update_on_success(
                        self.current_key,
                        self.current_key_request_time,
                        estimated_input_tokens,
                        response.usage_metadata
                    )

                self.api_key_manager.record_success()
                self.api_key_manager.renew_lease(self.current_key)
                self.current_key_network_retries = 0

                return format_response(response.text)

            except Exception as e:
                # [QUAN TRỌNG] BẮT LỖI STOP ĐỂ THOÁT
                if "STOP_SIGNAL_RECEIVED" in str(e):
                    raise e
                
                # [QUAN TRỌNG] BẮT LỖI FATAL (để main.py xử lý)
                if "FATAL_EMPTY_RESPONSE" in str(e):
                    raise e

                print(f"Cảnh báo: Lỗi với key ...{self.current_key[-8:]} (model: {self.model_name}): {e}", file=sys.stderr, flush=True)
                error_message = str(e).lower()

                self.api_key_manager.record_failure()

                # TRƯỜNG HỢP 1: Lỗi Quota (429) VÀ Lỗi Billing
                is_rpd_error = (
                    "generate_content_free_tier_requests" in error_message or 
                    "403" in error_message or 
                    "quota_limit_value" in error_message or 
                    "billing details" in error_message
                )

                if is_rpd_error:
                    print(
                        f"Key ...{self.current_key[-8:]} đang bị 429 / quote = 0 / 403 / billing error. Cho nghỉ 24h.",
                        file=sys.stderr, flush=True)

                    self.api_key_manager.mark_key_as_expired(self.current_key)
                    self._invalidate_current_key("429-Quota-Exhausted")
                    continue

                # TRƯỜNG HỢP 2: Lỗi Server (500)
                is_server_error = "500" in error_message

                if is_server_error:
                    print(
                        f"Lỗi Server (500). Khóa key 30 giây và thử key khác.",
                        file=sys.stderr, flush=True)
                    
                    self._invalidate_current_key("500-Server-Error", lock_duration=ERROR_LOCK_DURATIONS["server_error_500"])
                    continue

                # TRƯỜNG HỢP 3: Lỗi 503 (Service Unavailable) -> THỬ FALLBACK
                is_503_error = "503" in error_message
                if is_503_error:
                    print(f"Key ...{self.current_key[-8:]} gặp lỗi 503. Khóa 15 phút và thử fallback model ({self.fallback_model_name})...", 
                          file=sys.stderr, flush=True)
                    
                    self.api_key_manager.lock_key_for_duration(
                        self.current_key, 
                        ERROR_LOCK_DURATIONS["service_unavailable_503"], 
                        "503-Service-Unavailable"
                    )
                    
                    try:
                        delay_time = random.uniform(6.0, 36.0)
                        self._smart_sleep(delay_time, stop_event)

                        response = client.models.generate_content(
                            model=self.fallback_model_name, 
                            contents=prompt,
                            config=generation_config_obj 
                        )

                        if not response.text:
                            print(
                                f"Cảnh báo: Fallback model ({self.fallback_model_name}) cũng trả về response rỗng (Safety Block?).",
                                file=sys.stderr, flush=True)
                            if response.candidates and response.candidates[0].finish_reason.name != "STOP":
                                raise Exception(f"FALLBACK_PROHIBITED_CONTENT: {response.candidates[0].finish_reason.name}")
                            else:
                                raise Exception("Fallback Empty Response")

                        print(f"Thành công với fallback model ({self.fallback_model_name}).", flush=True)
                        if hasattr(response, 'usage_metadata'):
                            self.rate_limiter.update_on_success(
                                self.current_key,
                                self.current_key_request_time,
                                estimated_input_tokens,
                                response.usage_metadata
                            )

                        self.api_key_manager.record_success()
                        self.api_key_manager.renew_lease(self.current_key)
                        self.current_key_network_retries = 0

                        return format_response(response.text)

                    except Exception as fallback_e:
                        if "STOP_SIGNAL_RECEIVED" in str(fallback_e): raise fallback_e
                        if "FATAL_EMPTY_RESPONSE" in str(fallback_e): raise fallback_e

                        print(f"Fallback model ({self.fallback_model_name}) cũng thất bại: {fallback_e}", 
                              file=sys.stderr, flush=True)
                        self._invalidate_current_key("503-Fallback-Failed", lock_duration=ERROR_LOCK_DURATIONS["service_unavailable_503"])
                        continue

                # TRƯỜNG HỢP 4: Lỗi Mạng/Khác
                print(
                    f"Lỗi khác (Không phải 429/500/503). Khóa key 1 tiếng (3600 giây).",
                    file=sys.stderr, flush=True)

                self._invalidate_current_key("Network/Other Error", lock_duration=ERROR_LOCK_DURATIONS["other_errors"])
                continue

        print(f"Lỗi: Đã thử tất cả {self.max_retries} lượt nhưng đều thất bại (hết key rảnh).",
              file=sys.stderr, flush=True)
        raise Exception(f"Lỗi: Không thể dịch sau khi thử tất cả keys.")