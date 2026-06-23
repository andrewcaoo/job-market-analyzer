"""
debug-playwright.py — Test Playwright connectivity to LinkedIn.
Run: python debug-playwright.py
"""
import os
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

load_dotenv()
li_at = os.getenv("LI_AT", "").strip()
jsessionid = os.getenv("JSESSIONID", "").strip().strip('"')

TEST_JOB_ID = "4350364210"
PUBLIC_URL = f"https://www.linkedin.com/jobs/view/{TEST_JOB_ID}/?trk=public_jobs_topcard-title"
AUTH_URL = f"https://www.linkedin.com/jobs/view/{TEST_JOB_ID}/"

with sync_playwright() as p:
    browser = p.chromium.launch(headless=False)  # visible window for debugging
    context = browser.new_context(
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
        locale="en-US",
    )

    print("\n--- TEST 1: Public URL (no cookies) ---")
    page = context.new_page()
    try:
        page.goto(PUBLIC_URL, wait_until="domcontentloaded", timeout=20000)
        print("Final URL:", page.url)
        print("Title:", page.title())
        content = page.content()
        if "429" in content:
            print("RESULT: 429 rate limited")
        elif "authwall" in page.url or ("sign-in" in page.url):
            print("RESULT: redirected to login/authwall")
        elif "show-more-less-html" in content or "jobs-description" in content or "description__text" in content:
            print("RESULT: SUCCESS — job description found")
        else:
            print("RESULT: unknown page state")
            print("Page URL:", page.url)
    except Exception as e:
        print("ERROR:", e)
    page.close()

    print("\n--- TEST 2: Auth URL (with cookies) ---")
    if li_at:
        context.add_cookies([
            {"name": "li_at", "value": li_at, "domain": ".linkedin.com", "path": "/", "httpOnly": True, "secure": True},
            {"name": "JSESSIONID", "value": jsessionid, "domain": ".linkedin.com", "path": "/", "httpOnly": True, "secure": True},
        ])
        page2 = context.new_page()
        try:
            page2.goto(AUTH_URL, wait_until="domcontentloaded", timeout=20000)
            print("Final URL:", page2.url)
            print("Title:", page2.title())
            content2 = page2.content()
            if "429" in content2:
                print("RESULT: 429 rate limited")
            elif "sign in" in content2.lower() or "authwall" in page2.url or "login" in page2.url:
                print("RESULT: redirected to login — cookies invalid/expired")
            elif "show-more-less-html" in content2 or "jobs-description" in content2:
                print("RESULT: SUCCESS — authenticated job page loaded")
            else:
                print("RESULT: unknown — check the browser window")
        except Exception as e:
            print("ERROR:", e)
        page2.close()
    else:
        print("SKIPPED — LI_AT not set in .env")

    input("\nPress Enter to close browser...")
    browser.close()
