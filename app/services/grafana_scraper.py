import os
import time
from urllib.parse import urlencode
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright
import schedule

# Load environment variables
load_dotenv()

DOWNLOAD_DIR = os.path.abspath("../logs_input")
PROFILE_DIR = os.path.abspath("grafana_chrome_profile")

def build_grafana_url() -> str:
    """Dynamically constructs the URL from the .env file."""
    base_url = os.getenv("GRAFANA_BASE_URL")
    
    # Standard parameters
    params = [
        ("orgId", os.getenv("ORG_ID")),
        ("from", os.getenv("TIME_FROM")),
        ("to", os.getenv("TIME_TO")),
        ("timezone", "browser"),
        ("var-query", os.getenv("LOG_LEVEL")),
        ("var-namespace", os.getenv("NAMESPACE")),
        ("var-stream", "$__all"),
        ("inspect", f"panel-{os.getenv('PANEL_ID')}"),
        ("inspectTab", "data")
    ]
    
    # Handle multiple containers
    containers = os.getenv("TARGET_CONTAINERS", "").split(",")
    for container in containers:
        if container.strip():
            params.append(("var-container", container.strip()))
            
    full_url = f"{base_url}?{urlencode(params)}"
    return full_url

def download_grafana_logs():
    target_url = build_grafana_url()
    is_headless = os.getenv("HEADLESS_MODE", "True").lower() == "true"
    
    print(f"[{time.strftime('%H:%M:%S')}] Connecting to Grafana...")
    print(f"URL: {target_url}")
    
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=PROFILE_DIR,
            headless=is_headless,
            accept_downloads=True,
            # Adding standard viewport to ensure UI renders properly in headless mode
            viewport={'width': 1920, 'height': 1080} 
        )

        page = context.pages[0] if context.pages else context.new_page()

        try:
            page.goto(target_url)

            # Because of your URL shortcut, we skip all the menu clicking!
            # We just wait for the download button to appear in the side drawer.
            print("Waiting for Data drawer to load and query to execute...")
            
            download_btn = page.locator('button:has-text("Download logs")')
            
            try:
                # Wait up to 10 seconds for the button
                download_btn.wait_for(state="visible", timeout=60000)
            except:
                print("❌ Could not find the Download button.")
                if is_headless:
                    print("⚠️ You are running in HEADLESS mode. Your session might have expired.")
                    print("👉 Change HEADLESS_MODE=False in .env, run once to log in, then change it back.")
                return

            print("Triggering download...")
            with page.expect_download(timeout=30000) as download_info:
                download_btn.click()

            download = download_info.value
            
            # Grab the exact filename suggested by the Grafana server
            original_filename = download.suggested_filename
            
            # Combine it with your download directory
            file_path = os.path.join(DOWNLOAD_DIR, original_filename)
            download.save_as(file_path)
            
            print(f"✅ Successfully downloaded logs to: {file_path}")

        except Exception as e:
            print(f"❌ Automation failed: {e}")
            page.screenshot(path="error_screenshot.png")
        finally:
            context.close()

if __name__ == "__main__":
    # 1. Run it once immediately so you don't have to wait for the first timer
    download_grafana_logs()
    
    # 2. Grab the interval from your .env (default to 5 if missing)
    interval = int(os.getenv("POLL_INTERVAL_MINUTES", 5))
    
    # 3. Schedule the job
    schedule.every(interval).minutes.do(download_grafana_logs)
    
    # 4. Keep the script running forever
    print(f"🕰️ Scheduler active. Checking for new logs every {interval} minutes...")
    print("Press Ctrl+C to stop.")
    
    try:
        while True:
            schedule.run_pending()
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n🛑 LokiLens Scraper stopped by user.")