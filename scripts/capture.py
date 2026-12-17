"""Optional operator-view QA. Requires a local Chrome install and Playwright."""

from pathlib import Path

from playwright.sync_api import sync_playwright


def main():
    with sync_playwright() as w:
        browser = w.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1060})
        page.goto(Path("reports/pilot/index.html").resolve().as_uri())
        if not page.locator(".status").is_visible() or page.locator("details").count() != 12:
            raise RuntimeError("incomplete report")
        page.locator("summary").first.click()
        page.screenshot(path="docs/review.png")
        page.keyboard.press("Shift+Tab")
        page.keyboard.press("ArrowRight")
        if not page.locator(".returns").is_visible() or page.locator(".status").is_visible():
            raise RuntimeError("keyboard navigation")
        page.set_viewport_size({"width": 390, "height": 844})
        page.evaluate("window.scrollTo(0,0)")
        if page.evaluate("document.documentElement.scrollWidth") > 390:
            raise RuntimeError("overflow")
        page.screenshot(path="docs/mobile.png", full_page=True)
        browser.close()
    print("Verified 12 migration rows, two task views, keyboard and mobile layout")


if __name__ == "__main__":
    main()
