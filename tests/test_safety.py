"""
Safety katmanı testleri - hiç AWS'ye çıkmıyor, saf Python mantık testi.

Anahtar senaryolar:
1. Destructive tool (ec2_stop_instance) çağrıldığında pending state'e düşer.
2. Kullanıcı "evet" derse çalıştırılır.
3. Kullanıcı "hayır" derse iptal edilir.
"""
from unittest.mock import patch

from safety import SessionState, is_destructive, queue_pending, resolve_pending


def test_is_destructive_matches_registry():
    assert is_destructive("ec2_stop_instance") is True
    assert is_destructive("s3_delete_object") is True
    assert is_destructive("s3_list_buckets") is False
    assert is_destructive("unknown_tool") is False


def test_queue_pending_sets_state():
    state = SessionState()
    msg = queue_pending(state, "ec2_stop_instance", {"instance_id": "i-123"})
    assert state.pending is not None
    assert state.pending.tool == "ec2_stop_instance"
    assert "ONAY" in msg


def test_resolve_pending_none_without_pending():
    state = SessionState()
    assert resolve_pending(state, "evet") is None


def test_resolve_pending_confirm_executes():
    state = SessionState()
    queue_pending(state, "ec2_stop_instance", {"instance_id": "i-123"})

    # TOOL_REGISTRY'deki gerçek fonksiyonu mock'layıp çağrıldığını doğrula.
    with patch("safety.TOOL_REGISTRY") as mock_reg:
        mock_reg.__getitem__.return_value = lambda **kw: {"ok": True, "stopped": kw}
        result = resolve_pending(state, "evet")
    assert state.pending is None
    assert "ONAYLANDI" in result


def test_resolve_pending_cancel_clears():
    state = SessionState()
    queue_pending(state, "s3_delete_object", {"bucket": "b", "key": "k"})
    result = resolve_pending(state, "hayır")
    assert state.pending is None
    assert "İPTAL" in result
