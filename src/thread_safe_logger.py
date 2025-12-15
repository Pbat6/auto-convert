# src/thread_safe_logger.py
import sys
import threading


class ThreadSafeLogger:
    """
    Một class 'magic' để redirect sys.stdout.
    Nó sử dụng 'threading.local()' để biết thread nào đang gọi 'print()'
    và chuyển hướng 'message' (thông báo) đến đúng logger của thread đó.
    """

    def __init__(self, main_stdout):
        self.thread_local = threading.local()
        self.main_stdout = main_stdout  # Terminal gốc
        self.lock = threading.Lock()
        # {thread_id: [logger1, logger2]}
        self.thread_registry = {}

    def register_loggers_for_this_thread(self, loggers_list):
        """
        Đăng ký một (hoặc nhiều) logger cho thread HIỆN TẠI.
        """
        thread_id = threading.get_ident()
        # Dùng 'thread_local' (rất nhanh) để lưu logger
        self.thread_local.loggers = loggers_list
        # Dùng 'registry' (chậm hơn, cần lock) để 'quản lý' (manage)
        with self.lock:
            self.thread_registry[thread_id] = loggers_list

    def unregister_loggers_for_this_thread(self):
        """
        Xóa logger cho thread HIỆN TẠI khi nó kết thúc.
        """
        thread_id = threading.get_ident()
        if hasattr(self.thread_local, 'loggers'):
            del self.thread_local.loggers

        with self.lock:
            if thread_id in self.thread_registry:
                del self.thread_registry[thread_id]

    def write(self, message):
        """
        Đây là hàm được 'print()' gọi.
        """
        # 1. Kiểm tra 'thread_local' (nhanh)
        loggers = getattr(self.thread_local, 'loggers', None)

        if loggers:
            # 2. Nếu là thread đã đăng ký (ví dụ: Thread-39174)
            # Ghi vào logger của thread đó (ví dụ: file log 39174)
            for logger in loggers:
                logger.write(message)
        else:
            # 3. Nếu là thread CHƯA đăng ký (ví dụ: thread chính của Flask)
            # Ghi ra terminal gốc
            self.main_stdout.write(message)

    def flush(self):
        """
        Hàm này được 'print(..., flush=True)' gọi.
        """
        loggers = getattr(self.thread_local, 'loggers', None)
        if loggers:
            for logger in loggers:
                logger.flush()
        else:
            self.main_stdout.flush()

    def __getattr__(self, name):
        """
Installs (Cài đặt) 'fallback' (phương án dự phòng) cho các 'thuộc tính' (attribute) khác (ví dụ: 'isatty')"""
        return getattr(self.main_stdout, name)