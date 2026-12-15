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


def test_compacted_history_remains_separate_from_server_instructions():
    instructions, messages = chat_models.prepare("System guidance", {
        "caller": "What name did I give you?",
        "selected_order": "20532",
        "earlier_summary": "The caller introduced herself as Tara.",
        "recent_conversation": [{"role": "user", "text": "Is there an ETA?"}],
    })

    assert "Tara" not in instructions and "20532" in instructions
    assert messages[0]["role"] == "user" and "Tara" in messages[0]["content"]
    assert messages[-1] == {"role": "user", "content": "What name did I give you?"}
