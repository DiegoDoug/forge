"""Migration 0012 (Agent Sessions v1).

Covers the eng review's D10 migration contract (existing tokens keep their
scopes and stay unbound; secrets stay non-grantable), the D20 one-live-
session-per-token index, the D34 commit-ordered ``seq``, grant deletion with
their secret, and that the upgrade path and a fresh install (0001's
create_all from the models) produce the same schema.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

BACKEND_DIR = Path(__file__).resolve().parent.parent

_NEW_TABLES = ("agent_sessions", "secret_grants", "agent_events")

# Hand-written DDL for the tables 0012 touches, as they were at 0011 (same
# approach as test_mcp_tokens_migration.py: only the tables under test).
_PRE_0012_DDL = (
    """CREATE TABLE projects (
        id VARCHAR NOT NULL PRIMARY KEY,
        name VARCHAR(200) NOT NULL
    )""",
    """CREATE TABLE mcp_tokens (
        id VARCHAR NOT NULL PRIMARY KEY,
        name VARCHAR(100) NOT NULL,
        token_hash VARCHAR NOT NULL,
        scopes VARCHAR NOT NULL,
        created_at DATETIME NOT NULL,
        last_used_at DATETIME,
        revoked_at DATETIME
    )""",
    "CREATE INDEX ix_mcp_tokens_token_hash ON mcp_tokens (token_hash)",
    """CREATE TABLE secrets (
        id VARCHAR NOT NULL PRIMARY KEY,
        name VARCHAR(200) NOT NULL,
        type VARCHAR NOT NULL,
        folder_id VARCHAR,
        project_id VARCHAR REFERENCES projects (id),
        encrypted_value BLOB NOT NULL,
        encrypted_metadata BLOB,
        favorite BOOLEAN NOT NULL,
        created_at DATETIME NOT NULL,
        updated_at DATETIME NOT NULL
    )""",
)

_SEED = (
    "INSERT INTO projects (id, name) VALUES ('p1', 'forge')",
    (
        "INSERT INTO mcp_tokens (id, name, token_hash, scopes, created_at) "
        "VALUES ('t1', 'laptop', 'hash1', 'forge:read forge:write', '2026-01-01')"
    ),
    (
        "INSERT INTO secrets (id, name, type, project_id, encrypted_value, favorite, created_at, updated_at) "
        "VALUES ('s1', 'GITHUB_TOKEN', 'api_key', 'p1', x'00', 0, '2026-01-01', '2026-01-01')"
    ),
)


def _alembic_config() -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return cfg


@contextmanager
def _temp_data_dir(prefix: str) -> Iterator[Path]:
    from app.core.config import get_settings

    previous = os.environ.get("FORGE_DATA_DIR")
    tmp_dir = tempfile.mkdtemp(prefix=prefix)
    os.environ["FORGE_DATA_DIR"] = tmp_dir
    get_settings.cache_clear()
    try:
        yield Path(tmp_dir) / "forge.db"
    finally:
        if previous is None:
            os.environ.pop("FORGE_DATA_DIR", None)
        else:
            os.environ["FORGE_DATA_DIR"] = previous
        get_settings.cache_clear()


def _engine(db_path: Path) -> sa.Engine:
    engine = sa.create_engine(f"sqlite:///{db_path}")

    @sa.event.listens_for(engine, "connect")
    def _fk_on(dbapi_connection, _):  # matches app/database/session.py
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    return engine


def _upgraded_from_0011(db_path: Path) -> Config:
    cfg = _alembic_config()
    engine = _engine(db_path)
    with engine.begin() as conn:
        for statement in (*_PRE_0012_DDL, *_SEED):
            conn.execute(sa.text(statement))
    engine.dispose()
    command.stamp(cfg, "0011")
    command.upgrade(cfg, "head")
    return cfg


def _schema(db_path: Path) -> dict[str, set[str]]:
    engine = _engine(db_path)
    inspector = sa.inspect(engine)
    tables = ("mcp_tokens", "secrets", *_NEW_TABLES)
    schema = {t: {c["name"] for c in inspector.get_columns(t)} for t in tables}
    engine.dispose()
    return schema


def _index(db_path: Path, table: str, name: str) -> dict | None:
    engine = _engine(db_path)
    indexes = {i["name"]: i for i in sa.inspect(engine).get_indexes(table)}
    engine.dispose()
    return indexes.get(name)


def _live_session_index_sql(db_path: Path) -> str:
    engine = _engine(db_path)
    with engine.connect() as conn:
        sql = conn.execute(
            sa.text(
                "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = 'uq_agent_sessions_live_token'"
            )
        ).scalar_one()
    engine.dispose()
    return " ".join(sql.split())


def test_existing_tokens_keep_scopes_and_stay_unbound_and_secrets_stay_off():
    with _temp_data_dir("forge-agent-migration-") as db_path:
        _upgraded_from_0011(db_path)
        engine = _engine(db_path)
        with engine.connect() as conn:
            token = conn.execute(
                sa.text(
                    "SELECT scopes, project_id, paused_at, revoked_at FROM mcp_tokens WHERE id = 't1'"
                )
            ).one()
            secret = conn.execute(
                sa.text(
                    "SELECT agent_enabled, agent_allowed_hosts, agent_auth_style, agent_auth_header, "
                    "agent_basic_role, agent_basic_username FROM secrets WHERE id = 's1'"
                )
            ).one()
        engine.dispose()

        assert token.scopes == "forge:read forge:write", (
            "an existing token must never gain forge:secrets"
        )
        assert token.project_id is None, "existing tokens stay unbound"
        assert token.paused_at is None
        assert token.revoked_at is None
        assert tuple(secret) == (0, "[]", None, None, None, None), (
            "agent access is off by default"
        )


def test_upgrade_path_and_fresh_install_build_the_same_schema():
    with _temp_data_dir("forge-agent-migration-upgrade-") as upgraded_db:
        _upgraded_from_0011(upgraded_db)
        upgraded = _schema(upgraded_db)
        upgraded_live_index = _live_session_index_sql(upgraded_db)
        upgraded_secret_index = _index(upgraded_db, "agent_events", "ix_agent_events_secret_seq")

    with _temp_data_dir("forge-agent-migration-fresh-") as fresh_db:
        command.upgrade(
            _alembic_config(), "head"
        )  # 0001 create_all, then 0002-0012 as no-ops
        fresh = _schema(fresh_db)
        fresh_live_index = _live_session_index_sql(fresh_db)
        seq_index = _index(fresh_db, "agent_events", "ix_agent_events_session_seq")
        fresh_secret_index = _index(fresh_db, "agent_events", "ix_agent_events_secret_seq")

    assert upgraded == fresh
    # "Recent agent use" on a secret's sheet reads events by secret, newest
    # first: both paths index it.
    for index in (upgraded_secret_index, fresh_secret_index):
        assert index is not None and index["column_names"] == ["secret_id", "seq"]
    assert {"project_id", "paused_at"} <= upgraded["mcp_tokens"]
    assert "seq" in upgraded["agent_events"]
    for sql in (upgraded_live_index, fresh_live_index):
        assert sql.startswith(
            "CREATE UNIQUE INDEX uq_agent_sessions_live_token ON agent_sessions"
        )
        assert sql.endswith("WHERE ended_at IS NULL")
    assert seq_index is not None and seq_index["column_names"] == ["session_id", "seq"]


def test_one_live_session_per_token_but_ended_sessions_do_not_count():
    with _temp_data_dir("forge-agent-migration-live-") as db_path:
        _upgraded_from_0011(db_path)
        engine = _engine(db_path)
        insert = sa.text(
            "INSERT INTO agent_sessions (id, project_id, mcp_token_id, client_name, started_at, last_seen_at, ended_at) "
            "VALUES (:id, 'p1', 't1', 'Claude Code', '2026-12-05', '2026-12-05', :ended_at)"
        )
        with engine.begin() as conn:
            conn.execute(insert, {"id": "a1", "ended_at": "2026-12-05"})
            conn.execute(insert, {"id": "a2", "ended_at": None})
        with pytest.raises(sa.exc.IntegrityError), engine.begin() as conn:
            conn.execute(insert, {"id": "a3", "ended_at": None})
        engine.dispose()


def test_event_seq_is_unique_and_grants_are_deleted_with_their_secret():
    with _temp_data_dir("forge-agent-migration-fk-") as db_path:
        _upgraded_from_0011(db_path)
        engine = _engine(db_path)
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO agent_sessions (id, project_id, mcp_token_id, client_name, started_at, last_seen_at) "
                    "VALUES ('a1', 'p1', 't1', 'Claude Code', '2026-12-05', '2026-12-05')"
                )
            )
            conn.execute(
                sa.text(
                    "INSERT INTO secret_grants (id, session_id, secret_id, status, method, host, reason, requested_at) "
                    "VALUES ('g1', 'a1', 's1', 'approved', 'POST', 'api.github.com', '', '2026-12-05')"
                )
            )
            conn.execute(
                sa.text(
                    "INSERT INTO agent_events (id, session_id, seq, type, created_at, grant_id, secret_id) "
                    "VALUES ('e1', 'a1', 1, 'grant_approved', '2026-12-05', 'g1', 's1')"
                )
            )
        with pytest.raises(sa.exc.IntegrityError), engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO agent_events (id, session_id, seq, type, created_at) "
                    "VALUES ('e2', 'a1', 1, 'http_call', '2026-12-05')"
                )
            )

        with engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM secrets WHERE id = 's1'"))
        with engine.connect() as conn:
            assert (
                conn.execute(sa.text("SELECT count(*) FROM secret_grants")).scalar_one()
                == 0
            )
            # The timeline outlives the secret and the grant it mentions.
            assert (
                conn.execute(sa.text("SELECT count(*) FROM agent_events")).scalar_one()
                == 1
            )
        engine.dispose()


def test_downgrade_revokes_bound_and_paused_tokens_instead_of_widening_them():
    """Before 0012 every token is unbound (cross-project). Dropping
    project_id would turn a project-bound token into one, and dropping
    paused_at would silently resume a token the user stopped: the downgrade
    revokes both kinds instead, and leaves plain unbound tokens alone."""
    with _temp_data_dir("forge-agent-migration-downgrade-") as db_path:
        cfg = _upgraded_from_0011(db_path)
        engine = _engine(db_path)
        with engine.begin() as conn:
            for token_id, project_id, paused in (
                ("t-bound", "p1", None),
                ("t-paused", None, "2026-12-01 00:00:00"),
            ):
                conn.execute(
                    sa.text(
                        "INSERT INTO mcp_tokens (id, name, token_hash, scopes, created_at, project_id, paused_at) "
                        "VALUES (:id, :id, :id, 'forge:read', '2026-12-01 00:00:00', :project, :paused)"
                    ),
                    {"id": token_id, "project": project_id, "paused": paused},
                )
        engine.dispose()

        command.downgrade(cfg, "0011")
        engine = _engine(db_path)
        with engine.connect() as conn:
            revoked = dict(
                conn.execute(sa.text("SELECT id, revoked_at FROM mcp_tokens")).all()
            )
        engine.dispose()
        assert revoked["t-bound"] is not None
        assert revoked["t-paused"] is not None
        assert revoked["t1"] is None


def test_downgrade_removes_only_0012_and_upgrade_again_is_clean():
    with _temp_data_dir("forge-agent-migration-cycle-") as db_path:
        cfg = _upgraded_from_0011(db_path)

        command.downgrade(cfg, "0011")
        engine = _engine(db_path)
        inspector = sa.inspect(engine)
        assert not set(_NEW_TABLES) & set(inspector.get_table_names())
        assert {c["name"] for c in inspector.get_columns("mcp_tokens")} == {
            "id",
            "name",
            "token_hash",
            "scopes",
            "created_at",
            "last_used_at",
            "revoked_at",
        }
        assert not any(
            c["name"].startswith("agent_") for c in inspector.get_columns("secrets")
        )
        with engine.connect() as conn:
            assert conn.execute(
                sa.text("SELECT scopes FROM mcp_tokens WHERE id = 't1'")
            ).scalar_one() == ("forge:read forge:write")
            assert (
                conn.execute(
                    sa.text("SELECT name FROM secrets WHERE id = 's1'")
                ).scalar_one()
                == "GITHUB_TOKEN"
            )
        engine.dispose()

        command.upgrade(cfg, "head")
        assert set(_NEW_TABLES) <= set(_schema(db_path))


def test_0013_indexes_created_at_on_both_paths_and_downgrades_cleanly():
    """The retention prune reads events by created_at
    (docs/designs/agent-tools-and-retention.md)."""
    with _temp_data_dir("forge-agent-migration-0013-") as upgraded_db:
        cfg = _upgraded_from_0011(upgraded_db)
        upgraded = _index(upgraded_db, "agent_events", "ix_agent_events_created_at")
        command.downgrade(cfg, "0012")
        after_downgrade = _index(upgraded_db, "agent_events", "ix_agent_events_created_at")
        command.upgrade(cfg, "head")
        again = _index(upgraded_db, "agent_events", "ix_agent_events_created_at")

    with _temp_data_dir("forge-agent-migration-0013-fresh-") as fresh_db:
        command.upgrade(_alembic_config(), "head")
        fresh = _index(fresh_db, "agent_events", "ix_agent_events_created_at")

    for index in (upgraded, again, fresh):
        assert index is not None and index["column_names"] == ["created_at"]
    assert after_downgrade is None
