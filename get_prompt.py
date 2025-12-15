import sys
import os
import textwrap  # MỚI: Import để xử lý thụt đầu dòng
import pyperclip  # MỚI: Import thư viện clipboard

try:
    from src.dictionary_manager import DictionaryManager
    print("Đã import: .dictionary_manager", file=sys.stderr, flush=True)
except ImportError:
    try:
        from dictionary_manager import DictionaryManager
        print("Đã import: dictionary_manager (fallback)", file=sys.stderr, flush=True)
    except ImportError:
        print("LỖI: Không thể tìm thấy 'dictionary_manager'.", file=sys.stderr, flush=True)
        print("Hãy đảm bảo file dictionary_manager.py nằm cùng cấp hoặc chạy từ thư mục gốc.", file=sys.stderr, flush=True)
        sys.exit(1)


def build_prompt(text_chunk: str, glossary: dict) -> str:
    """
    Xây dựng prompt hoàn chỉnh dựa trên văn bản và glossary.
    Sử dụng cấu trúc XML và textwrap.
    """
    if not glossary:
        glossary_section = "<glossary>\nKhông có glossary. Dịch tự nhiên.\n</glossary>"
    else:
        # Gom vào thẻ XML
        items = [f'{k}="{v}"' for k, v in glossary.items()]
        glossary_content = "\n".join(items)
        glossary_section = (
            "<glossary>\n"
            "Các thuật ngữ dưới đây BẮT BUỘC phải dùng đúng định nghĩa:\n"
            f"{glossary_content}\n"
            "</glossary>"
        )

    # Sử dụng textwrap.dedent để loại bỏ khoảng trắng thừa ở đầu dòng code
    return textwrap.dedent(f"""
        Bạn là một dịch giả văn học mạng Trung-Việt chuyên nghiệp (thể loại Tiên hiệp/Đô thị/Huyền huyễn/...).
        Nhiệm vụ của bạn là dịch đoạn văn bản trong thẻ <source_text> sang tiếng Việt.

        {glossary_section}

        === QUY TẮC DỊCH THUẬT (BẮT BUỘC) ===
        1. [QUAN TRỌNG] Đảm bảo 100% không còn sót chữ Hán/ký tự Trung Quốc trong kết quả.
        2. Hán Việt hóa các Danh từ riêng (Tên người, địa danh, chiêu thức, tông môn) trừ khi Glossary quy định khác.
        3. Chuyển đổi dấu câu:
        - 「...」 hoặc 『...』 -> chuyển thành dấu ngoặc kép "...".
        - Bỏ các dấu câu lạ của Trung Quốc, dùng chuẩn văn phạm tiếng Việt.
        4. Văn phong: Trôi chảy, thuần Việt, phù hợp bối cảnh truyện, không word-by-word (convert).
        5. Không tự ý cắt bỏ nội dung hay thêm thắt tình tiết.

        === ĐỊNH DẠNG ĐẦU RA ===
        Dòng 1: Tiêu đề (Format: "Chương [số]: [tên chương]"). Nếu không có số chương, ghi "Chương: Vô Đề".
        Dòng 2 trở đi: Nội dung bản dịch.

        === VĂN BẢN GỐC ===
        <source_text>
        {text_chunk}
        </source_text>

        Hãy bắt đầu dịch ngay bên dưới. Chỉ trả về kết quả dịch, không bao gồm thẻ XML hay lời dẫn.
    """).strip()


def find_contextual_glossary(text: str, sorted_term_keys: list, full_term_map: dict) -> dict:
    """
    Tìm các thuật ngữ trong từ điển có mặt trong đoạn text.
    """
    # In thông báo debug ra stderr để không làm ảnh hưởng stdout
    print("Đang phân tích thuật ngữ theo ngữ cảnh...", file=sys.stderr, flush=True)
    context_glossary = {}
    for key in sorted_term_keys:
        if key in text:
            context_glossary[key] = full_term_map[key]
    return context_glossary


def main():
    """
    Hàm chính: Đọc stdin, build prompt, in ra stdout.
    """
    print("--- get_prompt.py: Bắt đầu ---", file=sys.stderr, flush=True)
    
    try:
        # 1. Khởi tạo DictionaryManager
        print("Đang tải DictionaryManager...", file=sys.stderr, flush=True)
        dictionary_manager = DictionaryManager()
        full_term_map = dictionary_manager.get_term_map()
        sorted_term_keys = dictionary_manager.get_sorted_term_keys()
        print(f"Đã tải {len(full_term_map)} thuật ngữ.", file=sys.stderr, flush=True)

        # 2. Đọc văn bản từ stdin
        print("Đang đọc văn bản từ stdin (chờ input)...", file=sys.stderr, flush=True)
        text_to_translate = sys.stdin.read()

        if not text_to_translate.strip():
            print("Lỗi: Không nhận được văn bản từ stdin.", file=sys.stderr, flush=True)
            sys.exit(1)
        
        print(f"Đã nhận {len(text_to_translate)} ký tự.", file=sys.stderr, flush=True)

        # 3. Tìm glossary theo ngữ cảnh
        context_glossary = find_contextual_glossary(
            text_to_translate,
            sorted_term_keys,
            full_term_map
        )
        print(f"Đã tìm thấy {len(context_glossary)} thuật ngữ liên quan.", file=sys.stderr, flush=True)

        # 4. Xây dựng prompt
        print("Đang xây dựng prompt...", file=sys.stderr, flush=True)
        prompt = build_prompt(text_to_translate, context_glossary)

        # 5. MỚI: Sao chép vào clipboard
        try:
            pyperclip.copy(prompt)
            print("--- Đã sao chép prompt vào clipboard! ---", file=sys.stderr, flush=True)
        except Exception as e:
            print(f"--- Cảnh báo: Không thể sao chép vào clipboard: {e} ---", file=sys.stderr, flush=True)

        # 6. In prompt ra stdout
        print(prompt)
        
        print("--- get_prompt.py: Hoàn thành ---", file=sys.stderr, flush=True)

    except Exception as e:
        print(f"\nLỗi nghiêm trọng trong get_prompt.py: {e}", file=sys.stderr, flush=True)
        import traceback
        traceback.print_exc(file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()