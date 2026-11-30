import json
from unittest.mock import AsyncMock

import pytest

from app.agent import streaming

RUN_ID = "test-run"


def make_event(event_id):
    return {
        "id": event_id,
        "run_id": RUN_ID,
        "event_type": "agent_decision",
        "timestamp": "2026-11-30T12:00:00Z",
        "payload": {"summary": "Inspecting system"},
    }


def make_request():
    request = AsyncMock()
    request.is_disconnected.return_value = False
    return request


def parse_data(frame):
    return json.loads(
        next(line[6:] for line in frame.splitlines() if line.startswith("data: "))
    )


@pytest.mark.asyncio
async def test_replays_persisted_events(monkeypatch):
    events = [make_event(1), make_event(2)]

    async def get_events(run_id, after_id, limit):
        assert run_id == RUN_ID
        return [event for event in events if event["id"] > after_id][:limit]

    monkeypatch.setattr(streaming, "get_events", get_events)
    monkeypatch.setattr(
        streaming,
        "get_agent_run",
        AsyncMock(return_value={"status": "succeeded"}),
    )

    frames = [
        frame async for frame in streaming.stream_run_events(make_request(), RUN_ID)
    ]

    assert frames[0] == "retry: 1000\n\n"
    assert parse_data(frames[1])["id"] == 1
    assert parse_data(frames[2])["id"] == 2
    assert "event: complete" in frames[3]
    assert parse_data(frames[3])["last_event_id"] == 2


@pytest.mark.asyncio
async def test_resumes_after_cursor(monkeypatch):
    events = [make_event(i) for i in range(1, 6)]

    async def get_events(run_id, after_id, limit):
        return [event for event in events if event["id"] > after_id][:limit]

    monkeypatch.setattr(streaming, "get_events", get_events)
    monkeypatch.setattr(
        streaming,
        "get_agent_run",
        AsyncMock(return_value={"status": "succeeded"}),
    )

    frames = [
        frame
        async for frame in streaming.stream_run_events(
            make_request(), RUN_ID, after_id=3
        )
    ]

    audit_frames = [frame for frame in frames if "event: audit" in frame]

    assert [parse_data(frame)["id"] for frame in audit_frames] == [4, 5]


@pytest.mark.asyncio
async def test_drains_late_terminal_events(monkeypatch):
    get_events = AsyncMock(side_effect=[[], [make_event(1)], [make_event(1)], [], []])

    monkeypatch.setattr(streaming, "get_events", get_events)
    monkeypatch.setattr(
        streaming,
        "get_agent_run",
        AsyncMock(return_value={"status": "stopped"}),
    )

    frames = [
        frame async for frame in streaming.stream_run_events(make_request(), RUN_ID)
    ]

    assert len(frames) == 3
    assert "event: audit" in frames[1]
    assert "event: complete" in frames[2]
    assert parse_data(frames[2])["status"] == "stopped"
    assert parse_data(frames[2])["last_event_id"] == 1


@pytest.mark.asyncio
async def test_missing_run_emits_stream_error(monkeypatch):
    monkeypatch.setattr(streaming, "get_events", AsyncMock(return_value=[]))
    monkeypatch.setattr(streaming, "get_agent_run", AsyncMock(return_value=None))

    frames = [
        frame async for frame in streaming.stream_run_events(make_request(), RUN_ID)
    ]

    assert len(frames) == 2
    assert "event: stream_error" in frames[1]
    assert parse_data(frames[1])["error"] == "Run not found"


@pytest.mark.asyncio
async def test_disconnect_stops_stream(monkeypatch):
    request = make_request()
    request.is_disconnected.return_value = True

    get_events = AsyncMock(return_value=[])
    monkeypatch.setattr(streaming, "get_events", get_events)

    frames = [frame async for frame in streaming.stream_run_events(request, RUN_ID)]

    assert frames == ["retry: 1000\n\n"]
    get_events.assert_not_awaited()


@pytest.mark.asyncio
async def test_replays_multiple_event_batches(monkeypatch):
    events = [make_event(i) for i in range(1, 206)]

    async def get_events(run_id, after_id, limit):
        return [event for event in events if event["id"] > after_id][:limit]

    monkeypatch.setattr(streaming, "get_events", get_events)
    monkeypatch.setattr(
        streaming,
        "get_agent_run",
        AsyncMock(return_value={"status": "succeeded"}),
    )

    frames = [
        frame async for frame in streaming.stream_run_events(make_request(), RUN_ID)
    ]

    ids = [parse_data(frame)["id"] for frame in frames if "event: audit" in frame]

    assert ids == list(range(1, 206))
    assert parse_data(frames[-1])["last_event_id"] == 205
