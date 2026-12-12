"""Exercise microphone permission, genuine PCM capture, and partial transcript display."""

import argparse
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from scripts.browser_demo import visit_customer


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8014")
    parser.add_argument("--chromium")
    parser.add_argument("--turn-based", action="store_true", help="Check a real Groq turn without expecting partial captions")
    args = parser.parse_args()
    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "audio" / "spoken-id.wav"
    capture_file = f"{fixture}%noloop" if args.turn_based else str(fixture)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=args.chromium, args=[
            "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
            f"--use-file-for-fake-audio-capture={capture_file}", "--autoplay-policy=no-user-gesture-required",
        ])
        allowed = browser.new_context()
        page = allowed.new_page()
        history = []
        page.add_init_script("""document.addEventListener('DOMContentLoaded', () => {
            window.voiceStates = [];
            new MutationObserver(() => window.voiceStates.push(document.querySelector('#voice-state').textContent))
                .observe(document.querySelector('#voice-state'), {childList: true, subtree: true});
        });""")
        page.on("pageerror", lambda error: history.append(str(error)))
        visit_customer(page, args.base, "Priya Shah")
        page.get_by_role("button", name="Talk to support").click()
        expect(page.locator("#messages")).to_contain_text("4–7 p.m.", timeout=20000)
        if not args.turn_based:
            expect(page.locator("#messages")).to_contain_text("Please track order one zero four two one.")
        page.wait_for_function("window.voiceStates.includes('Speaking')", timeout=15000)
        stage = "Transcribing…" if args.turn_based else "Transcribing… Please track order"
        assert any(stage in state for state in page.evaluate("window.voiceStates"))
        assert not history, history
        page.get_by_role("button", name="End call").click()
        allowed.close()

        denied = browser.new_context()
        denied.add_init_script("""navigator.mediaDevices.getUserMedia = () =>
            Promise.reject(new DOMException('Fixture microphone permission denied', 'NotAllowedError'));""")
        page = denied.new_page()
        visit_customer(page, args.base, "Priya Shah", "10421")
        page.get_by_role("button", name="Talk to support").click()
        expect(page.locator("#voice-state")).to_contain_text("Microphone access was denied")
        page.get_by_role("button", name="Check order status").click()
        expect(page.locator("#messages")).to_contain_text("4–7 p.m.")
        browser.close()
    mode = "live Groq speech-to-text, tool call and Kokoro reply" if args.turn_based else "mocked STT and reasoning"
    print(f"PASS browser microphone and denied-permission recovery ({mode})")


if __name__ == "__main__":
    main()
