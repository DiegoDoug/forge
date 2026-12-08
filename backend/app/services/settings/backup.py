"""Export/import a full backup of secrets + notes data as a single JSON bundle.

Secret values stay encrypted (PyNaCl ciphertext, base64-encoded) end to end —
a backup file is only useful to someone who also has ``FORGE_MASTER_KEY``.
This deliberately avoids swapping the live SQLite file on disk, which would
race with the running engine's open connections; instead it round-trips
through the same ORM writes normal requests use.
"""

from __future__ import annotations

import base64
import json
import logging
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import delete, select

from app.core.config import MAX_AGENT_EVENT_RETENTION_DAYS
from app.models.app_config import AppConfig
from app.models.base import utcnow
from app.models.note import Note
from app.models.secrets import Folder, Secret, SecretTagLink, SecretVersion, Tag

logger = logging.getLogger(__name__)

# 2 added ``settings`` (theme, agent_event_retention_days). Version 1
# bundles, which have none, still import and leave the settings alone.
BACKUP_VERSION = 2
SUPPORTED_VERSIONS = (1, 2)
THEME_MAX_LENGTH = 20  # app_config.theme


def _b64(blob: bytes | None) -> str | None:
    return base64.b64encode(blob).decode("ascii") if blob is not None else None


def _unb64(value: str | None) -> bytes | None:
    return base64.b64decode(value) if value is not None else None


