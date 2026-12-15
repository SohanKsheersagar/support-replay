from app import chat_models


def test_current_utterance_is_the_final_user_message():
    instructions, messages = chat_models.prepare("System guidance", {
        "caller": "Has it shipped?",
        "selected_order": "20532",
        "recent_conversation": [{"role": "user", "text": "My name is Sohan"},
                                {"role": "assistant", "text": "Nice to meet you, Sohan."}],
    })

    assert "20532" in instructions and "Sohan" not in instructions
    assert messages == [
        {"role": "user", "content": "My name is Sohan"},
        {"role": "assistant", "content": "Nice to meet you, Sohan."},
        {"role": "user", "content": "Has it shipped?"},
    ]
