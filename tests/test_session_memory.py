"""Tests for Memory.session_memory rolling window and system prompt pinning."""

from Memory.session_memory import SessionMemory


def test_session_memory_pins_system_and_evicts_oldest():
    mem = SessionMemory(max_messages=3)
    mem.set_system("You are Parmana.")
    mem.add_user("u1")
    mem.add_assistant("a1", provider="openai", model="gpt-4o", input_tokens=5, output_tokens=7)
    mem.add_user("u2")
    mem.add_assistant("a2", provider="groq", model="llama-3.1-70b-versatile")

    msgs = mem.get_messages()
    assert msgs[0].role == "system"
    assert msgs[0].content == "You are Parmana."
    assert [m.content for m in msgs[1:]] == ["a1", "u2", "a2"]
