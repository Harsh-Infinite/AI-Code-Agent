from datetime import datetime

import pytest

from agent.persistence import PersistenceManager, SessionSnapshot
from client.llm_client import LLMClient
from client.response import StreamEvent, StreamEventType, TextDelta, TokenUsage
from config.config import Config
from context.compaction import ChatCompactor
from utils.text import count_tokens, get_tokenizer


def snapshot(session_id="s1"):
    return SessionSnapshot(
        session_id=session_id,
        created_at=datetime(2026, 1, 1, 10, 0),
        updated_at=datetime(2026, 1, 1, 11, 0),
        turn_count=3,
        messages=[{"role": "user", "content": "hi"}],
        total_usage=TokenUsage(1, 2, 3, 0),
    )


def test_temperature_property_round_trips():
    cfg = Config()
    assert isinstance(cfg.temperature, (int, float))
    cfg.temperature = 0.2
    assert cfg.temperature == 0.2 and cfg.model.temperature == 0.2
    assert cfg.model_name == cfg.model.name


def test_validate_reports_missing_api_key(monkeypatch):
    monkeypatch.delenv("API_KEY", raising=False)
    assert any("API_KEY" in e for e in Config().validate())


def test_snapshot_round_trip_through_disk():
    pm = PersistenceManager()
    snap = snapshot()
    pm.save_session(snap)
    assert pm.load_session("s1").to_dict() == snap.to_dict()
    assert [s["session_id"] for s in pm.list_sessions()] == ["s1"]

    cid = pm.save_checkpoint(snap)
    assert pm.load_checkpoint(cid).turn_count == 3
    assert pm.load_session("missing") is None


def test_save_is_atomic_and_leaves_no_temp_files():
    pm = PersistenceManager()
    pm.save_session(snapshot())
    files = sorted(p.name for p in pm.sessions_dir.iterdir())
    assert files == ["s1.json"]
    assert oct(pm.sessions_dir.joinpath("s1.json").stat().st_mode & 0o777) == "0o600"


@pytest.mark.parametrize("bad_id", ["../../etc/passwd", "a/b", "", "x" * 200, "s1.json"])
def test_unsafe_ids_cannot_escape_the_data_folder(bad_id):
    pm = PersistenceManager()
    assert pm.load_session(bad_id) is None
    assert pm.load_checkpoint(bad_id) is None
    with pytest.raises(ValueError):
        pm.save_session(snapshot(bad_id))


def test_corrupt_session_file_is_skipped_in_listing():
    pm = PersistenceManager()
    pm.save_session(snapshot("good"))
    (pm.sessions_dir / "broken.json").write_text("{not json")
    assert [s["session_id"] for s in pm.list_sessions()] == ["good"]


async def compress_with(events):
    client = LLMClient(Config())

    async def fake(messages, tools=None, stream=True):
        for e in events:
            yield e

    client.chat_completion = fake
    cm = type("CM", (), {"get_messages": lambda self: [{"role": "user", "content": "a"}] * 4})()
    return await ChatCompactor(client).compress(cm)


async def test_compaction_returns_none_on_empty_summary():
    result = await compress_with(
        [StreamEvent(type=StreamEventType.MESSAGE_COMPLETE, text_delta=None, usage=TokenUsage(1, 1, 2))]
    )
    assert result == (None, None)


async def test_compaction_works_when_provider_omits_usage():
    summary, usage = await compress_with(
        [StreamEvent(type=StreamEventType.MESSAGE_COMPLETE, text_delta=TextDelta("S"), usage=None)]
    )
    assert summary == "S" and usage.total_tokens == 0


def test_count_tokens_falls_back_when_tokenizer_unavailable(monkeypatch):
    import tiktoken

    def offline(*a, **k):
        raise OSError("no network")

    get_tokenizer.cache_clear()
    monkeypatch.setattr(tiktoken, "encoding_for_model", offline)
    monkeypatch.setattr(tiktoken, "get_encoding", offline)
    try:
        assert count_tokens("abcdefgh" * 10, "some-model") == 20
    finally:
        get_tokenizer.cache_clear()
