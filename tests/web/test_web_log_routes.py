"""Polling reads use the stream DTO whitelist and cannot advance observations."""
import pytest

from comic_automation.web.jobs.log_service import JobLogs
from test_web_job_observations import active, ONE
from test_web_log_service import service
from test_web_stream_routes import stream_app
from web_support import call


def test_polling_an_unobserved_job_is_read_only_and_never_reports_eof(stream_app, service):
    app, auth, owner = stream_app
    job_id, nonce = service[2]["job_id"], service[2]["nonce"]
    before = owner.store.get(job_id), owner.store.events(job_id), owner.streams.observations.snapshot(job_id, nonce)
    path = f"/api/jobs/{job_id}/log"
    assert call(app, "GET", path).status == 401
    reply = call(app, "GET", path, headers=auth)
    assert reply.status == 200
    assert reply.json["records"] == []
    assert reply.json["log_status"] == "unobserved" and reply.json["eof"] is False
    assert reply.json["next_cursor"] == "0"
    assert call(app, "HEAD", path, headers=auth).body == b""
    assert before == (owner.store.get(job_id), owner.store.events(job_id),
                      owner.streams.observations.snapshot(job_id, nonce))
    assert owner.streams.stats()["slots"] == 0


@pytest.mark.parametrize("query", ["limit=0", "limit=1001", "limit=true", "limit=1&limit=2",
                                  "cursor=01", "cursor=-1", "cursor=9223372036854775808", "other=1"])
def test_bad_polling_queries_are_refused(stream_app, service, query):
    app, auth, _ = stream_app
    response = call(app, "GET", f"/api/jobs/{service[2]['job_id']}/log?{query}", headers=auth)
    assert response.status == 400


def test_polling_returns_complete_source_records_without_command_or_private_fields(stream_app, service):
    app, auth, owner = stream_app
    with active(service) as (disk, _, _):
        disk.append(0, ONE)
        path = f"/api/jobs/{service[2]['job_id']}/log"
        result = call(app, "GET", path, headers=auth)
        assert result.status == 200
        assert result.json["next_cursor"] == str(len(ONE))
        assert result.json["records"][0]["text"]
        for key in ("command_digest", "seal_json", "runner_pid", "environment"):
            assert key.encode() not in result.body
        assert owner.streams.observations.snapshot(service[2]["job_id"], service[2]["nonce"])["generation"] == 0


def test_polling_rejects_a_generation_change_during_read(stream_app, service, monkeypatch):
    app, auth, owner = stream_app
    original = JobLogs.read_page
    with active(service) as (disk, _, _):
        disk.append(0, ONE)

        def changing(source, **options):
            page = original(source, **options)
            # Commit a real observed page between the polling read fences.
            monkeypatch.setattr(JobLogs, "read_page", original)
            owner.streams.observations.consume_once(service[2]["job_id"], service[2]["nonce"])
            return page

        monkeypatch.setattr(JobLogs, "read_page", changing)
        result = call(app, "GET", f"/api/jobs/{service[2]['job_id']}/log", headers=auth)
        assert result.status == 503 and result.json["error"] == "LOG_UNAVAILABLE"


def test_a_polled_zero_byte_index_that_vanishes_is_unavailable_even_at_generation_zero(stream_app, service):
    app, auth, _ = stream_app
    with active(service):
        path = f"/api/jobs/{service[2]['job_id']}/log"
        first = call(app, "GET", path, headers=auth)
        assert first.status == 200 and first.json["records"] == []
        assert first.json["progress"]["generation"] == "0"
        (service[1].path / "jobs" / service[2]["job_id"] / "log" / "index.json").unlink()
        second = call(app, "GET", path, headers=auth)
        assert second.status == 503 and second.json["error"] == "LOG_UNAVAILABLE"
