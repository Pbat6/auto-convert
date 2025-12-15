# src/logger.py
import sys
from datetime import datetime
import threading  # <<< THÊM VÀO (để dùng Lock)


class FileLogger:
    """
    Một class "Tee" (ống chia) đơn giản để ghi log ra cả terminal và file.
    Nó sẽ bắt cả sys.stdout và sys.stderr.
    (ĐÃ SỬA LỖI ĐỆ QUY)
    """

    def __init__(self, log_file_path, main_terminal=None):

        # 1. Nếu không cung cấp, tự lấy sys.__stdout__ (GỐC)
        if main_terminal:
            self.terminal = main_terminal
        else:
            print("Cảnh báo Logger: Không nhận được main_terminal, dùng sys.__stdout__.")
            self.terminal = sys.__stdout__  # Terminal GỐC

        self.log_file = open(log_file_path, 'a', encoding='utf-8')
        self.log_path = log_file_path
        self.is_closed = False

        # === THÊM LOCK (Như patch cũ) ===
        self.lock = threading.Lock()
        self._write_header()

    def _write_header(self):
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        header = f"\n[{timestamp}] --- BẮT ĐẦU PHIÊN LOGGING MỚI ---\n"
        try:
            self.log_file.write(header)
            self.log_file.flush()
        except Exception as e:
            # Ghi lỗi ra terminal GỐC
            self.terminal.write(f"FATAL LOGGER ERROR: {e}\n")

    def write(self, message):
        with self.lock:  # <<< SỬ DỤNG LOCK
            if self.is_closed:
                return

            # 1. Ghi ra terminal gốc
            try:
                # self.terminal giờ đây là original_stdout (từ G_THREAD_LOGGER)
                # Nó sẽ KHÔNG gọi lại G_THREAD_LOGGER nữa.
                self.terminal.write(message)
            except Exception:
                pass

            # 2. Ghi ra file log
            message_stripped = message.strip()
            if message_stripped:
                timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                try:
                    lines = message.splitlines()
                    for line in lines:
                        line_stripped = line.strip()
                        if line_stripped:
                            self.log_file.write(f"[{timestamp}] {line_stripped}\n")
                except Exception as e:
                    self.terminal.write(f"FATAL LOGGER ERROR: {e}\n")

    def flush(self):
        with self.lock:  # <<< SỬ DỤNG LOCK
            if not self.is_closed:
                try:
                    self.terminal.flush()
                    self.log_file.flush()
                except Exception:
                    pass

    def close(self):
        with self.lock:
            if self.is_closed:
                return

            try:
                timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                footer = f"[{timestamp}] --- KẾT THÚC PHIÊN LOGGING ---\n"

                # Ghi footer ra file
                if not self.log_file.closed:
                    self.log_file.write(footer)
                    self.log_file.close()

                # Ghi footer ra terminal GỐC
                self.terminal.write(footer)

                self.is_closed = True
            except Exception as e:
                self.terminal.write(f"Lỗi khi đóng logger: {e}\n")
            finally:
                # XÓA: Không khôi phục stdout/stderr
                # sys.stdout = self.terminal
                # sys.stderr = self.stderr_terminal
                pass

    def __del__(self):
        self.close()