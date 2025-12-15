# web_dashboard.py
import json
import subprocess
import sys
import threading
import re
import io
import os
import contextlib
import traceback
import time
from flask import Flask, jsonify, render_template, request
from flask_socketio import SocketIO

from datetime import datetime, timedelta

try:
    import pytz
    PYTZ_IMPORTED = True
except ImportError:
    PYTZ_IMPORTED = False
    print("CẢNH BÁO: 'pytz' chưa được cài đặt (pip install pytz).")
    print("Không thể tính toán múi giờ PT, sẽ dùng logic khóa 24h fallback.")

try:
    from google import genai
    from google.genai import types
    GOOGLE_AI_IMPORTED = True
except ImportError:
    GOOGLE_AI_IMPORTED = False
    print("WARNING: 'google-genai' hoặc 'src.config' không thể import.")
    print("Hãy chạy: pip install google-genai")
    print("Chức năng 'Check API Keys' sẽ bị vô hiệu hóa.")

from src.config import (
    GEMINI_API_KEYS,
    GEMINI_MODEL_NAME,
    SAFETY_SETTINGS,
    GEMINI_RPM_LIMIT,
    GEMINI_TPM_LIMIT,
)

# Import các dịch vụ và logic chính
from src.dictionary_manager import DictionaryManager
from src.api_key_manager import ApiKeyManager
from src.rate_limiter import KeyRateLimiter
from src.scraper import Scraper
from src.uploader import TangThuvienClient
from src.logger import FileLogger
from main import run_full_translation_process, get_book_config_by_id
from src.thread_safe_logger import ThreadSafeLogger

print("--- [WEB-DASHBOARD] ---")
print("Đang tải các dịch vụ DÙNG CHUNG (Singleton Services)...")

try:
    # 1. Từ điển (Tốn RAM - Chỉ tải 1 lần)
    G_DICT_MANAGER = DictionaryManager()

    # 2. Key Manager (Quản lý file status - Chỉ 1)
    G_KEY_MANAGER = ApiKeyManager()

    # 3. Rate Limiter (Quản lý RPM/TPM - Chỉ 1)
    G_RATE_LIMITER = KeyRateLimiter(
        rpm_limit=GEMINI_RPM_LIMIT,
        tpm_limit=GEMINI_TPM_LIMIT,
    )

    print("Tải dịch vụ DÙNG CHUNG thành công! Web dashboard đã sẵn sàng.")
except Exception as e:
    print(f"LỖI NGHIÊM TRỌNG: Không thể tải dịch vụ (từ điển?): {e}")
    traceback.print_exc()
    sys.exit(1)

# --- BIẾN TOÀN CỤC ---
job_processes = {}
stop_events = {}
job_lock = threading.Lock()
key_check_thread = None
key_check_lock = threading.Lock()

# Đường dẫn
PROJECT_ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
STATUS_FILE_PATH = os.path.join(PROJECT_ROOT_DIR, 'api_key_status.json')


# --- Các hàm helper ---
def get_book_list():
    try:
        config_path = os.path.join(PROJECT_ROOT_DIR, 'books_to_run.json')
        with open(config_path, 'r', encoding='utf-8') as f:
            books = json.load(f)
        return books
    except Exception as e:
        print(f"Lỗi khi đọc 'books_to_run.json': {e}")
        return []

def _load_status_file():
    if not os.path.exists(STATUS_FILE_PATH):
        return {}
    try:
        with open(STATUS_FILE_PATH, 'r', encoding='utf-8') as f:
            content = f.read()
            if not content: return {}
            data = json.loads(content)
            if isinstance(data, dict) and 'keys' in data and isinstance(data['keys'], dict):
                return data['keys']
            if isinstance(data, dict) and 'keys' not in data:
                return data
            return {}
    except Exception as e:
        print(f"Lỗi đọc {STATUS_FILE_PATH}: {e}")
        return {}

def _save_status_file(data):
    try:
        wrapper_data = {"keys": data}
        with open(STATUS_FILE_PATH, 'w', encoding='utf-8') as f:
            json.dump(wrapper_data, f, indent=4)
    except Exception as e:
        print(f"Lỗi ghi {STATUS_FILE_PATH}: {e}")

