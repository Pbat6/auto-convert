# src/dictionary_manager.py
import src.config as config
import time
from pathlib import Path


class DictionaryManager:
    """
    Lớp này quản lý việc tải và tra cứu các từ điển.
    Nó chỉ tải 1 lần khi khởi tạo.
    (ĐÃ TỐI ƯU: Sắp xếp (sort) key 1 lần duy nhất)
    """

    def __init__(self):
        """
        Khởi tạo và tự động tải tất cả các từ điển được định nghĩa trong config.
        """
        print("--- Bắt đầu tải các từ điển ---", flush=True)

        self.term_map = {}
        # Tải theo thứ tự ngược lại (reversed)
        # để file ưu tiên cao (ở đầu list) ghi đè lên các file ưu tiên thấp (ở cuối list).
        for file_path in reversed(config.TERM_DICTIONARY_FILES):
            if not file_path.exists():
                print(f"Cảnh báo: Không tìm thấy file từ điển: {file_path}", flush=True)
                continue

            start_time = time.time()
            count = self._load_term_dictionary(file_path)
            elapsed = time.time() - start_time
            print(f"  - Đã tải {count} terms từ {file_path.name} (mất {elapsed:.2f}s)", flush=True)

        print(f"==> Tổng số 'Term' (Key=Value) đã tải: {len(self.term_map)}", flush=True)

        # Sắp xếp 1 LẦN DUY NHẤT khi khởi tạo để các thread dùng chung
        print("Đang sắp xếp từ điển (tối ưu cho thread)...", flush=True)
        start_sort = time.time()
        self.sorted_term_keys = sorted(self.term_map.keys(), key=len, reverse=True)
        elapsed_sort = time.time() - start_sort
        print(f"Sắp xếp xong (mất {elapsed_sort:.2f}s)", flush=True)

        # Tải Từ điển Rules (LuatNhan.txt)
        print("Lưu ý: LuatNhan.txt (Rule Dictionary) đã được nhận diện nhưng chưa implement logic tải.", flush=True)
        print("--- Tải từ điển hoàn tất ---", flush=True)

    def _load_term_dictionary(self, file_path: Path) -> int:
        """
        Tải file từ điển (định dạng 'Key=Value\n') vào self.term_map.
        Ghi đè (overwrite) các key đã tồn tại (đây là lý do chúng ta tải ngược).
        """
        count = 0
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    # Bỏ qua dòng trống hoặc dòng comment (thường bắt đầu bằng #)
                    if not line or line.startswith('#'):
                        continue

                    # Tách Key=Value
                    parts = line.split('=', 1)
                    if len(parts) == 2:
                        key, value = parts[0].strip(), parts[1].strip()
                        # Đảm bảo key không rỗng và value không rỗng
                        if key and value:
                            self.term_map[key] = value
                            count += 1
                    # Bỏ qua các dòng không đúng định dạng (ví dụ: file LacViet có dòng ✚[...])
                    elif file_path.name == "LacViet.txt" and line.startswith('✚'):
                        # Logic đặc thù nếu cần xử lý LacViet, tạm thời bỏ qua
                        pass

        except Exception as e:
            print(f"Lỗi khi đọc file {file_path.name}: {e}", flush=True)
        return count

    # --- Các hàm Getter ---

    def get_term_map(self):
        """
        Trả về MỘT từ điển duy nhất đã gộp tất cả các file.
        """
        return self.term_map

    def get_sorted_term_keys(self):
        """
        Trả về danh sách keys đã được sắp xếp (từ dài đến ngắn).
        """
        return self.sorted_term_keys