def _parse_time(value: object) -> datetime | None:
    """An ISO timestamp from a bundle, in UTC; None (not an error) for a
    missing or malformed value."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _check_settings(settings: object) -> dict:
    """The bundle's ``settings``, checked before anything is replaced: only
    the keys it has are applied (a missing key leaves that setting alone).
    The route's schema refuses these first with a 422; this guards direct
    callers."""
    if settings is None:
        return {}
    if not isinstance(settings, dict):
        raise ValueError("backup settings must be an object")
    checked = {}
    if "theme" in settings:
        theme = settings["theme"]
        if not isinstance(theme, str) or not 0 < len(theme) <= THEME_MAX_LENGTH:
            raise ValueError(f"backup theme must be a string of 1 to {THEME_MAX_LENGTH} characters")
        checked["theme"] = theme
    if "agent_event_retention_days" in settings:
        days = settings["agent_event_retention_days"]
        if days is not None and (
            not isinstance(days, int) or isinstance(days, bool) or not 0 <= days <= MAX_AGENT_EVENT_RETENTION_DAYS
        ):
            raise ValueError(f"backup retention must be 0 to {MAX_AGENT_EVENT_RETENTION_DAYS} days, or null")
        checked["agent_event_retention_days"] = days
    return checked


async def export_backup(session: AsyncSession) -> dict:
    folders = (await session.execute(select(Folder))).scalars().all()
    tags = (await session.execute(select(Tag))).scalars().all()
    secrets = (await session.execute(select(Secret))).scalars().all()
    versions = (await session.execute(select(SecretVersion))).scalars().all()
    links = (await session.execute(select(SecretTagLink))).scalars().all()
    notes = (await session.execute(select(Note))).scalars().all()
    configs = (await session.execute(select(AppConfig))).scalars().all()
    config = configs[0] if configs else AppConfig(id=1)

    versions_by_secret: dict[str, list[SecretVersion]] = {}
    for v in versions:
        versions_by_secret.setdefault(v.secret_id, []).append(v)
    tags_by_secret: dict[str, list[str]] = {}
    for link in links:
        tags_by_secret.setdefault(link.secret_id, []).append(link.tag_id)

    # A theme the import would refuse (only storable through the API before
    # its length check) is left out, so the backup restores. The export says
    # so in ``warnings`` (shown by the Settings page) and in the log.
    warnings: list[str] = []
    theme_ok = bool(config.theme) and len(config.theme) <= THEME_MAX_LENGTH
    if config.theme and not theme_ok:
        warnings.append(
            f"The saved theme was left out: it is {len(config.theme)} characters, "
            f"over the {THEME_MAX_LENGTH} a backup can restore. Choose a theme again in Settings."
        )
        logger.warning("Backup export: %s", warnings[-1])
    return {
        "version": BACKUP_VERSION,
        "exported_at": utcnow().isoformat(),
        # Ignored on import.
        "warnings": warnings,
        # Instance settings the user chose. Never the master password hash
        # (a restore must not change the password) or setup timestamps.
        "settings": {
            **({"theme": config.theme} if theme_ok else {}),
            "agent_event_retention_days": config.agent_event_retention_days,
        },
        "folders": [{"id": f.id, "name": f.name, "parent_id": f.parent_id} for f in folders],
        "tags": [{"id": t.id, "name": t.name, "color": t.color} for t in tags],
        "secrets": [
            {
                "id": s.id,
                "name": s.name,
                "type": s.type,
                "folder_id": s.folder_id,
                "favorite": s.favorite,
                "encrypted_value": _b64(s.encrypted_value),
                "encrypted_metadata": _b64(s.encrypted_metadata),
                "tag_ids": tags_by_secret.get(s.id, []),
                # Agent access settings (no value, no grants). Restored turned
                # off: a backup carries no project, and agent access needs one.
                "agent_access": {
                    "allowed_hosts": json.loads(s.agent_allowed_hosts or "[]"),
                    "auth_style": s.agent_auth_style,
                    "auth_header": s.agent_auth_header,
                    "basic_role": s.agent_basic_role,
                    "basic_username": s.agent_basic_username,
                },
                "versions": [
                    {"id": v.id, "encrypted_value": _b64(v.encrypted_value), "created_at": v.created_at.isoformat()}
                    for v in versions_by_secret.get(s.id, [])
                ],
            }
            for s in secrets
        ],
        "notes": [
            {
                "id": n.id,
                "title": n.title,
                "content": n.content,
                "color": n.color,
                "pos_x": n.pos_x,
                "pos_y": n.pos_y,
                "width": n.width,
                "height": n.height,
                "pinned": n.pinned,
                "archived": n.archived,
                # Trashed notes are backed up as trashed, so a restore keeps
                # them restorable from the Trash (and purged on schedule).
                "deleted_at": n.deleted_at.isoformat() if n.deleted_at else None,
                "deleted_by_token_id": n.deleted_by_token_id,
            }
            for n in notes
        ],
    }


async def import_backup(session: AsyncSession, bundle: dict) -> dict:
    """Replaces secrets, folders, tags and notes with the bundle's, in one
    write transaction. Every secret is replaced and its grants go with it (the
    foreign key cascades), so live grants are first closed the normal way:
    a timeline event each, and a message for open approval cards.

    The bundle's ``settings`` (version 2) are checked first and applied in
    the same transaction; a version 1 bundle has none and leaves them alone."""
    from app.services.agent_sessions import service as agent_sessions

    settings = _check_settings(bundle.get("settings"))

    async with agent_sessions.write_transaction(session) as txn:
        for secret_id in (await session.execute(select(Secret.id))).scalars().all():
            await agent_sessions.revoke_grants_for_secret(session, txn, secret_id)
        await session.execute(delete(SecretTagLink))
        await session.execute(delete(SecretVersion))
        await session.execute(delete(Secret))
        await session.execute(delete(Tag))
        await session.execute(delete(Folder))
        await session.execute(delete(Note))

        for f in bundle.get("folders", []):
            session.add(Folder(id=f["id"], name=f["name"], parent_id=f.get("parent_id")))
        for t in bundle.get("tags", []):
            session.add(Tag(id=t["id"], name=t["name"], color=t.get("color", "#6366f1")))
        await session.flush()

        for s in bundle.get("secrets", []):
            secret = Secret(
                id=s["id"],
                name=s["name"],
                type=s["type"],
                folder_id=s.get("folder_id"),
                favorite=s.get("favorite", False),
                encrypted_value=_unb64(s["encrypted_value"]),
                encrypted_metadata=_unb64(s.get("encrypted_metadata")),
            )
            agent = s.get("agent_access") or {}
            if isinstance(agent, dict):
                hosts = agent.get("allowed_hosts") or []
                secret.agent_allowed_hosts = json.dumps(
                    [h for h in hosts if isinstance(h, str)][:20]
                )
                secret.agent_auth_style = agent.get("auth_style")
                secret.agent_auth_header = agent.get("auth_header")
                secret.agent_basic_role = agent.get("basic_role")
                secret.agent_basic_username = agent.get("basic_username")
            secret.agent_enabled = False  # needs a project, which a backup doesn't carry
            session.add(secret)
            for tag_id in s.get("tag_ids", []):
                session.add(SecretTagLink(secret_id=secret.id, tag_id=tag_id))
            for v in s.get("versions", []):
                session.add(SecretVersion(id=v["id"], secret_id=secret.id, encrypted_value=_unb64(v["encrypted_value"])))

        for n in bundle.get("notes", []):
            session.add(
                Note(
                    id=n["id"],
                    title=n.get("title", ""),
                    content=n.get("content", ""),
                    color=n.get("color", "#fde68a"),
                    pos_x=n.get("pos_x", 0),
                    pos_y=n.get("pos_y", 0),
                    width=n.get("width", 280),
                    height=n.get("height", 220),
                    pinned=n.get("pinned", False),
                    archived=n.get("archived", False),
                    deleted_at=_parse_time(n.get("deleted_at")),
                    deleted_by_token_id=n.get("deleted_by_token_id"),
                )
            )

        if settings:
            config = (await session.execute(select(AppConfig).where(AppConfig.id == 1))).scalar_one_or_none()
            if config is None:
                config = AppConfig(id=1)
            for key, value in settings.items():
                setattr(config, key, value)
            session.add(config)

    return {
        "settings": len(settings),
        "folders": len(bundle.get("folders", [])),
        "tags": len(bundle.get("tags", [])),
        "secrets": len(bundle.get("secrets", [])),
        "notes": len(bundle.get("notes", [])),
    }