def _build_safety_config_for_check():
    safety_settings_list = []
    category_map = {
        'HATE_SPEECH': 'HARM_CATEGORY_HATE_SPEECH',
        'HARASSMENT': 'HARM_CATEGORY_HARASSMENT',
        'SEXUALLY_EXPLICIT': 'HARM_CATEGORY_SEXUALLY_EXPLICIT',
        'DANGEROUS_CONTENT': 'HARM_CATEGORY_DANGEROUS_CONTENT',
    }
    try:
        for category_str, threshold_str in SAFETY_SETTINGS.items():
            if category_str in category_map:
                safety_settings_list.append(
                    types.SafetySetting(
                        category=category_map[category_str],
                        threshold=threshold_str
                    )
                )
        return safety_settings_list
    except Exception as e:
        print(f"Lỗi safety config: {e}", file=sys.stderr)
        return []

# --- Logic Check Key Chính ---
def check_keys_thread_target():
    global key_check_thread, PYTZ_IMPORTED

    def log(message):
        print(message, flush=True)
        socketio.emit('key_check_log', {'message': message})

    if not GOOGLE_AI_IMPORTED:
        log("[LỖI] Thiếu thư viện 'google-genai'.")
        with key_check_lock: key_check_thread = None
        return

    try:
        log(f"Bắt đầu kiểm tra {len(GEMINI_API_KEYS)} API keys...")
        
        TEST_PROMPT = "Hello, how are you?"
        safety_config_list = _build_safety_config_for_check()
        generation_config = {"safety_settings": safety_config_list}

        live_keys_full = []
        live_keys_display = []
        
        # Các list key lỗi TẠM THỜI (Được lưu vào good_keys)
        dead_keys_quota_full = []     # Lỗi Hết Quota Free Tier (429)
        dead_keys_quota_display = []
        
        dead_keys_503_full = []       # Lỗi Server (503)
        dead_keys_503_display = []

        # Các list key lỗi CHẾT/LOẠI BỎ (KHÔNG lưu)
        dead_keys_403_full = []       # Lỗi 403, Quota Limit Value, Billing, v.v.
        dead_keys_403_display = []
        error_keys_full = []          # Lỗi không xác định
        error_keys = []

        for i, key in enumerate(GEMINI_API_KEYS):
            key_display = f"...{key[-8:]}"
            log_line = f"Check {i + 1}/{len(GEMINI_API_KEYS)} ({key_display})... "

            try:
                client = genai.Client(api_key=key)
                response = client.models.generate_content(
                    model=GEMINI_MODEL_NAME,
                    contents=TEST_PROMPT,
                    config=generation_config
                )
                
                if response.text:
                    log_line += "✅ SỐNG"
                else:
                    log_line += "⚠️ SỐNG (No text)"
                
                live_keys_full.append(key)
                live_keys_display.append(key_display)

            except Exception as e:
                error_message = str(e).lower()
                original_error_str = str(e).split('\n')[0][:150]

                # --- PHÂN LOẠI LỖI ---
                
                # 1. Nhóm lỗi CHẾT (Loại bỏ): 403, Limit Value, BILLING
                is_403_error = "403" in error_message or "quota_limit_value" in error_message
                is_billing_error = "billing details" in error_message

                # 2. Nhóm lỗi TẠM THỜI (Giữ lại): Quota Free Tier (429)
                is_quota_error = "generate_content_free_tier_requests" in error_message and not is_403_error and not is_billing_error

                # 3. Nhóm lỗi TẠM THỜI (Giữ lại): 503
                is_503_error = "503" in error_message and not is_403_error and not is_billing_error

                if is_quota_error:
                    reason = "HẾT QUOTA (24h)"
                    log_line += f"❌ {reason}"
                    dead_keys_quota_full.append(key)
                    dead_keys_quota_display.append((key_display, reason, original_error_str))

                elif is_billing_error:
                    # XỬ LÝ NHƯ 403: LOẠI BỎ, KHÔNG LƯU
                    reason = "LỖI BILLING (LOẠI BỎ)"
                    log_line += f"❌ {reason}"
                    dead_keys_403_full.append(key) 
                    dead_keys_403_display.append((key_display, reason, original_error_str))
                
                elif is_403_error:
                    reason = "LỖI 403/LIMIT VALUE (LOẠI BỎ)"
                    log_line += f"❌ {reason}"
                    dead_keys_403_full.append(key)
                    dead_keys_403_display.append((key_display, reason, original_error_str))
                
                elif is_503_error:
                    reason = "LỖI 503 (15p)"
                    log_line += f"❌ {reason}"
                    dead_keys_503_full.append(key)
                    dead_keys_503_display.append((key_display, reason, original_error_str))
                    
                else:
                    reason = "LỖI KHÁC (LOẠI BỎ)"
                    log_line += f"⚠️ {reason} - {error_message}"
                    error_keys.append((key_display, error_message))
                    error_keys_full.append(key)

            time.sleep(1.5)
            log(log_line)
            socketio.sleep(0.1)

        # --- GHI FILE GOOD_KEYS_LIST.TXT ---
        # Chỉ lưu: Live + Quota (Free Tier) + 503
        # Lỗi Billing và 403 bị loại bỏ hoàn toàn khỏi file này.
        if error_keys_full or dead_keys_403_full:
            try:
                good_keys_list = live_keys_full + dead_keys_quota_full + dead_keys_503_full
                good_keys_filename = 'good_keys_list.txt'
                good_keys_path = os.path.join(PROJECT_ROOT_DIR, good_keys_filename)

                log("\n" + "=" * 30)
                log("  LỌC FILE KEY (CHỈ LƯU KEY SỐNG/HẾT QUOTA/503)")
                log("=" * 30)
                log(f"Loại bỏ: {len(error_keys_full) + len(dead_keys_403_full)} keys (Billing/403/Khác).")
                log(f"Đang lưu: {len(good_keys_list)} keys.")

                with open(good_keys_path, 'w', encoding='utf-8') as f:
                    f.write(f"# Danh sách key hợp lệ (Sống + Quota Free/503), tạo lúc: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                    f.write(f"# Tổng: {len(good_keys_list)} keys. Đã loại bỏ key Billing/403/Invalid.\n\n")
                    for key in good_keys_list:
                        f.write(f'{key}\n')

                log(f"Đã ghi file '{good_keys_filename}' thành công!")

            except Exception as e_file:
                log(f"LỖI: Không thể tạo file {good_keys_filename}: {e_file}")

        # --- CẬP NHẬT TRẠNG THÁI JSON ---
        log("\n" + "=" * 30)
        log("  CẬP NHẬT TRẠNG THÁI (JSON)")
        log("=" * 30)
        
        try:
            reset_timestamp = 0
            # Tính timestamp khóa 24h (dùng chung cho cả Quota và key bị Loại Bỏ để tránh check lại ngay)
            if dead_keys_quota_full or dead_keys_403_full:
                if PYTZ_IMPORTED:
                    try:
                        pt_tz = pytz.timezone('America/Los_Angeles')
                        now_pt = datetime.now(pt_tz)
                        tomorrow_pt = now_pt + timedelta(days=1)
                        exp_dt = tomorrow_pt.replace(hour=0, minute=5, second=0, microsecond=0)
                        reset_timestamp = int(exp_dt.timestamp())
                    except: pass
                
                if reset_timestamp == 0:
                    reset_timestamp = int(time.time()) + 86700 # 24h + 5p

            old_status = _load_status_file()
            new_status = {}
            
            config_keys = set(GEMINI_API_KEYS)
            live_set = set(live_keys_full)
            
            # Quota + 403 + Billing đều set locked_until 24h trong JSON (để tool không check lại ngay)
            # Nhưng chỉ Quota mới được vào good_keys_list.txt
            quota_lock_set = set(dead_keys_quota_full + dead_keys_403_full)
            short_lock_set = set(dead_keys_503_full)
            
            for key in config_keys:
                if key in live_set:
                    new_status[key] = {"locked_until": 0}
                elif key in quota_lock_set:
                    new_status[key] = {"locked_until": reset_timestamp}
                elif key in short_lock_set:
                    new_status[key] = {"locked_until": int(time.time()) + 900}
                elif key in old_status:
                    new_status[key] = old_status[key]
                else:
                    new_status[key] = {"locked_until": 0}

            _save_status_file(new_status)
            log("Đã đồng bộ xong api_key_status.json")

        except Exception as e:
            log(f"Lỗi cập nhật JSON: {e}")

        log("\n" + "=" * 30)
        log(f"✅ Live: {len(live_keys_display)}")
        log(f"⚠️ Quota Free Tier (Lưu, Khóa 24h): {len(dead_keys_quota_display)}")
        log(f"⏳ 503 (Lưu, Khóa 15p): {len(dead_keys_503_display)}")
        log(f"🗑️ Billing/403/Hỏng (LOẠI BỎ): {len(dead_keys_403_display) + len(error_keys)}")
        
        for k, r, e in dead_keys_403_display:
             log(f"  - Loại bỏ: {k} ({r})")
        
        log("Kiểm tra hoàn tất.")

    except Exception as e:
        log(f"\n[LỖI TỔNG] {e}")
    finally:
        with key_check_lock: key_check_thread = None


# --- Setup App & Logger ---
app = Flask(__name__, template_folder=os.path.join(PROJECT_ROOT_DIR, 'templates'))
socketio = SocketIO(app, cors_allowed_origins="*")

original_stdout = sys.stdout
original_stderr = sys.stderr
G_THREAD_LOGGER = ThreadSafeLogger(original_stdout)
sys.stdout = G_THREAD_LOGGER
sys.stderr = G_THREAD_LOGGER

def get_book_status_data(story_id):
    def format_duration(seconds):
        if seconds < 0: return "0s"
        h = int(seconds // 3600)
        m = int((seconds % 3600) // 60)
        s = int(seconds % 60)
        return f"{h}h {m}m {s}s" if h > 0 else (f"{m}m {s}s" if m > 0 else f"{s}s")

    books = get_book_list()
    book_info = next((b for b in books if b.get('ttv_story_id') == story_id), None)
    if not book_info: return None
    
    job_info = job_processes.get(story_id)
    status = "off"
    msg = "Tắt"
    dur = "0s"
    total = 0
    done = 0
    uploaded = 0
    
    if job_info:
        msg = job_info.get('last_message', '...')
        total = job_info.get('total_chapters_batch', 0)
        done = job_info.get('completed_chapters_batch', 0)
        uploaded = job_info.get('total_uploaded_in_session', 0)
        start = job_info.get('start_time', 0)
        
        if job_info['status'] == 'running':
            status = 'running'
            if start > 0: dur = format_duration(time.time() - start)
        else:
            end = job_info.get('end_time', 0)
            if start > 0 and end > 0: dur = format_duration(end - start)

    book_info.update({
        "status": status,
        "last_message": msg,
        "total_chapters": total,
        "completed_chapters": done,
        "total_uploaded_in_session": uploaded,
        "session_duration": dur
    })
    return book_info

class SocketIOJobLogger:
    def __init__(self, story_id):
        self.story_id = story_id
        self.re_total = re.compile(r"\[PROGRESS_TOTAL:(\d+)]")
        self.re_current = re.compile(r"\[PROGRESS_CURRENT:(\d+)]")

    def write(self, message):
        message = message.strip()
        if not message: return

        is_prog = False
        match_t = self.re_total.match(message)
        match_c = self.re_current.match(message)

        if match_t:
            is_prog = True
            try:
                val = int(match_t.group(1))
                with job_lock:
                    if self.story_id in job_processes:
                        job_processes[self.story_id]['total_chapters_batch'] = val
            except: pass
        elif match_c:
            is_prog = True
            try:
                val = int(match_c.group(1))
                with job_lock:
                    if self.story_id in job_processes:
                        job_processes[self.story_id]['completed_chapters_batch'] = val
                        job_processes[self.story_id]['total_uploaded_in_session'] = val
            except: pass

        if not is_prog:
            with job_lock:
                if self.story_id in job_processes:
                    job_processes[self.story_id]['last_message'] = message

        s = get_book_status_data(self.story_id)
        if s: socketio.emit('status_update', s)

    def flush(self): pass

# --- HÀM CHẠY JOB (ĐÃ SỬA) ---
def run_job_in_thread(story_id, stop_event):
    logger_instance = None
    try:
        book_config, base_dir = get_book_config_by_id(story_id)
        if not book_config: raise Exception("No config found")

        book_id = "book_" + story_id
        out_dir = os.path.join(base_dir, "progress", book_id)
        os.makedirs(out_dir, exist_ok=True)
        log_path = os.path.join(out_dir, 'book.log')

        logger_instance = FileLogger(log_path, main_terminal=original_stdout)
        socket_logger = SocketIOJobLogger(story_id)
        G_THREAD_LOGGER.register_loggers_for_this_thread([logger_instance, socket_logger])

        print(f"[Thread-{story_id}] Start. Log: {log_path}")
        
        scraper = Scraper()
        uploader = TangThuvienClient()

        run_full_translation_process(
            dict_manager=G_DICT_MANAGER,
            api_key_manager=G_KEY_MANAGER,
            rate_limiter=G_RATE_LIMITER,
            scraper=scraper,
            uploader=uploader,
            book_url=book_config['book_url'],
            base_output_dir=os.path.join(base_dir, "progress"),
            ttv_story_id=book_config['ttv_story_id'],
            chapter_limit=book_config.get('chapter_limit', None),
            stop_event=stop_event
        )

    except Exception as e:
        err_msg = f"Lỗi: {e}"
        print(f"\n[Thread-{story_id}] {err_msg}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        with job_lock:
            if story_id in job_processes: job_processes[story_id]['last_message'] = err_msg
    finally:
        G_THREAD_LOGGER.unregister_loggers_for_this_thread()
        if logger_instance: logger_instance.close()
        
        if story_id in stop_events:
            del stop_events[story_id]

        with job_lock:
            if story_id in job_processes:
                if stop_event.is_set():
                    job_processes[story_id]['last_message'] = "⛔ Đã dừng bởi người dùng"
                elif "Lỗi" not in job_processes[story_id]['last_message']:
                    job_processes[story_id]['last_message'] = "✅ Hoàn thành"
                
                job_processes[story_id]['status'] = 'off'
                job_processes[story_id]['process'] = None
                job_processes[story_id]['end_time'] = time.time()
            
            s = get_book_status_data(story_id)
            if s: socketio.emit('status_update', s)

@app.route('/')
def index(): return render_template('index.html')

@app.route('/api/status')
def get_status():
    books = get_book_list()
    res = []
    with job_lock:
        for b in books:
            sid = b.get('ttv_story_id')
            if sid:
                d = get_book_status_data(sid)
                if d: res.append(d)
    return jsonify(res)

@app.route('/api/start/<story_id>', methods=['POST'])
def start_job(story_id):
    with job_lock:
        if story_id in job_processes and job_processes[story_id]['status'] == 'running':
            return jsonify({"status": "error", "message": "Job đang chạy"}), 400
        
        stop_event = threading.Event()
        stop_events[story_id] = stop_event

        job_processes[story_id] = {
            "status": "running",
            "process": None,
            "last_message": "Đang khởi chạy...",
            "total_chapters_batch": 0,
            "completed_chapters_batch": 0,
            "total_uploaded_in_session": 0,
            "start_time": time.time(),
            "end_time": None
        }
        socketio.emit('status_update', get_book_status_data(story_id))
        
        socketio.start_background_task(target=run_job_in_thread, story_id=story_id, stop_event=stop_event)
        return jsonify({"status": "success", "message": f"Đã chạy {story_id}"})

@app.route('/api/stop/<story_id>', methods=['POST'])
def stop_job(story_id):
    with job_lock:
        if story_id in stop_events:
            print(f"--- NHẬN LỆNH STOP CHO: {story_id} ---")
            stop_events[story_id].set()
            
            if story_id in job_processes:
                job_processes[story_id]['last_message'] = "⏳ Đang dừng..."
                socketio.emit('status_update', get_book_status_data(story_id))
            
            return jsonify({"status": "success", "message": f"Đang dừng job {story_id}. Vui lòng đợi thread kết thúc."})
        else:
            return jsonify({"status": "warning", "message": "Job không chạy hoặc không tìm thấy thread."})

@app.route('/api/check_keys', methods=['POST'])
def start_key_check():
    with key_check_lock:
        global key_check_thread
        if key_check_thread and key_check_thread.is_alive():
            return jsonify({"status": "error", "message": "Đang check key"}), 400

        G_THREAD_LOGGER.register_loggers_for_this_thread([SocketIOJobLogger("check_keys")])

        def wrapper():
            try: check_keys_thread_target()
            finally: G_THREAD_LOGGER.unregister_loggers_for_this_thread()

        key_check_thread = socketio.start_background_task(target=wrapper)
        return jsonify({"status": "success", "message": "Đã bắt đầu check key"})

if __name__ == "__main__":
    print(f"Dashboard: http://127.0.0.1:5000", flush=True)
    socketio.run(app, host='0.0.0.0', port=5000)