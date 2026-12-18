"""Unit tests for deferred arrival rounded wait estimates, casual excuses, and waiting-in-car wording."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.services import arrival_service


@pytest.mark.parametrize(
    ("remaining", "expected"),
    [
        (1, "a few minutes"),
        (3, "a few minutes"),
        (5, "a few minutes"),
        (6, "about 5 minutes"),
        (7, "about 5 minutes"),
        (8, "about 10 minutes"),
        (11, "about 10 minutes"),
        (12, "about 10 minutes"),
        (13, "about 15 minutes"),
        (14, "about 15 minutes"),
        (16, "about 15 minutes"),
        (17, "about 15 minutes"),
        (18, "about 20 minutes"),
        (19, "about 20 minutes"),
        (22, "about 20 minutes"),
        (35, "about 35 minutes"),
        (40, "about 40 minutes"),
    ],
)
def test_format_approximate_wait_phrase_rounds_naturally(remaining: int, expected: str):
    assert arrival_service.format_approximate_wait_phrase(remaining) == expected


def test_build_busy_wait_message_short_and_long_excuses_and_guards():
    short_msg = arrival_service.build_busy_wait_message(11)
    assert "about 10 minutes" in short_msg
    assert "shower" in short_msg.lower()
    assert "in your car" in short_msg.lower()
    assert "outside the door" not in short_msg.lower()
    assert "client" not in short_msg.lower()
    assert "11" not in short_msg

    long_msg = arrival_service.build_busy_wait_message(17)
    assert "about 15 minutes" in long_msg
    assert "bottle of wine" in long_msg.lower()
    assert "in your car" in long_msg.lower()
    assert "outside the door" not in long_msg.lower()
    assert "client" not in long_msg.lower()
    assert "17" not in long_msg


def test_generate_deferred_waiting_ai_reply_uses_rounded_phrase_and_story_instructions(monkeypatch):
    captured = {}

    class _FakeResponses:
        def create(self, *, model, input):
            captured["model"] = model
            captured["input"] = input
            return SimpleNamespace(output_text="Almost dry now, about 10 minutes! Hang tight in your car.")

    fake_client = SimpleNamespace(responses=_FakeResponses())
    monkeypatch.setattr(arrival_service, "openai_client", fake_client)
    monkeypatch.setattr(arrival_service, "_dyn", lambda name, default=None: fake_client if name == "openai_client" else default)

    reply = arrival_service._generate_deferred_waiting_ai_reply(
        [
            "Me: Thanks for letting me know you're here! I'm just hopping out of the shower and will be ready in about 10 minutes.",
            "Client: All good, how much longer?",
        ],
        11,
    )
    assert "about 10 minutes" in reply

    sys_prompt = captured["input"][0]["content"]
    user_prompt = captured["input"][1]["content"]
    assert "waiting in their car" in sys_prompt.lower()
    assert "never say 'waiting outside the door'" in sys_prompt.lower()
    assert "never mention, hint at, or allude to another client" in sys_prompt.lower()
    assert "stick to the exact casual excuse/story" in sys_prompt.lower()
    assert "about 10 minutes" in user_prompt
    assert "11" not in user_prompt
