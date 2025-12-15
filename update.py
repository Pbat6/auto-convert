import requests
from requests.exceptions import RequestException
from requests import Session
import logging
from bs4 import BeautifulSoup
from src.config import TTV_COOKIES
import argparse
import sys

# --- 1. CẤU HÌNH CƠ BẢN ---
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

TARGET_URL_POST = "https://tangthuvien.net/cap-nhat-chuong"

BROWSER_HEADERS = {
    "Accept-Language": "en-US,en;q=0.9",
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
}

# SESSION_COOKIES sẽ được tải từ src.config.TTV_COOKIES
try:
    SESSION_COOKIES = TTV_COOKIES
except ImportError:
    logging.error("LỖI: Không thể import TTV_COOKIES từ src.config.")
    logging.error("Hãy chắc chắn file src/config.py tồn tại và có biến TTV_COOKIES.")
    sys.exit(1)
except AttributeError:
    logging.error("LỖI: Biến TTV_COOKIES không được tìm thấy trong src.config.py.")
    sys.exit(1)


# --- CÁC HÀM XỬ LÝ ---

def fetch_chapter_list(session: Session, list_url: str) -> str | None:
    """Lấy HTML của trang danh sách chương."""
    logging.info(f"Đang lấy danh sách chương từ {list_url}...")
    try:
        session.headers.update({'Referer': 'https://tangthuvien.net/'})
        response = session.get(list_url)
        response.raise_for_status()
        logging.info("Lấy danh sách chương thành công.")
        return response.text
    except RequestException as e:
        logging.error(f"Lỗi khi lấy danh sách chương: {e}")
        return None


def build_full_edit_map(html_content: str) -> dict[str, str]:
    """Quét HTML một lần để xây dựng map [Số chương] -> [Link sửa]."""
    logging.info("Bắt đầu xây dựng map tra cứu link 'Sửa'...")
    soup = BeautifulSoup(html_content, 'html.parser')
    all_blocks = soup.find_all('div', class_='story-user')
    if not all_blocks:
        logging.warning("Không tìm thấy block 'story-user' nào. HTML đã thay đổi?")
        return {}
    chapter_map = {}
    for block in all_blocks:
        num_tag = block.find('div', class_='col-xs-1')
        edit_link_tag = block.find('a', string='Sửa')
        if num_tag and num_tag.h5 and edit_link_tag and edit_link_tag.has_attr('href'):
            chapter_number = num_tag.h5.get_text(strip=True)
            edit_url = edit_link_tag['href']
            if chapter_number and edit_url:
                chapter_map[chapter_number] = edit_url
    logging.info(f"Đã xây dựng map link 'Sửa' thành công. Tìm thấy {len(chapter_map)} chương.")
    return chapter_map


# MỚI: Hàm xây dựng map link Xóa
def build_full_delete_map(html_content: str) -> dict[str, str]:
    """Quét HTML một lần để xây dựng map [Số chương] -> [Link xóa]."""
    logging.info("Bắt đầu xây dựng map tra cứu link 'Xóa'...")
    soup = BeautifulSoup(html_content, 'html.parser')
    all_blocks = soup.find_all('div', class_='story-user')
    if not all_blocks:
        logging.warning("Không tìm thấy block 'story-user' nào. HTML đã thay đổi?")
        return {}
    chapter_map = {}
    for block in all_blocks:
        num_tag = block.find('div', class_='col-xs-1')
        # Tìm link 'Xóa'
        delete_link_tag = block.find('a', string='Xóa')
        if num_tag and num_tag.h5 and delete_link_tag and delete_link_tag.has_attr('href'):
            chapter_number = num_tag.h5.get_text(strip=True)
            delete_url = delete_link_tag['href']
            if chapter_number and delete_url:
                chapter_map[chapter_number] = delete_url
    logging.info(f"Đã xây dựng map link 'Xóa' thành công. Tìm thấy {len(chapter_map)} chương.")
    return chapter_map


