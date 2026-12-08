"""Agent timeline retention (docs/designs/agent-tools-and-retention.md).

``prune_agent_events`` with injected time, the retention setting's range,
and the sweeper's prune cadence driven by a fake clock. A file-backed SQLite
database with the app's pragmas (WAL, foreign keys), as in
test_agent_sessions_service.py, so ``BEGIN IMMEDIATE`` behaves as in
production.
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import event, func, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

from app.core.config import Settings
from app.models import *  # noqa: F401,F403 (register every table)
from app.models.agent_session import AgentEvent, AgentSession
from app.models.base import utcnow
from app.schemas.projects import ProjectCreateIn
from app.services.agent_sessions import service as broker
from app.services.mcp import tokens as tokens_service
from app.services.projects import service as projects_service


@pytest.fixture
async def sm():
    tmp = Path(tempfile.mkdtemp(prefix="forge-retention-test-"))
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp / 'forge.db'}")

    @event.listens_for(engine.sync_engine, "connect")
    def _pragmas(dbapi_connection, _):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _token(sm) -> str:
    async with sm() as db:
        project, _ = await projects_service.create_project(db, ProjectCreateIn(name="forge"))
    async with sm() as db:
        token, _ = await tokens_service.issue(db, name="agent", scopes=["forge:read"], project_id=project.id)
        return token.id


async def _events(sm, token_id: str, count: int) -> list[int]:
    seqs = []
    for _ in range(count):
        async with sm() as db:
            seqs.append((await broker.record_tool_event(db, token_id, "search")).seq)
    return seqs


async def _age(sm, seqs: list[int], days: float) -> None:
    """Backdates events: created_at is set by add_event, so tests move it."""
    async with sm() as db:
        await db.execute(
            update(AgentEvent).where(AgentEvent.seq.in_(seqs)).values(created_at=utcnow() - timedelta(days=days))
        )
        await db.commit()


async def _seqs(sm) -> list[int]:
    """The "search" events left (the session's own session_bound event,
    written when the session starts, is left out)."""
    async with sm() as db:
        rows = await db.execute(select(AgentEvent.seq).where(AgentEvent.type == "search").order_by(AgentEvent.seq))
        return list(rows.scalars())


async def _prune(sm, days: int, **kwargs) -> int:
    async with sm() as db:
        return await broker.prune_agent_events(db, utcnow(), retention_days=days, **kwargs)


async def test_add_event_writes_created_at(sm):
    token = await _token(sm)
    before = utcnow()
    await _events(sm, token, 1)
    async with sm() as db:
        created = (await db.execute(select(AgentEvent.created_at).where(AgentEvent.type == "search"))).scalar_one()
    assert abs(created.replace(tzinfo=None) - before.replace(tzinfo=None)) < timedelta(minutes=1)


async def test_prune_deletes_only_events_past_the_cutoff(sm, caplog):
    token = await _token(sm)
    old = await _events(sm, token, 3)
    new = await _events(sm, token, 2)
    await _age(sm, old, days=91)
    await _age(sm, new[:1], days=89)
    with caplog.at_level(logging.INFO, logger="forge.agent_sessions"):
        assert await _prune(sm, 90) == 3
    assert await _seqs(sm) == new
    assert any("Pruned 3 agent timeline events" in r.getMessage() for r in caplog.records)
    # Sessions stay: an old session's timeline simply starts later.
    async with sm() as db:
        assert (await db.execute(select(func.count()).select_from(AgentSession))).scalar_one() == 1


async def test_prune_logs_nothing_when_nothing_is_deleted(sm, caplog):
    token = await _token(sm)
    await _events(sm, token, 2)
    with caplog.at_level(logging.INFO, logger="forge.agent_sessions"):
        assert await _prune(sm, 90) == 0
    assert not [r for r in caplog.records if "Pruned" in r.getMessage()]


async def test_highest_seq_survives_and_numbering_continues(sm):
    token = await _token(sm)
    seqs = await _events(sm, token, 4)
    await _age(sm, seqs, days=400)
    assert await _prune(sm, 90) == 3
    assert await _seqs(sm) == [seqs[-1]]
    # The next event is still max + 1, never a reused number.
    assert await _events(sm, token, 1) == [seqs[-1] + 1]


async def test_zero_days_keeps_everything(sm):
    token = await _token(sm)
    seqs = await _events(sm, token, 3)
    await _age(sm, seqs, days=10_000)
    assert await _prune(sm, 0) == 0
    assert await _seqs(sm) == seqs


async def test_prune_runs_in_batches(sm):
    """12,000 old rows go in three 5,000-row write transactions."""
    token = await _token(sm)
    await _events(sm, token, 1)
    async with sm() as db:
        session_id = (await db.execute(select(AgentSession.id))).scalar_one()
        old = utcnow() - timedelta(days=200)
        db.add_all(
            AgentEvent(session_id=session_id, seq=1000 + i, type="search", created_at=old) for i in range(12_000)
        )
        await db.commit()
    transactions = 0
    real = broker.write_transaction

    def counting(db):
        nonlocal transactions
        transactions += 1
        return real(db)

    broker.write_transaction = counting
    try:
        assert await _prune(sm, 90) == 11_999  # the highest-seq row stays
    finally:
        broker.write_transaction = real
    assert transactions == 3
    assert await _seqs(sm) == [2, 1000 + 11_999]


async def test_prune_interleaved_with_new_events_keeps_seq_order(sm):
    token = await _token(sm)
    seqs = await _events(sm, token, 30)
    await _age(sm, seqs, days=200)

    async def writer():
        return await _events(sm, token, 10)

    pruned, added = await asyncio.gather(_prune(sm, 90, batch_size=7), writer())
    remaining = await _seqs(sm)
    assert set(added) <= set(remaining)
    assert added == list(range(seqs[-1] + 1, seqs[-1] + 11))
    assert pruned >= 29


@pytest.mark.parametrize("value,expected", [("0", 0), ("90", 90), ("36500", 36500), (" 7 ", 7)])
def test_retention_setting_accepts_the_range(monkeypatch, value, expected):
    monkeypatch.setenv("FORGE_AGENT_EVENT_RETENTION_DAYS", value)
    assert Settings(_env_file=None).agent_event_retention_days == expected


def test_retention_setting_defaults_to_90(monkeypatch):
    monkeypatch.delenv("FORGE_AGENT_EVENT_RETENTION_DAYS", raising=False)
    assert Settings(_env_file=None).agent_event_retention_days == 90


@pytest.mark.parametrize("value", ["-1", "36501", "ninety", "1.5", ""])
def test_retention_setting_rejects_bad_values_by_name(monkeypatch, value):
    monkeypatch.setenv("FORGE_AGENT_EVENT_RETENTION_DAYS", value)
    with pytest.raises(ValidationError) as caught:
        Settings(_env_file=None)
    message = str(caught.value)
    assert "FORGE_AGENT_EVENT_RETENTION_DAYS" in message
    assert "0 to 36500" in message
    assert repr(value) in message


def _fixed_days(days: int):
    """Stands in for the broker's ``_retention_days(db)`` (the saved
    Settings value, else the env default)."""

    async def read(db):
        return days

    return read


async def test_sweeper_prunes_after_the_startup_delay_then_hourly(monkeypatch):
    """Driven by a fake clock: the sweep loop runs every tick, the prune at
    60s and then not again until an hour later."""
    now = [0.0]
    prunes: list[float] = []
    ticks = 0

    async def fake_expire(db):
        nonlocal ticks
        ticks += 1
        now[0] += 30.0  # each sweep tick advances 30s
        if ticks >= 250:
            raise asyncio.CancelledError

    async def fake_prune(db, at, *, retention_days):
        prunes.append(now[0])
        return 0

    class _Db:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(broker, "expire_due", fake_expire)
    monkeypatch.setattr(broker, "prune_agent_events", fake_prune)
    monkeypatch.setattr(broker, "_retention_days", _fixed_days(90))
    with pytest.raises(asyncio.CancelledError):
        await broker.run_expiry_sweeper(_Db, interval_seconds=0, clock=lambda: now[0])
    # 250 ticks of 30s = 7,500s: at 60s, then 3,660s, then 7,260s.
    assert prunes == [60.0, 3660.0, 7260.0]


async def test_sweeper_logs_a_failed_prune_and_keeps_going(monkeypatch, caplog):
    # Extended by /gstack-ship test coverage audit (trash purge on the same cadence).
    # Value: protects=the sweeper (purge_expired's only production caller) purges the trash hourly,
    # even when the timeline prune fails, and a failed purge is logged, not fatal; fails_when=the
    # purge call is dropped, gated on a good prune, or its error escapes the loop; why_new=no test
    # drives the sweeper's trash purge; seam=none; no_claim=what purge_expired deletes (fake
    # purge here; test_trash.py covers the purge itself)
    from app.services.trash import service as trash_service

    now = [0.0]
    calls = 0
    trash_purges: list[float] = []

    async def broken_trash_purge(db, at):
        trash_purges.append(now[0])
        raise RuntimeError("trash disk full")

    async def fake_expire(db):
        now[0] += 100.0
        if now[0] > 8000:
            raise asyncio.CancelledError

    async def broken_prune(db, at, *, retention_days):
        nonlocal calls
        calls += 1
        raise RuntimeError("disk full")

    class _Db:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(broker, "expire_due", fake_expire)
    monkeypatch.setattr(broker, "prune_agent_events", broken_prune)
    monkeypatch.setattr(broker, "_retention_days", _fixed_days(30))
    monkeypatch.setattr(trash_service, "purge_expired", broken_trash_purge)
    with caplog.at_level(logging.ERROR, logger="forge.agent_sessions"), pytest.raises(asyncio.CancelledError):
        await broker.run_expiry_sweeper(_Db, interval_seconds=0, clock=lambda: now[0])
    assert calls == 3  # 100s, 3,700s, 7,300s: retried hourly, not every tick
    failures = [r for r in caplog.records if "prune failed" in r.getMessage()]
    assert len(failures) == 3 and "cutoff" in failures[0].getMessage()
    # The trash is purged on the same hourly cadence, a failed prune doesn't
    # skip it, and its own failure is logged without stopping the loop.
    assert trash_purges == [100.0, 3700.0, 7300.0]
    assert len([r for r in caplog.records if "Trash purge failed" in r.getMessage()]) == 3


async def test_prune_pauses_between_batches_and_caps_each_run(sm, monkeypatch):
    """Review finding: back-to-back batches could starve other writers on a
    large backlog. Each run yields between batches and stops after
    max_batches; the rest goes on the next run."""
    token = await _token(sm)
    seqs = await _events(sm, token, 51)
    await _age(sm, seqs, days=200)
    pauses: list[float] = []
    real_sleep = asyncio.sleep

    async def recording_sleep(seconds, *args, **kwargs):
        pauses.append(seconds)
        # The pause must come after the batch committed: another connection
        # can take the write lock right now, without waiting.
        async with sm() as other:
            await other.execute(text("PRAGMA busy_timeout = 0"))
            await other.execute(text("BEGIN IMMEDIATE"))
            await other.rollback()
        return await real_sleep(0)

    monkeypatch.setattr(broker.asyncio, "sleep", recording_sleep)
    assert await _prune(sm, 90, batch_size=10, max_batches=2) == 20
    assert len(pauses) == 1 and pauses[0] > 0
    assert len(await _seqs(sm)) == 31
    assert await _prune(sm, 90, batch_size=10, max_batches=10) == 30  # the highest-seq row stays
    assert await _seqs(sm) == [seqs[-1]]


async def test_prune_compares_add_event_timestamps_in_sql(sm):
    """created_at exactly as add_event wrote it, compared with the cutoff in
    SQL (not backdated by the test)."""
    token = await _token(sm)
    seqs = await _events(sm, token, 3)
    written = utcnow()
    async with sm() as db:
        # Five minutes before the boundary nothing is old enough...
        early = written + timedelta(days=90) - timedelta(minutes=5)
        assert await broker.prune_agent_events(db, early, retention_days=90) == 0
    async with sm() as db:
        # ...a few seconds past it, everything but the top row is.
        late = written + timedelta(days=90) + timedelta(seconds=30)
        removed = await broker.prune_agent_events(db, late, retention_days=90)
    assert removed == 3  # session_bound + the two older searches; the top row stays
    assert await _seqs(sm) == [seqs[-1]]


async def test_add_event_waits_for_a_prune_batch_and_never_reuses_a_seq(sm):
    """Forces the interleave: the writer starts while a prune batch holds the
    write lock (paused mid-batch), and must land after it with max+1."""
    token = await _token(sm)
    seqs = await _events(sm, token, 20)
    await _age(sm, seqs, days=200)
    in_batch = asyncio.Event()
    release = asyncio.Event()
    real = broker.write_transaction

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def pausing(db):
        async with real(db) as txn:
            yield txn
            if not in_batch.is_set():
                in_batch.set()
                await release.wait()

    broker.write_transaction = pausing
    try:
        prune = asyncio.create_task(_prune(sm, 90, batch_size=5))
        await in_batch.wait()
        writer = asyncio.create_task(_events(sm, token, 1))
        await asyncio.sleep(0.2)
        assert not writer.done(), "the writer must wait for the batch's lock"
        release.set()
        pruned, added = await prune, await writer
    finally:
        broker.write_transaction = real
    assert added == [seqs[-1] + 1]
    remaining = await _seqs(sm)
    assert added[0] in remaining and len(set(remaining)) == len(remaining)
    assert pruned >= 19
