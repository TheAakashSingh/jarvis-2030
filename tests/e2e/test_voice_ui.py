"""Voice controls in the real dashboard, driven by Chrome's fake microphone.

Needs the speech models; set JARVIS_TEST_PIPER_VOICE to a Piper voice (see test_voice_real.py).
Chrome plays a Piper-rendered phrase as the microphone, the server runs real Whisper,
openWakeWord and Piper, and only the language model is faked.
"""
import os
import re

import pytest
from conftest import API_TOKEN
from playwright.sync_api import expect

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(
        not os.environ.get("JARVIS_TEST_PIPER_VOICE"),
        reason="set JARVIS_TEST_PIPER_VOICE to run voice UI tests",
    ),
]
HEARD = re.compile(r"launch review", re.IGNORECASE)


def test_push_to_talk_shows_the_indicator_and_sends_the_transcript_to_chat(make_page):
    page = make_page(API_TOKEN)
    ptt = page.get_by_test_id("ptt")
    expect(ptt).to_be_enabled(timeout=15000)
    expect(page.get_by_test_id("rec-indicator")).to_be_hidden()

    ptt.hover()
    page.mouse.down()
    expect(page.get_by_test_id("rec-indicator")).to_be_visible()
    page.wait_for_timeout(5500)  # the whole phrase plus trailing silence
    page.mouse.up()
    expect(page.get_by_test_id("rec-indicator")).to_be_hidden()  # mic closed on release

    log = page.locator("#chat-log")
    expect(log).to_contain_text(HEARD, timeout=30000)
    expect(log).to_contain_text("Hello from the local model", timeout=15000)
    assert page.evaluate("voice.rec") is None


def test_replies_are_spoken_and_speech_can_be_interrupted(make_page):
    page = make_page(API_TOKEN)
    expect(page.get_by_test_id("speak-replies")).to_be_enabled(timeout=15000)
    page.get_by_test_id("speak-replies").check()
    page.get_by_test_id("chat-input").fill("say hello")
    page.get_by_test_id("chat-input").press("Enter")
    expect(page.locator("#chat-log")).to_contain_text("Hello from the local model")
    status = page.get_by_test_id("voice-status")
    expect(status).to_contain_text(re.compile("Speaking|Done speaking"))

    page.evaluate("void speak('One sentence. '.repeat(30))")  # long enough to still be playing
    expect(page.get_by_test_id("voice-status")).to_contain_text("Speaking")
    page.wait_for_function(
        "() => voice.playback && voice.playback.sources.length >= 1")  # audio queued
    page.evaluate("stopPlayback()")  # what barge-in calls
    expect(page.get_by_test_id("voice-status")).to_have_text("Stopped speaking.")
    assert page.evaluate("voice.playback") is None


def test_hands_free_wake_word_turns_speech_into_a_chat_message(make_page):
    page = make_page(API_TOKEN)
    toggle = page.get_by_test_id("hands-free")
    expect(toggle).to_be_enabled(timeout=15000)
    toggle.check()
    expect(page.get_by_test_id("rec-indicator")).to_be_visible()
    expect(page.locator("#chat-log")).to_contain_text(HEARD, timeout=45000)
    toggle.uncheck()
    expect(page.get_by_test_id("rec-indicator")).to_be_hidden(timeout=10000)
    assert page.evaluate("voice.handsFree") is False
