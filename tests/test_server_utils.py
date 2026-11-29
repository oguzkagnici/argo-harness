from argo.server import messages_to_task


def test_messages_to_task_includes_history_and_system():
    task = messages_to_task([
        {"role": "system", "content": "be terse"},
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "reply"},
        {"role": "user", "content": [{"type": "text", "text": "second"}]},
    ])
    assert "be terse" in task
    assert "USER: first" in task
    assert "second" in task


def test_messages_to_task_preserves_tool_history():
    task = messages_to_task([
        {"role": "user", "content": "find the config"},
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "grep_files"}}]},
        {"role": "tool", "name": "grep_files", "content": "match at a.py:3"},
        {"role": "user", "content": "summarize it"},
    ])
    assert "find the config" in task
    assert "[called: grep_files]" in task
    assert "TOOL(grep_files): match at a.py:3" in task
    assert "<request>\nsummarize it\n</request>" in task


def test_messages_to_task_rejects_multimodal_parts():
    import pytest
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        messages_to_task([{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": "https://example.com/x.png"}}]}])
    assert "text-only" in str(exc.value.detail)


def test_bind_guard_requires_a_key_for_non_loopback():
    from argo.cli import _check_bind_security

    assert _check_bind_security("127.0.0.1", has_key=False) is None
    assert _check_bind_security("localhost", has_key=False) is None
    assert _check_bind_security("0.0.0.0", has_key=False)          # refused
    assert _check_bind_security("0.0.0.0", has_key=True) is None
    assert _check_bind_security("0.0.0.0", has_key=False, allow_anonymous=True) is None
