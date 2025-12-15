# main.py
import sys
import os
import re
import argparse
import json
import traceback
import time
import signal
import threading
import requests 

from src.logger import FileLogger

from src.dictionary_manager import DictionaryManager
from src.api_key_manager import ApiKeyManager
from src.rate_limiter import KeyRateLimiter
from src.config import GEMINI_RPM_LIMIT, GEMINI_TPM_LIMIT, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID

from src.translator import Translator
from src.scraper import Scraper
from src.progress_manager import ProgressManager
from src.uploader import TangThuvienClient

CHAPTER_TITLE_REGEX = re.compile(
    r"^(?:\*\*)?(?:Chương(?:\s+[^:]+)?|Tên chương):\s*(.+?)(?:\*\*)?$",
    re.IGNORECASE
)

class StopJobException(Exception):
    """Exception riêng để báo hiệu dừng job ngay lập tức."""
    pass

def check_stop(stop_event):
    """Kiểm tra cờ stop, nếu bật thì ném Exception để thoát ra ngoài."""
    if stop_event and stop_event.is_set():
        raise StopJobException("Nhận lệnh dừng từ Dashboard.")

def smart_sleep(seconds, stop_event):
    """
    Thay thế time.sleep(). 
    Nếu bấm Stop trong lúc đang ngủ, nó sẽ tỉnh dậy và dừng ngay.
    """
    if stop_event:
        if stop_event.wait(timeout=seconds):
            raise StopJobException("Dừng trong lúc đang chờ (sleep).")
    else:
        time.sleep(seconds)

# === [HELPER] ĐỌC CONFIG ===
def get_book_config_by_id(story_id: str):
    """
    Đọc file books_to_run.json và tìm config cho story_id cụ thể.
    """
    base_dir = os.path.dirname(os.path.abspath(__file__))
    config_file_path = os.path.join(base_dir, 'books_to_run.json')
    try:
        with open(config_file_path, 'r', encoding='utf-8') as f:
            books = json.load(f)

        for book_config in books:
            # So sánh str để tránh lỗi type
            if str(book_config.get('ttv_story_id')) == str(story_id):
                return book_config, base_dir

        return None, base_dir
    except Exception as e:
        print(f"Warning: Lỗi khi đọc file config: {e}", file=sys.stderr, flush=True)
        return None, base_dir

# === HÀM GỬI BÁO CÁO LỖI TỔNG HỢP ===
def send_batch_error_report(ttv_id, failed_list, critical_error=None):
    """Gửi tin nhắn tổng hợp các chương lỗi về Telegram."""
    if not failed_list and not critical_error:
        return 

    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print(">> [TELEGRAM] Thiếu Token/ChatID, không gửi báo cáo.", file=sys.stderr)
        return

    msg = f"⚠️ BÁO CÁO UPLOAD (TTV_ID: {ttv_id})\n"
    
    if critical_error:
        msg += f"🔥 CRASH DỪNG THREAD: {critical_error}\n"
        msg += "--------------------------------\n"

    if failed_list:
        msg += f"📉 Danh sách chương lỗi ({len(failed_list)}):\n"
        for item in failed_list:
            # Gửi text thô
            line = f"• C{item['chapter']}: {item['reason']}\n🔗 {item['url']}\n\n"
            
            if len(msg) + len(line) > 3800:
                msg += "...(Danh sách quá dài, xem log server)..."
                break
            msg += line
            
        msg += "👉 Vui lòng Manual Convert các link trên!"
    
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        
        # [QUAN TRỌNG] Không dùng parse_mode Markdown để tránh lỗi ký tự đặc biệt
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": msg
        }
        
        response = requests.post(url, json=payload, timeout=10)
        
        # Kiểm tra HTTP Status Code
        if response.status_code == 200:
            print(f">> [TELEGRAM] Đã gửi báo cáo tổng hợp ({len(failed_list)} lỗi).", flush=True)
        else:
            print(f">> [TELEGRAM] LỖI GỬI (HTTP {response.status_code}): {response.text}", file=sys.stderr, flush=True)

    except Exception as e:
        print(f">> [TELEGRAM] Không gửi được báo cáo (Exception): {e}", file=sys.stderr)