def scrape_chapter_titles(html_content: str) -> dict:
    """Cào (scrape) HTML để lấy map [Số chương] -> [Tiêu đề hiện tại]."""
    logging.info("Bắt đầu cào (scrape) tiêu đề...")
    soup = BeautifulSoup(html_content, 'html.parser')
    all_blocks = soup.find_all('div', class_='story-user')
    title_map = {}

    for block in all_blocks:
        num_tag = block.find('div', class_='col-xs-1')
        title_tag = block.find('div', class_='col-xs-5')

        # Đảm bảo cả hai đều tồn tại trước khi tìm con
        if (num_tag and num_tag.h5 and
                title_tag and title_tag.h5 and title_tag.h5.a):

            chapter_number = num_tag.h5.get_text(strip=True)
            title = title_tag.h5.a.get_text(strip=True)

            if chapter_number and chapter_number.isdigit():
                title_map[int(chapter_number)] = title  # Lưu là số để sort

    logging.info(f"Cào (scrape) tiêu đề thành công. Tìm thấy {len(title_map)} chương.")
    # Sort map theo số chương (key)
    sorted_map = dict(sorted(title_map.items()))
    return sorted_map


def fetch_edit_page_content(session: Session, edit_url: str, list_url: str) -> str | None:
    """Sử dụng Session để GET nội dung của trang 'Sửa'."""
    logging.info(f"Đang lấy nội dung trang 'Sửa' từ {edit_url}...")
    try:
        session.headers.update({'Referer': list_url})
        response = session.get(edit_url)
        response.raise_for_status()
        logging.info("Lấy nội dung trang 'Sửa' thành công.")
        return response.text
    except RequestException as e:
        logging.error(f"Lỗi khi lấy trang 'Sửa' ({edit_url}): {e}")
        return None


def parse_and_build_payload(edit_page_soup: BeautifulSoup,
                            new_title: str,
                            new_content: str) -> dict:
    """Cào (scrape) TOÀN BỘ form từ trang 'Sửa' và ghi đè dữ liệu mới."""
    payload = {}

    # 1. Cào (scrape) tất cả <input>
    inputs = edit_page_soup.find_all('input')
    for input_tag in inputs:
        name = input_tag.get('name')
        value = input_tag.get('value')
        if name:
            payload[name] = value if value is not None else ''

    # 2. Cào (scrape) tất cả <textarea> (bao gồm 'introduce' VÀ 'adv')
    textareas = edit_page_soup.find_all('textarea')
    for textarea_tag in textareas:
        name = textarea_tag.get('name')
        if name:
            payload[name] = textarea_tag.get_text()  # Lấy nội dung gốc

    # 3. Ghi đè bằng dữ liệu mới
    payload['chap_name'] = new_title
    payload['introduce'] = new_content  # new_content đã được gán bằng old_content ở ngoài

    # 4. Xóa nút 'btn-back' nếu có
    payload.pop('btn-back', None)

    logging.info(f"Đã xây dựng payload (Đầy đủ). Token: {payload.get('_token', 'LỖI')}...")
    return payload


def post_updated_chapter(session: Session,
                         post_url: str,
                         edit_page_url: str,
                         payload: dict) -> bool:
    """Gửi (POST) payload đã sửa đổi lên server."""
    try:
        files_payload = {}
        for key, value in payload.items():
            files_payload[key] = (None, str(value) if value is not None else '')

        if 'Content-Type' in session.headers:
            del session.headers['Content-Type']

        session.headers.update({'Referer': edit_page_url})
        logging.info(f"Đang POST đến {post_url} (dùng files= để ép multipart)...")

        response = session.post(post_url, files=files_payload)
        response.raise_for_status()

        if response.history and response.url != post_url:
            if "danh-sach-chuong" in response.url:
                logging.info(f"POST thành công! Đã chuyển hướng đến: {response.url}")
                return True

        # Nếu không chuyển hướng thành công
        logging.warning(f"POST không chuyển hướng (hoặc lỗi). Server trả về: {response.url}")
        logging.warning("Response Text (kiểm tra thông báo lỗi):")
        logging.warning(response.text[:500])
        return False

    except RequestException as e:
        logging.error(f"Lỗi khi POST: {e}")
        return False


