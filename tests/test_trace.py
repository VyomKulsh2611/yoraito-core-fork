from yoraito_core.trace import (
    bind_trace_id,
    get_trace_id,
    is_valid_trace_id,
    new_trace_id,
    outbound_headers,
    trace_id_from_headers,
    use_trace_id,
)


def test_new_and_valid():
    trace_id = new_trace_id()
    assert is_valid_trace_id(trace_id)
    assert is_valid_trace_id(trace_id.upper())
    assert not is_valid_trace_id("abc")
    assert not is_valid_trace_id(None)


def test_bind_and_headers():
    trace_id = bind_trace_id()
    assert get_trace_id() == trace_id
    assert outbound_headers()["x-trace-id"] == trace_id
    assert outbound_headers({"accept": "json"}) == {"accept": "json", "x-trace-id": trace_id}


def test_use_restores():
    outer = bind_trace_id()
    inner = new_trace_id()
    with use_trace_id(inner) as active:
        assert active == inner
        assert get_trace_id() == inner
    assert get_trace_id() == outer


def test_incoming_header():
    incoming = new_trace_id()
    assert trace_id_from_headers({"X-Trace-Id": incoming}) == incoming
    assert trace_id_from_headers({"X-Trace-Id": "bad"}) is None