def run_full_translation_process(
        dict_manager: DictionaryManager,
        api_key_manager: ApiKeyManager,
        rate_limiter: KeyRateLimiter,
        scraper: Scraper,
        uploader: TangThuvienClient,
        book_url: str,
        base_output_dir: str,
        ttv_story_id: str,
        chapter_limit: int | None,
        chapter_offset: int = 0, 
        stop_event=None 
):
    """
    Hàm chính điều phối toàn bộ quá trình.
    """
    
    # === [AUTO-FIX OFFSET] ===
    try:
        print(f"\n[DEBUG] Đang chạy với TTV_ID: {ttv_story_id}", flush=True)
        loaded_config, _ = get_book_config_by_id(ttv_story_id)
        if loaded_config:
            offset_in_json = loaded_config.get('chapter_offset', 0)
            print(f"[DEBUG] Offset trong file JSON là: {offset_in_json}", flush=True)
            
            # Logic Auto-fix: Nếu tham số = 0 mà JSON != 0 thì lấy JSON
            if chapter_offset == 0 and isinstance(offset_in_json, int) and offset_in_json != 0:
                chapter_offset = offset_in_json
                print(f"ℹ️ [AUTO-FIX] Đã tự động cập nhật Offset thành: {chapter_offset}", flush=True)
        else:
             print(f"[DEBUG] ❌ Không tìm thấy config cho ID {ttv_story_id}", flush=True)
    except Exception as e:
        print(f"Warning: Lỗi khi auto-load config: {e}", file=sys.stderr)
    
    shutdown_requested = False
    
    def signal_handler(sig, frame):
        nonlocal shutdown_requested
        if not shutdown_requested:
            shutdown_requested = True
            print("\n" + "="*60, flush=True)
            print("⚠️  Nhận tín hiệu dừng (Ctrl+C). Đang lưu tiến độ...", flush=True)
            print("="*60, flush=True)
        else:
            print("\n⚠️  Nhận tín hiệu dừng lần 2. Thoát ngay lập tức...", flush=True)
            sys.exit(1)
    
    if threading.current_thread() is threading.main_thread():
        try:
            signal.signal(signal.SIGINT, signal_handler)
            signal.signal(signal.SIGTERM, signal_handler)
        except ValueError:
            pass

    failed_chapters = []
    critical_error_msg = None

    try:
        translator = Translator(
            dictionary_manager=dict_manager,
            api_key_manager=api_key_manager,
            rate_limiter=rate_limiter
        )
    except Exception as e:
        print(f"Lỗi khi khởi tạo Translator (kiểm tra API key?): {e}", file=sys.stderr, flush=True)
        raise

    book_id = "book_" + ttv_story_id
    book_output_dir = os.path.join(base_output_dir, book_id)
    os.makedirs(book_output_dir, exist_ok=True)

    progress_file_path = os.path.join(book_output_dir, 'progress.json')
    progress_manager = ProgressManager(state_file=progress_file_path)

    print(f"--- Tool đã sẵn sàng! ---", flush=True)
    print(f"Đang xử lý truyện: {book_id} (URL: {book_url})", flush=True)
    
    if chapter_offset != 0:
        print(f"ℹ️  CẤU HÌNH OFFSET: Cộng thêm {chapter_offset} vào số chương gốc.", flush=True)

    print(f"Sẽ lưu tiến độ vào: {progress_file_path}", flush=True)

    all_chapters = scraper.get_chapter_links(book_url)
    if not all_chapters:
        print("Không có chương nào để dịch. Thoát.", flush=True)
        return

    last_processed_url = progress_manager.get_last_processed_url(book_id)
    chapters_to_process = []

    if last_processed_url is None:
        print("Phát hiện truyện mới. Bắt đầu dịch từ chương đầu tiên.", flush=True)
        chapters_to_process = all_chapters
    else:
        print(f"Đang tìm chương cuối cùng đã dịch: {last_processed_url}", flush=True)
        found_last = False
        for chapter in all_chapters:
            if found_last:
                chapters_to_process.append(chapter)
            elif chapter['url'] == last_processed_url:
                found_last = True

        if not found_last:
            print("Cảnh báo: URL đang bị lỗi (có thể là không tồn tại). Dừng lại.", file=sys.stderr, flush=True)
            return 
        elif not chapters_to_process:
            print("Không có chương mới. Bạn đã dịch đến chương mới nhất.", flush=True)
            return
        else:
            print(f"Tìm thấy {len(chapters_to_process)} chương mới.", flush=True)

    if chapter_limit is not None and chapter_limit > 0:
        total_available = len(chapters_to_process)
        if total_available == 0:
            print("Không có chương mới nào để áp dụng giới hạn.", flush=True)
            return
        chapters_to_process = chapters_to_process[:chapter_limit]
        print(
            f"Đã áp dụng giới hạn: Chỉ xử lý {len(chapters_to_process)} chương (trong tổng số {total_available} chương mới).",
            flush=True)
    elif chapter_limit is not None:
        print("Giới hạn chương không hợp lệ (<= 0). Sẽ không dịch chương nào.", flush=True)
        return

    total_batch = len(chapters_to_process)
    if total_batch == 0:
        print("Không có chương nào trong batch này để xử lý.", flush=True)
        return

    print(f"Bắt đầu dịch và upload batch gồm {total_batch} chương...", flush=True)
    print(f"[PROGRESS_TOTAL:{total_batch}]", flush=True)

    # === BẮT ĐẦU VÒNG LẶP CHÍNH ===
    try: # [OUTER TRY]
        for i, chapter_info in enumerate(chapters_to_process, 1):

            # --- [INNER TRY] ---
            try:
                check_stop(stop_event)

                if shutdown_requested:
                    print("\n⚠️  Đang dừng theo yêu cầu. Đang lưu tiến độ...", flush=True)
                    break
                
                title = chapter_info['title']
                url = chapter_info['url']
                
                # Tính Index với Offset
                try:
                    raw_index = all_chapters.index(chapter_info) + 1
                    final_upload_index = raw_index + chapter_offset
                except ValueError:
                    raw_index = 0
                    final_upload_index = 0

                print(f"\n--- Bắt đầu chương {i}/{total_batch}: {title} (Raw: {raw_index} -> TTV: {final_upload_index}) ---", flush=True)

                MAX_SCRAPER_RETRIES = 3
                chinese_text = None
                for retry in range(MAX_SCRAPER_RETRIES):
                    check_stop(stop_event)
                    print(f"Đang cào nội dung từ: {url}" + (f" (Lần thử {retry + 1}/{MAX_SCRAPER_RETRIES})" if retry > 0 else ""), flush=True)
                    chinese_text = scraper.get_chapter_content(url)
                    if chinese_text and chinese_text.strip(): break
                    if retry < MAX_SCRAPER_RETRIES - 1:
                        wait_time = (retry + 1) * 5
                        print(f"Không cào được nội dung. Đợi {wait_time}s...", flush=True)
                        smart_sleep(wait_time, stop_event)
                
                if not chinese_text or not chinese_text.strip():
                    # Lỗi này sẽ bị bắt bởi khối except bên dưới
                    raise Exception(f"Lỗi: Không cào được nội dung sau {MAX_SCRAPER_RETRIES} lần thử.")

                text_to_translate = f"{title}\n\n{chinese_text}"
                check_stop(stop_event)
                print("Đã có nội dung. Bắt đầu dịch...", flush=True)
                
                full_translated_output = translator.translate_chapter(
                    text_to_translate, ttv_id=ttv_story_id, stop_event=stop_event
                )
                check_stop(stop_event)
                print("Dịch xong.", flush=True)

                # === LOGIC TÁCH TIÊU ĐỀ (ĐÃ SỬA) ===
                try:
                    parts = full_translated_output.strip().split('\n', 1)
                    raw_title_line = parts[0].strip()
                    translated_title = "Vô Đề"
                    vietnamese_text = ""
                    match = CHAPTER_TITLE_REGEX.match(raw_title_line)
                    if match:
                        cleaned_title = match.group(1).strip()
                        if cleaned_title: translated_title = cleaned_title
                        if len(parts) > 1: vietnamese_text = parts[1].strip()
                    elif raw_title_line.lower() == "vô đề":
                        if len(parts) > 1: vietnamese_text = parts[1].strip()
                    elif raw_title_line.lower().startswith("chương "):
                        if len(parts) > 1: vietnamese_text = parts[1].strip()
                    else:
                        # [SỬA TẠI ĐÂY] Ném lỗi để báo cáo và Next chương
                        print(f"Cảnh báo: Format tiêu đề lạ -> Gửi báo cáo.", file=sys.stderr, flush=True)
                        raise Exception(f"Lỗi Format tiêu đề lạ: '{raw_title_line[:50]}...'")
                        
                    print(f"Đã tách tiêu đề dịch: {translated_title}")
                except Exception as e:
                    # Ném tiếp lỗi ra ngoài để vòng lặp chính xử lý
                    raise e
                
                if not vietnamese_text or not vietnamese_text.strip():
                    raise Exception("Lỗi: Nội dung dịch (vietnamese_text) rỗng.")

                check_stop(stop_event)

                success = uploader.upload_chapter(
                    story_id=ttv_story_id,
                    chapter_number=final_upload_index,
                    title=translated_title,
                    content=vietnamese_text
                )

                if success:
                    print(f"Đã upload thành công chương {final_upload_index} lên TTV.", flush=True)
                    progress_manager.update_progress(book_id, chapter_info, book_url)
                    print(f"Đã cập nhật tiến độ.", flush=True)
                    print(f"[PROGRESS_CURRENT:{i}]", flush=True)
                else:
                    raise Exception("Lỗi: Upload lên TTV thất bại (Check API).")

            # --- KẾT THÚC INNER TRY ---
            
            except StopJobException as se:
                raise se

            except Exception as e_inner:
                err_str = str(e_inner)
                
                # === [CHỐT CHẶN LỖI CHÍ MẠNG] ===
                # Logic: DỪNG NGAY nếu là lỗi Hết Key / Lock > 3h / Scraper chết
                # KHÔNG CÓ "FATAL" trong list này
                is_fatal_key = "thử tất cả keys" in err_str or "lock >= 3 giờ" in err_str
                is_fatal_scraper = "Không cào được nội dung" in err_str
                
                if is_fatal_key or is_fatal_scraper:
                    print(f"💀 PHÁT HIỆN LỖI CHÍ MẠNG (DỪNG THREAD): {err_str}", file=sys.stderr)
                    failed_chapters.append({
                        "chapter": final_upload_index, 
                        "url": chapter_info.get('url', 'Unknown'),
                        "reason": f"[STOPPED] {err_str}"
                    })
                    raise e_inner # Dừng ngay lập tức

                print(f"❌ GẶP LỖI TẠI CHƯƠNG {i} (TTV {final_upload_index}): {err_str}", file=sys.stderr)
                
                # Lỗi thường (Dịch rỗng, Safety, Tiêu đề lạ...) -> Ghi sổ và chạy tiếp
                failed_chapters.append({
                    "chapter": final_upload_index, 
                    "url": chapter_info.get('url', 'Unknown'),
                    "reason": err_str
                })
                
                print(f"⚠️ Đã ghi nhận lỗi. Đang chuyển sang chương tiếp theo...", flush=True)
                continue

    # === XỬ LÝ EXCEPTION DỪNG JOB VÀ LỖI CHÍ MẠNG TOÀN CỤC ===
    except StopJobException as e:
        print(f"\n🛑 [STOP] Đã dừng job: {e}", flush=True)

    except Exception as e:
        critical_error_msg = str(e)
        
        if "STOP_SIGNAL_RECEIVED" in critical_error_msg:
            print(f"\n🛑 [STOP] Đã dừng job (từ Translator).", flush=True)
            critical_error_msg = None 
        else:
            print(f"🔥 Lỗi không mong muốn làm dừng thread: {e}", file=sys.stderr)
            traceback.print_exc()

    finally:
        # Gửi báo cáo Telegram
        if failed_chapters or critical_error_msg:
            print(">> Đang chuẩn bị gửi báo cáo lỗi về Telegram...", flush=True)
            send_batch_error_report(ttv_story_id, failed_chapters, critical_error_msg)
        else:
            print("✨ Job kết thúc hoàn hảo, không có lỗi nào!", flush=True)

        try:
            if shutdown_requested:
                print("✅ Đã lưu tiến độ.", flush=True)
        except Exception as e:
            print(f"Cảnh báo: Không thể lưu tiến độ cuối cùng: {e}", file=sys.stderr, flush=True)
    
    if shutdown_requested:
        print(f"\n--- ĐÃ DỪNG THEO YÊU CẦU CHO TRUYỆN {book_id} ---", flush=True)
        print(f"Đã xử lý {i}/{total_batch} chương.", flush=True)
    else:
        print(f"\n--- HOÀN TẤT BATCH HOẶC ĐÃ DỪNG CHO TRUYỆN {book_id} ---", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("story_id", type=str)
    args = parser.parse_args()

    book_config, base_dir = get_book_config_by_id(args.story_id)
    if not book_config:
        print(f"LỖI: Không tìm thấy config ID {args.story_id}", file=sys.stderr)
        sys.exit(1)

    book_id = "book_" + args.story_id
    base_output_directory = os.path.join(base_dir, "progress")
    book_output_dir = os.path.join(base_output_directory, book_id)
    os.makedirs(book_output_dir, exist_ok=True)

    log_file_path = os.path.join(book_output_dir, 'book.log')

    logger_instance = None
    try:
        logger_instance = FileLogger(log_file_path)
        sys.stdout = logger_instance
        sys.stderr = logger_instance

        print(f"[MAIN] Bắt đầu chạy cho story_id: {args.story_id}", flush=True)
        g_dict_manager = DictionaryManager()
        g_key_manager = ApiKeyManager()
        g_rate_limiter = KeyRateLimiter(rpm_limit=GEMINI_RPM_LIMIT, tpm_limit=GEMINI_TPM_LIMIT) 
        g_scraper = Scraper()
        g_uploader = TangThuvienClient()
        print(f"[MAIN] Dịch vụ đã sẵn sàng.", flush=True)

        base_output_directory = os.path.join(base_dir, "progress")

        run_full_translation_process(
            dict_manager=g_dict_manager,
            api_key_manager=g_key_manager,
            rate_limiter=g_rate_limiter,
            scraper=g_scraper,
            uploader=g_uploader,
            book_url=book_config['book_url'],
            base_output_dir=base_output_directory,
            ttv_story_id=book_config['ttv_story_id'],
            chapter_limit=book_config.get('chapter_limit', None),
            chapter_offset=book_config.get('chapter_offset', 0),
            stop_event=None 
        )

    except Exception as e:
        print(f"\n[MAIN] LỖI NGHIÊM TRỌNG: {e}", file=sys.stderr, flush=True)
        traceback.print_exc(file=sys.stderr)
        sys.exit(1)
    finally:
        if logger_instance: logger_instance.close()