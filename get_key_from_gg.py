import undetected_chromedriver as uc
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.common.keys import Keys
from selenium.common.exceptions import TimeoutException
import time
import pyperclip
import random
import string

# --- Cấu hình ---
LIST_OF_EMAILS = [                    			
	"rihemaf@m.c1nd.us"	
]
YOUR_PASSWORD = "Ducngocvs123" 
ALL_KEYS_FILENAME = "all_api_keys.txt"

# --- HÀM HỖ TRỢ ---
def generate_random_string(length=4):
    return ''.join(random.choices(string.ascii_lowercase + string.digits, k=length))

# --- TẠO OPTIONS ---
options = Options()
options.add_argument("--disable-features=AccountConsistency")
options.add_argument("--no-first-run")
options.add_argument("--no-default-browser-check")

# --- KHỞI TẠO DRIVER ---
driver = uc.Chrome(options=options)

# --- CÁC MỐC WAIT (ĐÃ ĐIỀU CHỈNH) ---
SHORT_WAIT = WebDriverWait(driver, 12) # Thay cho NORMAL_WAIT cũ
LONG_WAIT = WebDriverWait(driver, 24)  # Dùng cho server xử lý lâu

try:
    driver.get("https://aistudio.google.com/app/api-keys")

    for index, email in enumerate(LIST_OF_EMAILS):
        print(f"\n--- [{index + 1}/{len(LIST_OF_EMAILS)}] XỬ LÝ: {email} ---")

        # --- XỬ LÝ ĐĂNG XUẤT ---
        if index > 0 and index % 10 == 0:
            print("=== ĐANG RESET LOGIN ===")
            try:
                logout_xpath = "//a[@aria-label='Đăng xuất' or @aria-label='Sign out']"
                SHORT_WAIT.until(EC.element_to_be_clickable((By.XPATH, logout_xpath))).click()
                time.sleep(6)
                use_other_xpath = "//div[contains(text(),'Sử dụng một tài khoản khác') or contains(text(),'Use another account')]"
                SHORT_WAIT.until(EC.element_to_be_clickable((By.XPATH, use_other_xpath))).click()
                print("-> Đã reset.")
            except Exception as e:
                print(f"Lỗi đăng xuất: {e}")
                driver.get("https://aistudio.google.com/app/api-keys")

        try:
            # --- 1. LOGIN ---
            email_input = SHORT_WAIT.until(EC.visibility_of_element_located((By.ID, "identifierId")))
            email_input.clear()
            email_input.send_keys(email + Keys.ENTER)

            password_input = SHORT_WAIT.until(EC.visibility_of_element_located((By.NAME, "Passwd")))
            time.sleep(1) 
            password_input.send_keys(YOUR_PASSWORD + Keys.ENTER)

            # --- 2. CHECK POPUP CÁC LOẠI ---
            # Lưu ý: Với SHORT_WAIT=12, nếu popup không hiện, tool sẽ đợi 12s mới bỏ qua.
            try: SHORT_WAIT.until(EC.element_to_be_clickable((By.ID, "confirm"))).click()
            except TimeoutException: pass

            try: SHORT_WAIT.until(EC.element_to_be_clickable((By.XPATH, "//a[contains(text(),'Thực hiện sau') or contains(text(),'Do this later')]"))).click()
            except TimeoutException: pass

            try:
                checkbox = SHORT_WAIT.until(EC.presence_of_element_located((By.ID, "mat-mdc-checkbox-0-input")))
                if not checkbox.is_selected(): driver.execute_script("arguments[0].click();", checkbox)
            except TimeoutException: pass

            try:
                SHORT_WAIT.until(EC.element_to_be_clickable((By.XPATH, "//button[contains(text(),'Continue') or contains(text(),'Tiếp tục')]"))).click()
                time.sleep(3)
            except TimeoutException: pass


            # --- CHECK POPUP "GOT IT" ---
            try: 
                print("Kiểm tra popup 'Got it'...")
                got_it_xpath = "//button[contains(., 'Got it')]"
                # Dùng SHORT_WAIT (12s) để check
                SHORT_WAIT.until(EC.element_to_be_clickable((By.XPATH, got_it_xpath))).click()
                print("-> Đã nhấn 'Got it'")
                time.sleep(1) 
            except TimeoutException: 
                pass


            # --- 3. LOGIC LẤY KEY ---
            is_key_copied = False 

            try:
                # A. ĐỢI KEY DEFAULT (Dùng LONG_WAIT = 24s)
                print("Đang đợi key Default xuất hiện (Max 24s)...")
                copy_xpath = "//button[@aria-label='Copy API key' or @aria-label='Sao chép khóa API']"
                copy_button = LONG_WAIT.until(EC.element_to_be_clickable((By.XPATH, copy_xpath)))
                copy_button.click()
                print("-> Đã thấy Key Default! Đang copy...")
                is_key_copied = True

            except TimeoutException:
                # B. TẠO MỚI
                print("Hết 24s không thấy Key Default -> BẮT ĐẦU TẠO KEY MỚI...")
                
                try:
                    # 1. Create API Key
                    SHORT_WAIT.until(EC.element_to_be_clickable((By.XPATH, "//button[@data-test-id='create-api-key-button']"))).click()
                    time.sleep(2) 

                    # 2. Tên Key
                    SHORT_WAIT.until(EC.visibility_of_element_located((By.XPATH, "//input[@aria-label='Name your key']"))).send_keys(generate_random_string(4))
                    time.sleep(1)

                    # 3. Dropdown Project
                    SHORT_WAIT.until(EC.element_to_be_clickable((By.ID, "project-select-input"))).click()
                    time.sleep(1)
                    
                    # 4. Chọn Create Project
                    SHORT_WAIT.until(EC.element_to_be_clickable((By.XPATH, "//mat-option[.//span[contains(text(), 'Create project')]]"))).click()
                    time.sleep(2) 

                    # 5. Tên Project
                    SHORT_WAIT.until(EC.visibility_of_element_located((By.XPATH, "//input[@aria-label='Name your project']"))).send_keys(generate_random_string(4))
                    time.sleep(1)

                    # 6. Confirm Create Project
                    print("-> Nhấn 'Create Project'. Chờ 15 giây...")
                    SHORT_WAIT.until(EC.element_to_be_clickable((By.XPATH, "//button[normalize-space()='Create project']"))).click()
                    time.sleep(15) 
                    
                    # 7. Create Key
                    print("-> Nhấn 'Create Key'. Chờ 5 giây...")
                    # Chờ Create Key dùng LONG_WAIT
                    confirm_key_btn = LONG_WAIT.until(EC.element_to_be_clickable((By.XPATH, "//button[normalize-space()='Create key']")))
                    confirm_key_btn.click()
                    time.sleep(9) 

                    # 8. Copy Key Mới
                    copy_xpath_new = "//button[@aria-label='Copy API key' or @aria-label='Sao chép khóa API']"
                    LONG_WAIT.until(EC.element_to_be_clickable((By.XPATH, copy_xpath_new))).click()
                    print("-> Đã Copy Key mới.")
                    is_key_copied = True

                except Exception as e_create:
                    print(f"!!! LỖI TẠO KEY: {e_create}")
                    is_key_copied = False

            # --- 4. LƯU FILE ---
            if is_key_copied:
                time.sleep(1) 
                api_key = pyperclip.paste()
                if api_key and len(api_key) > 20 and " " not in api_key:
                    print(f"OK! Key: ...{api_key[-10:]}")
                    with open(ALL_KEYS_FILENAME, "a", encoding="utf-8") as f:
                        f.write(api_key + "\n")
                else:
                    print("!!! LỖI CLIPBOARD !!!")
                    break 
            else:
                print(f"!!! THẤT BẠI VỚI EMAIL: {email} !!!")
                break 

            # --- 5. SWITCH ACCOUNT (Sử dụng XPath đã fix lỗi + JS Click) ---
            if index < len(LIST_OF_EMAILS) - 1:
                print("Chuyển tài khoản...")
                try:
                    # Bước 1: Avatar
                    acc_xpath = f"//button[.//span[contains(., '{email}')] or contains(@aria-label, '{email}')]"
                    if not driver.find_elements(By.XPATH, acc_xpath):
                         acc_xpath = "//button[contains(@aria-label, 'Google Account') or contains(@aria-label, 'Tài khoản Google')]"
                    
                    SHORT_WAIT.until(EC.element_to_be_clickable((By.XPATH, acc_xpath))).click()
                    time.sleep(2) 
                    
                    # Bước 2: Switch Account
                    # Sử dụng XPath mạnh: Tìm theo class hoặc text trong mọi thẻ con
                    switch_xpath = "//button[contains(@class, 'switch-account-button') or contains(., 'Switch account') or contains(., 'Chuyển tài khoản')]"
                    switch_btn = SHORT_WAIT.until(EC.element_to_be_clickable((By.XPATH, switch_xpath)))
                    
                    # Dùng JS Click cho chắc
                    driver.execute_script("arguments[0].click();", switch_btn)
                    time.sleep(2) 

                    # Bước 3: Use another account
                    use_other_xpath = "//div[contains(text(),'Sử dụng một tài khoản khác') or contains(text(),'Use another account')]"
                    use_other_btn = SHORT_WAIT.until(EC.element_to_be_clickable((By.XPATH, use_other_xpath)))
                    driver.execute_script("arguments[0].click();", use_other_btn)
                    
                    time.sleep(3) 
                except Exception as e:
                    print(f"Lỗi Switch: {e}")
                    break
            else:
                print("--- HOÀN TẤT ---")

        except Exception as e:
            print(f"!!! LỖI EMAIL {email}: {e}")
            break

except Exception as e:
    print(f"Lỗi hệ thống: {e}")
finally:
    driver.quit()