# MỚI: Hàm gửi yêu cầu Xóa
def send_delete_request(session: Session, delete_url: str, list_url: str) -> bool:
    """Gửi (GET) yêu cầu xóa chương."""
    logging.info(f"Đang gửi yêu cầu XÓA đến {delete_url}...")
    try:
        session.headers.update({'Referer': list_url})
        response = session.get(delete_url)
        response.raise_for_status()

        # Kiểm tra xem có chuyển hướng về trang danh sách không
        if (response.history and "danh-sach-chuong" in response.url) or \
                ("danh-sach-chuong" in response.url):
            logging.info("XÓA thành công! Đã chuyển hướng về danh sách.")
            return True

        logging.warning(f"Xóa không thành công (không chuyển hướng). URL cuối: {response.url}")
        return False
    except RequestException as e:
        logging.error(f"Lỗi khi gửi yêu cầu XÓA: {e}")
        return False


if __name__ == "__main__":

    parser = argparse.ArgumentParser(description="Công cụ cập nhật/xuất tiêu đề chương TTV")

    parser.add_argument("story_id",
                        help="ID của truyện (ví dụ: 39091)")

    # MỚI: Thêm argument --delete-all
    parser.add_argument("--delete-all",
                        action="store_true",
                        help="Chế độ XÓA: Xóa TẤT CẢ các chương của truyện. (CẦN XÁC NHẬN)")

    parser.add_argument("--export",
                        type=str,
                        metavar="FILE_OUT",
                        help="Chế độ XUẤT: Cào (scrape) toàn bộ tiêu đề và lưu vào FILE_OUT")

    parser.add_argument("--file",
                        type=str,
                        metavar="FILE_IN",
                        help="Chế độ CẬP NHẬT: Đọc danh sách chương từ FILE_IN (định dạng: SỐ:TIÊU ĐỀ)")

    parser.add_argument("-s", "--start", type=int, help="Chương bắt đầu (dùng với -t, -e)")
    parser.add_argument("-e", "--end", type=int, help="Chương kết thúc (dùng với -s, -t)")
    parser.add_argument("-t", "--title", type=str, help="Tiêu đề MỚI (dùng với -s)")

    args = parser.parse_args()

    # === BƯỚC 2: KIỂM TRA CHẾ ĐỘ VÀ CHẠY ===

    STORY_ID = args.story_id
    TARGET_URL_LIST = f"https://tangthuvien.net/danh-sach-chuong/story/{STORY_ID}"

    with requests.Session() as main_session:
        main_session.headers.update(BROWSER_HEADERS)
        main_session.cookies.update(SESSION_COOKIES)

        # Lấy HTML trang danh sách (cần cho cả 2 chế độ)
        logging.info(f"Đang tải trang danh sách truyện {STORY_ID}...")
        html_content = fetch_chapter_list(main_session, TARGET_URL_LIST)
        if not html_content:
            exit(f"Không thể lấy danh sách chương của truyện {STORY_ID}. Kiểm tra lại Cookies/ID.")

        # MỚI: CHẾ ĐỘ --delete-all (Ưu tiên chạy trước)
        if args.delete_all:
            print("=" * 40)
            print(f"!!! CẢNH BÁO NGUY HIỂM !!!")
            print(f"Bạn đã chọn chế độ XÓA TẤT CẢ các chương của truyện ID: {STORY_ID}")
            print("Đây là hành động KHÔNG THỂ HỒI PHỤC.")
            print("=" * 40)
            confirm = input("Gõ 'delete' để xác nhận: ")

            if confirm != "delete":
                print("Hủy bỏ. Không có gì bị xóa.")
                sys.exit(0)

            print("Đã xác nhận. Bắt đầu quá trình xóa...")

            # Build map tra cứu link XÓA
            delete_map = build_full_delete_map(html_content)
            if not delete_map:
                print("Không tìm thấy chương nào để xóa. HTML trang đã thay đổi hoặc truyện không có chương?")
                sys.exit(0)

            total_chapters = len(delete_map)
            print(f"Tìm thấy {total_chapters} chương để xóa.")

            success_count = 0
            fail_count = 0

            # Lấy danh sách các mục để lặp qua, tránh lỗi "dictionary changed size"
            chapters_to_delete = list(delete_map.items())

            # Chúng ta xóa từ MỚI NHẤT -> CŨ NHẤT (thường an toàn hơn)
            # Hoặc CŨ NHẤT -> MỚI NHẤT.
            # Giả sử link là ổn định, ta cứ lặp qua list đã build

            for i, (chapter_num, delete_link) in enumerate(chapters_to_delete):
                print(f"\n--- Đang xóa chương: {chapter_num} ({i + 1}/{total_chapters}) ---")

                success = send_delete_request(main_session, delete_link, TARGET_URL_LIST)

                if success:
                    print(f"✅ XÓA THÀNH CÔNG CHƯƠNG {chapter_num}!")
                    success_count += 1
                else:
                    print(f"❌ XÓA THẤT BẠI CHO CHƯƠNG {chapter_num}!")
                    fail_count += 1

            print("\n--- HOÀN TẤT XÓA ---")
            print(f"Thành công: {success_count}")
            print(f"Thất bại:   {fail_count}")
            sys.exit(0)  # Kết thúc script sau khi xóa


        # --- CHẾ ĐỘ 1: --export (XUẤT FILE) ---
        elif args.export:
            print(f"Chế độ XUẤT: Đang cào (scrape) tiêu đề truyện {STORY_ID}...")
            title_map = scrape_chapter_titles(html_content)

            output_file = args.export
            try:
                with open(output_file, 'w', encoding='utf-8') as f:
                    f.write(f"# File tiêu đề cho truyện {STORY_ID}\n")
                    f.write(f"# Được tạo bởi update.py\n")
                    f.write(f"# Định dạng: [SỐ CHƯƠNG]:[TIÊU ĐỀ]\n")
                    for chap_num, title in title_map.items():
                        f.write(f"{chap_num}:{title}\n")
                print(f"✅ Đã xuất thành công {len(title_map)} tiêu đề vào file: {output_file}")
            except Exception as e:
                logging.error(f"LỖI: Không thể ghi file {output_file}: {e}")
            sys.exit(0)  # Kết thúc script sau khi xuất

        # --- CHẾ ĐỘ 2: --file (CẬP NHẬT TỪ FILE) ---
        elif args.file:
            tasks = {}  # tasks[chapter_num_str] = "Tiêu đề mới"
            print(f"Chế độ CẬP NHẬT (File): Đang đọc từ {args.file}")
            try:
                with open(args.file, 'r', encoding='utf-8') as f:
                    for i, line in enumerate(f):
                        line = line.strip()
                        if not line or line.startswith('#'): continue  # Bỏ qua dòng trống/comment
                        parts = line.split(':', 1)  # Tách ở dấu : đầu tiên
                        if len(parts) == 2:
                            chap_num = parts[0].strip()
                            title = parts[1].strip()
                            if chap_num.isdigit():
                                tasks[chap_num] = title
                            else:
                                logging.warning(f"  [LỖI DÒNG {i + 1}] Số chương không hợp lệ: {line}")
                        else:
                            logging.warning(f"  [LỖI DÒNG {i + 1}] Bỏ qua dòng sai định dạng (thiếu dấu :): {line}")
            except FileNotFoundError:
                logging.error(f"LỖI: Không tìm thấy file: {args.file}");
                sys.exit(1)

            if not tasks:
                logging.error("LỖI: File rỗng hoặc sai định dạng. Không có gì để làm.");
                sys.exit(1)

        # --- CHẾ ĐỘ 3: --start (CẬP NHẬT NHANH) ---
        elif args.start and args.title:
            tasks = {}
            print(f"Chế độ CẬP NHẬT (Range): Áp dụng 1 tiêu đề cho dải chương")
            RANGE_START = args.start
            RANGE_END = args.end if args.end else args.start  # Nếu rỗng thì end = start
            for i in range(RANGE_START, RANGE_END + 1):
                tasks[str(i)] = args.title

        # --- LỖI: KHÔNG CHỌN CHẾ ĐỘ ---
        else:
            parser.print_help()
            logging.error("\nLỖI: Bạn phải cung cấp ID truyện VÀ một trong các chế độ:")
            # MỚI: Cập nhật thông báo lỗi
            logging.error("  1. --delete-all (CẨN THẬN!)")
            logging.error("  2. --export <tên_file_để_lưu>")
            logging.error("  3. --file <tên_file_để_đọc>")
            logging.error("  4. --start <số> --title <tên>")
            sys.exit(1)

        # CHẠY LOGIC CẬP NHẬT (Nếu không ở chế độ export hoặc delete) ===

        print("=" * 40)
        print(f"  BẮT ĐẦU SỬA TRUYỆN ID: {STORY_ID}")
        print(f"  Sẽ cập nhật {len(tasks)} chương:")
        # In ra 5 task đầu tiên để xác nhận
        for i, (chap, title) in enumerate(tasks.items()):
            if i < 5:
                print(f"    - Chương {chap:<5} -> {title[:50]}...")  # Cắt ngắn tiêu đề
            elif i == 5:
                print(f"    ... và {len(tasks) - 5} chương nữa.")
                break
        print("=" * 40)

        # Build map tra cứu link (chỉ build 1 lần)
        master_map = build_full_edit_map(html_content)
        if not master_map:
            exit("Không thể xây dựng map link sửa. HTML trang đã thay đổi?")

        print("\n--- BẮT ĐẦU QUÁ TRÌNH CẬP NHẬT ---")
        success_count = 0
        fail_count = 0

        for chapter_num, new_title in tasks.items():
            logging.info(f"--- Đang xử lý chương: {chapter_num} ---")

            # Tra cứu link sửa từ map
            edit_link = master_map.get(chapter_num)

            if not edit_link:
                logging.warning(f"Bỏ qua chương {chapter_num} (không tìm thấy link trong map).")
                fail_count += 1
                continue

            # 4. Lấy nội dung trang "Sửa"
            edit_page_html = fetch_edit_page_content(main_session, edit_link, TARGET_URL_LIST)
            if not edit_page_html:
                logging.error(f"Bỏ qua chương {chapter_num} (không lấy được trang sửa).")
                fail_count += 1
                continue

            edit_page_soup = BeautifulSoup(edit_page_html, 'html.parser')

            # 5. Lấy nội dung cũ
            old_content_tag = edit_page_soup.find('textarea', {'name': 'introduce'})
            if not old_content_tag:
                logging.error(f"Bỏ qua chương {chapter_num} (không tìm thấy textarea 'introduce').")
                fail_count += 1
                continue

            old_content = old_content_tag.get_text()
            new_content = old_content  # Giữ nguyên nội dung

            # 7. Xây dựng payload
            payload = parse_and_build_payload(edit_page_soup, new_title, new_content)

            # 8. Gửi POST
            success = post_updated_chapter(main_session,
                                           TARGET_URL_POST,
                                           edit_link,
                                           payload)
            if success:
                print(f"✅ CẬP NHẬT THÀNH CÔNG CHƯƠNG {chapter_num}!")
                success_count += 1
            else:
                print(f"❌ CẬP NHẬT THẤT BẠI CHO CHƯƠNG {chapter_num}!")
                fail_count += 1

        print("\n--- HOÀN TẤT ---")
        print(f"Thành công: {success_count}")
        print(f"Thất bại:   {fail_count}")