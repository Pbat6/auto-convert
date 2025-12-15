import os

INPUT_FILENAME = 'VietPhrase.txt'       # Tên file gốc
OUTPUT_FILENAME = 'VietPhrase_Clean.txt' # Tên file kết quả

def remove_duplicates_absolute_path():
    # 1. Lấy đường dẫn thư mục chứa file code này
    # __file__ là đường dẫn đến file code đang chạy
    script_dir = os.path.dirname(os.path.abspath(__file__))

    # 2. Tạo đường dẫn tuyệt đối cho file đầu vào và đầu ra
    input_path = os.path.join(script_dir, INPUT_FILENAME)
    output_path = os.path.join(script_dir, OUTPUT_FILENAME)

    print(f"📂 Thư mục làm việc: {script_dir}")
    print(f"-> Đang tìm file tại: {input_path}")

    # 3. Kiểm tra file tồn tại
    if not os.path.exists(input_path):
        print(f"❌ Lỗi: Không tìm thấy file '{INPUT_FILENAME}' trong thư mục trên!")
        return
    
    unique_dict = {}
    total_lines = 0
    
    # 4. Đọc file
    try:
        with open(input_path, 'r', encoding='utf-8', errors='ignore') as f:
            for line in f:
                original_line = line.strip()
                total_lines += 1
                
                if not original_line or original_line.startswith('#') or '=' not in original_line:
                    continue

                parts = original_line.split('=', 1)
                key = parts[0].strip()
                
                if key:
                    # Ghi đè: Dòng dưới đè dòng trên
                    unique_dict[key] = original_line

    except Exception as e:
        print(f"❌ Có lỗi khi đọc file: {e}")
        return

    # 5. Thống kê
    unique_count = len(unique_dict)
    
    print(f"📊 Thống kê:")
    print(f"   - Tổng số dòng quét được: {total_lines}")
    print(f"   - Số dòng giữ lại: {unique_count}")
    print(f"   - Đã loại bỏ: {total_lines - unique_count} dòng trùng.")

    # 6. Ghi ra file mới (cùng cấp với file code)
    print(f"\n💾 Đang ghi ra file: {OUTPUT_FILENAME} ...")
    
    sorted_keys = sorted(unique_dict.keys())
    
    with open(output_path, 'w', encoding='utf-8') as out:
        for key in sorted_keys:
            out.write(unique_dict[key] + '\n')

    print(f"✅ Hoàn tất! File nằm tại: {output_path}")

if __name__ == '__main__':
    remove_duplicates_absolute_path()