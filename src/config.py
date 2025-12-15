# src/config.py
import os
from pathlib import Path
from dotenv import load_dotenv

# Lấy đường dẫn thư mục gốc của dự án (ví dụ: .../hybrid_translator/)
BASE_DIR = Path(__file__).resolve().parent.parent

# CHỈ ĐỊNH ĐƯỜNG DẪN TỚI FILE .env Ở THƯ MỤC GỐC
dotenv_path = BASE_DIR / ".env" 

# TẢI BIẾN MÔI TRƯỜNG TỪ ĐƯỜNG DẪN ĐÓ
load_dotenv(dotenv_path=dotenv_path)

# ĐỌC DANH SÁCH KEYS TỪ BIẾN MỚI
api_keys_str = os.getenv("GEMINI_API_KEYS")
# Tách chuỗi thành danh sách, loại bỏ khoảng trắng nếu có
if api_keys_str:
    GEMINI_API_KEYS = [key.strip() for key in api_keys_str.split(',') if key.strip()]
else:
    GEMINI_API_KEYS = []

# Đường dẫn đến thư mục 'data'
DATA_DIR = BASE_DIR / "data"

# Chọn model (Flash rẻ và nhanh, phù hợp cho dịch thuật)
GEMINI_MODEL_NAME = "gemini-2.5-flash" # (Giữ nguyên model bạn đã chọn)

# Rate Limiting Configuration
# Có thể override từ biến môi trường trong file .env
GEMINI_RPM_LIMIT = int(os.getenv("GEMINI_RPM_LIMIT", "9"))  # Requests per minute per key
GEMINI_TPM_LIMIT = int(os.getenv("GEMINI_TPM_LIMIT", "240000"))  # Tokens per minute per key

TTV_API_URL = os.environ.get("TTV_API_URL")
TTV_STORY_ID = os.environ.get("TTV_STORY_ID")
TTV_TOKEN = os.environ.get("TTV_TOKEN")

# Xây dựng dict cookies từ các biến môi trường
TTV_COOKIES = {
    "remember_web_59ba36addc2b2f9401580f014c7f58ea4e30989d": os.environ.get("TTV_COOKIE_REMEMBER"),
    "XSRF-TOKEN": os.environ.get("TTV_COOKIE_XSRF"),
    "laravel_session": os.environ.get("TTV_COOKIE_SESSION"),
}

# Kiểm tra xem các biến quan trọng đã được set chưa
if not all([TTV_API_URL, TTV_TOKEN,
            TTV_COOKIES["remember_web_59ba36addc2b2f9401580f014c7f58ea4e30989d"],
            TTV_COOKIES["XSRF-TOKEN"],
            TTV_COOKIES["laravel_session"]]):
    print("Cảnh báo: Một hoặc nhiều biến môi trường TTV (API, Story ID, Token, Cookies) chưa được Set trong file .env", flush=True)

# Các file này sẽ được gộp lại. File ở trên sẽ "ghi đè" file ở dưới nếu trùng key.
# => Names.txt được ưu tiên cao nhất.
TERM_DICTIONARY_FILES = [
    DATA_DIR / "Names.txt",              # Ưu tiên 1: Tên riêng
    DATA_DIR / "Pronouns.txt",           # Ưu tiên 2: Đại từ
    DATA_DIR / "VietPhrase.txt",         # Ưu tiên 3: Cụm từ thông dụng
    DATA_DIR / "LacViet.txt",            # Ưu tiên 4: Từ điển Lạc Việt
    DATA_DIR / "ChinesePhienAmWords.txt" # Ưu tiên 5: Phiên âm
]

# (Các file ignored và rules giữ nguyên)
RULE_DICTIONARY_FILES = [
    DATA_DIR / "LuatNhan.txt"
]


SAFETY_SETTINGS = {
    "HARASSMENT": "BLOCK_NONE",
    "HATE_SPEECH": "BLOCK_NONE",
    "SEXUALLY_EXPLICIT": "BLOCK_NONE",
    "DANGEROUS_CONTENT": "BLOCK_NONE",
}

# [MỚI] Cấu hình Telegram (Đọc từ .env)
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

# Kiểm tra nhanh (Optional warning)
if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
    print("Cảnh báo: Chưa cấu hình TELEGRAM trong file .env. Chức năng báo lỗi sẽ không hoạt động.", flush=True)