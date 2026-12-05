"""The WSGI result owns close even before iteration and during header failure."""

import pytest

from comic_automation.web.app import ConsoleApp, Response
from comic_automation.web import security


class Source:
    def __init__(self, failure=None):
        self.reads = 0
        self.closes = 0
        self.failure = failure

    def __next__(self):
        self.reads += 1
        if self.failure:
            raise self.failure
        if self.reads > 1:
            raise StopIteration
        return b"event: state\ndata: {}\n\n"

    def close(self):
        self.closes += 1


def app_for(response):
    # Exercise the real WSGI adapter, independently of any route opening a job.
    app = object.__new__(ConsoleApp)
    app.handle = lambda env: response
    return app


def test_stream_has_security_and_no_store_headers_without_content_length():
    source = Source()
    captured = []
    body = app_for(Response(200, content_type="text/event-stream", stream=source))(
        {}, lambda status, headers: captured.extend(headers))
    try:
        assert set(security.SECURITY_HEADERS) <= set(captured)
        assert ("Cache-Control", "no-store") in captured
        assert not any(k.lower() == "content-length" for k, _ in captured)
        assert next(body).startswith(b"event: state")
        assert source.closes == 0
    finally:
        body.close()
    assert source.closes == 1


@pytest.mark.parametrize("consume", [False, True])
def test_wsgi_cancellation_closes_stream_exactly_once(consume):
    source = Source()
    body = app_for(Response(200, stream=source))({}, lambda *_: None)
    if consume:
        next(body)
    body.close()
    body.close()
    assert source.closes == 1
    with pytest.raises(StopIteration):
        next(body)


@pytest.mark.parametrize("failure", [StopIteration(), OSError("fixture read failed")])
def test_exhaustion_and_iteration_failure_release_stream(failure):
    source = Source(failure)
    body = app_for(Response(200, stream=source))({}, lambda *_: None)
    with pytest.raises(type(failure)):
        next(body)
    body.close()
    assert source.closes == 1


def test_start_response_failure_releases_stream_without_reading_it():
    source = Source()

    def fail(*_):
        raise OSError("fixture header failure")

    with pytest.raises(OSError, match="header failure"):
        app_for(Response(200, stream=source))({}, fail)
    assert (source.reads, source.closes) == (0, 1)


def test_head_defensively_closes_accidental_stream_without_reading_it():
    source = Source()
    result = app_for(Response(200, stream=source))({"REQUEST_METHOD": "HEAD"}, lambda *_: None)
    assert result == [b""]
    assert (source.reads, source.closes) == (0, 1)


def test_regular_json_and_head_keep_content_length():
    for method in ("GET", "HEAD"):
        captured = []
        result = app_for(Response(200, b"{}"))(
            {"REQUEST_METHOD": method}, lambda status, headers: captured.extend(headers))
        assert ("Content-Length", "2") in captured
        assert result == ([b"{}"] if method == "GET" else [b""])
