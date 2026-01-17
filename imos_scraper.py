import time
import json
import logging
import os
import re
import random
import threading
import math
import tkinter as tk
import sheet_sync
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.chrome import ChromeDriverManager

# --- CONFIG ---
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(message)s')
logger = logging.getLogger("IMOS_Final_Dragnet")

JOKES = [
    "Reading the Roster... it's longer than a Zone Conference.",
    "Bypassing the firewall... easier than bypassing a dinner appointment.",
    "Downloading Areas. Hopefully, no one is in a bike-only area...",
    "Grabbing data. Is it 10:30 yet? I need to go to bed.",
    "Searching for Area IDs. Found them! They were hiding behind the mission van.",
    "Syncing... more productive than a split with the DL.",
    "Almost there. Just checking if everyone did their key indicators."
]

# --- 1. THE DESKTOP APP (THE CURTAIN) ---
class AdamantiumOverlay(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Adamantium Processing")
        self.attributes('-fullscreen', True)
        self.attributes('-topmost', True)
        self.bg_color = '#121721' 
        self.configure(bg=self.bg_color)
        
        self.canvas_w = self.winfo_screenwidth()
        self.canvas_h = self.winfo_screenheight()
        self.canvas = tk.Canvas(self, width=self.canvas_w, height=self.canvas_h, bg=self.bg_color, highlightthickness=0)
        self.canvas.pack(expand=True)
        
        self.main_text = tk.StringVar(value="INITIALIZING")
        self.sub_text = tk.StringVar(value="Please wait...")
        
        self.lbl_main = tk.Label(self, textvariable=self.main_text, font=("Segoe UI Light", 32), fg="white", bg=self.bg_color)
        self.lbl_main.place(relx=0.5, rely=0.3, anchor="center")
        
        self.lbl_sub = tk.Label(self, textvariable=self.sub_text, font=("Segoe UI", 16, "italic"), fg="#3498db", bg=self.bg_color)
        self.lbl_sub.place(relx=0.5, rely=0.4, anchor="center")

        self.time_step = 0
        self.running = True
        self.animate_pendulum()

    def update_status(self, main, sub, color=None, text_color="white"):
        bg_to_use = color if color else self.bg_color
        def _update():
            self.main_text.set(main)
            self.sub_text.set(sub)
            self.configure(bg=bg_to_use)
            self.canvas.configure(bg=bg_to_use)
            self.lbl_main.configure(bg=bg_to_use, fg=text_color)
            self.lbl_sub.configure(bg=bg_to_use)
        self.after(0, _update)

    def kill_ui(self):
        self.after(0, self.destroy)

    def animate_pendulum(self):
        if not self.running: return
        self.canvas.delete("all")
        
        self.time_step += 0.03 # Slow and hypnotic
        swing_arc = 0.6 
        angle = swing_arc * math.sin(self.time_step)
        
        cx = self.canvas_w // 2
        cy = self.canvas_h // 2
        length = 250
        
        end_x = cx + length * math.sin(angle)
        end_y = cy + length * math.cos(angle)
        
        shadow_y = cy + length + 80
        shadow_cx = cx + (end_x - cx) * 0.5 
        height_factor = 1 - abs(angle) / swing_arc
        shadow_w = 60 * height_factor + 15
        shadow_h = 10 * height_factor + 2
        
        self.canvas.create_oval(shadow_cx - shadow_w, shadow_y - shadow_h, shadow_cx + shadow_w, shadow_y + shadow_h, fill="#0a0d14", outline="")
        self.canvas.create_line(cx, cy, end_x, end_y, fill="#bdc3c7", width=3, capstyle=tk.ROUND)
        
        r = 30
        self.canvas.create_oval(end_x-(r+5), end_y-(r+5), end_x+(r+5), end_y+(r+5), fill="", outline="#3498db", width=2)
        self.canvas.create_oval(end_x-r, end_y-r, end_x+r, end_y+r, fill="#2980b9", outline="white", width=3)
        self.canvas.create_oval(end_x-r+10, end_y-r+10, end_x-r+25, end_y-r+25, fill="white", outline="")

        self.after(16, self.animate_pendulum)

# --- 2. HELPER FUNCTIONS ---
def inject_signin_modal(driver):
    """ The nice box that asks you to sign in """
    script = """
    if (document.getElementById('adamantium_login')) return;
    var div = document.createElement('div');
    div.id = 'adamantium_login';
    div.style = "position: fixed; top: 20px; left: 50%; transform: translateX(-50%); background: #2c3e50; padding: 15px 30px; border-radius: 50px; color: white; z-index: 99999; font-family: 'Segoe UI', sans-serif; box-shadow: 0 10px 30px rgba(0,0,0,0.5); border: 1px solid #3498db; text-align: center;";
    div.innerHTML = "<h3 style='margin:0; font-weight:300;'>👋 Welcome Back</h3><p style='margin:5px 0 0 0; color:#bdc3c7; font-size:12px;'>Please sign in to IMOS.</p>";
    document.body.appendChild(div);
    """
    try: driver.execute_script(script)
    except: pass

def find_id_in_logs(driver, regex_patterns, timeout=10):
    """ Scans logs for ANY of the provided regex patterns """
    start_time = time.time()
    if isinstance(regex_patterns, str): regex_patterns = [regex_patterns]
    
    while time.time() - start_time < timeout:
        logs = driver.get_log("performance")
        for entry in logs:
            try:
                msg = json.loads(entry["message"])["message"]
                if msg["method"] == "Network.requestWillBeSent":
                    url = msg["params"]["request"]["url"]
                    for pattern in regex_patterns:
                        match = re.search(pattern, url)
                        if match: return match.group(1)
            except: continue
        time.sleep(0.5)
    return None

# --- 3. THE WORKER ---
def worker_task(driver, overlay):
    try:
        # --- ROSTER ---
        overlay.update_status("I'LL TAKE IT FROM HERE", random.choice(JOKES))
        time.sleep(2)
        overlay.update_status("PROCESSING ROSTER", random.choice(JOKES))
        
        def click(keywords):
            for i in range(3):
                try:
                    for word in keywords:
                        xpath = f"//*[contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), '{word.lower()}')]"
                        els = driver.find_elements(By.XPATH, xpath)
                        for el in els:
                            if el.is_displayed():
                                driver.execute_script("arguments[0].click();", el)
                                time.sleep(1)
                                return True
                except: time.sleep(1)
            return False

        click(["Mission Organization", "Organization"])
        click(["Missionary Roster", "Roster"])
        
        # Scan for Roster ID
        roster_id = find_id_in_logs(driver, r"dynamic-reports/roster/data/([a-zA-Z0-9]+)")
        
        results = {"missionaries": None, "areas": None}
        if roster_id:
            driver.execute_script("window.open('');")
            driver.switch_to.window(driver.window_handles[1])
            driver.get(f"https://imos.churchofjesuschrist.org/ws/auth-controller/api-v1/dynamic-reports/roster/data/{roster_id}")
            time.sleep(2)
            txt = driver.find_element(By.TAG_NAME, "body").text
            if "{" in txt: results["missionaries"] = json.loads(txt)
            driver.close()
            driver.switch_to.window(driver.window_handles[0])
        else:
             raise Exception("Could not find Roster ID")

        # --- AREAS (ROBUST VERSION) ---
        overlay.update_status("MAPPING UNITS", random.choice(JOKES))
        
        try: driver.get("https://missionary.churchofjesuschrist.org/portal/home")
        except: pass
        
        time.sleep(2)
        click(["Mission Organization", "Organization"])
        click(["Teaching Areas", "Areas"])
        
        # 1. Force List View (Critical for scraping)
        try:
            list_btn = driver.find_elements(By.XPATH, "//*[contains(@class, 'list') or contains(text(), 'List')]")
            if list_btn: 
                driver.execute_script("arguments[0].click();", list_btn[0])
                time.sleep(2)
        except: pass

        # 2. Multi-Pattern Search
        area_patterns = [
            r"dynamic-reports/areas/data/([a-zA-Z0-9]+)",
            r"dynamic-reports/teaching-area/data/([a-zA-Z0-9]+)",
            r"api/v1/areas/([a-zA-Z0-9]+)"
        ]
        area_id = find_id_in_logs(driver, area_patterns)
        
        # 3. Fallback to URL bar
        if not area_id:
            match = re.search(r"\/areas\/([a-zA-Z0-9]+)", driver.current_url)
            if match: area_id = match.group(1)

        if area_id:
            driver.execute_script("window.open('');")
            driver.switch_to.window(driver.window_handles[1])
            # Try valid endpoint structures
            possible_urls = [
                f"https://imos.churchofjesuschrist.org/ws/auth-controller/api-v1/dynamic-reports/areas/data/{area_id}",
                f"https://imos.churchofjesuschrist.org/ws/auth-controller/api-v1/dynamic-reports/teaching-area/data/{area_id}"
            ]
            
            success = False
            for url in possible_urls:
                driver.get(url)
                time.sleep(2)
                txt = driver.find_element(By.TAG_NAME, "body").text
                if "{" in txt: 
                    results["areas"] = json.loads(txt)
                    success = True
                    break
            
            driver.close()
            driver.switch_to.window(driver.window_handles[0])
            if not success: raise Exception("ID found, but download failed.")
        else:
            raise Exception("Could not find Area ID (Dragnet Failed)")

        # --- SAVE ---
        overlay.update_status("SAVING LOCALLY", "Almost there...")
        if results["missionaries"] or results["areas"]:
            data_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')
            if not os.path.exists(data_dir): os.makedirs(data_dir)
            if results["missionaries"]:
                with open(os.path.join(data_dir, 'missionaries.json'), 'w', encoding='utf-8') as f:
                    json.dump(results["missionaries"], f, indent=2)
            if results["areas"]:
                with open(os.path.join(data_dir, 'areas.json'), 'w', encoding='utf-8') as f:
                    json.dump(results["areas"], f, indent=2)

        # --- PUSH TO SHEETS ---
        overlay.update_status("SYNCING TO GOOGLE", "Uploading to Planning Board...")
        try:
            sheet_sync.push_data_to_sheet()
            time.sleep(1)
            overlay.update_status("COMPLETE", "Success! Check your Sheet.")
            time.sleep(3)
        except Exception as e:
            raise Exception(f"Sheet Error: {str(e)}")

    except Exception as e:
        logger.error(str(e))
        overlay.update_status("SYNC FAILED", str(e), color="#631c1c")
        time.sleep(10)
    finally:
        driver.quit()
        overlay.kill_ui()

# --- 4. MAIN CONTROLLER ---
def run_scraper():
    options = webdriver.ChromeOptions()
    options.add_argument("--start-maximized")
    options.set_capability('goog:loggingPrefs', {'performance': 'ALL'}) 
    base_dir = os.path.dirname(os.path.abspath(__file__))
    profile_dir = os.path.join(base_dir, 'chrome_profile')
    options.add_argument(f"user-data-dir={profile_dir}")
    
    driver = webdriver.Chrome(service=Service(ChromeDriverManager().install()), options=options)
    driver.get("https://missionary.churchofjesuschrist.org")

    logger.info("⏳ Waiting for user login...")
    while True:
        inject_signin_modal(driver)
        try:
            if len(driver.find_elements(By.XPATH, "//*[contains(text(), 'Mission Organization') or contains(text(), 'Organization')]")) > 0:
                break 
        except: pass
        time.sleep(1)

    logger.info("🚀 Login Detected!")
    app = AdamantiumOverlay()
    t = threading.Thread(target=worker_task, args=(driver, app))
    t.start()
    app.mainloop()
    return "Sync Attempt Finished"

if __name__ == "__main__":
    try:
        print("⚔️ Iron Curtain Protocol Initiated...")
        run_scraper()
        print("\n✅ MISSION COMPLETE.")
    except Exception as e:
        print(f"\n❌ CRITICAL FAILURE: {e}")
    
    # This forces the window to stay open until you hit Enter
    input("\nPress Enter to close this window...")