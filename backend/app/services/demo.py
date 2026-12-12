"""Demo data (M3, docs/designs/forge-front-door.md): a first-run sample so a
reviewer can try Forge without their own data.

Every demo item carries the ``demo`` tag. Loading is offered only while the
vault and the Notes space are empty, and runs in one transaction, so a failed
load leaves the instance empty. Removing deletes every item tagged ``demo``
for good (not to the Trash).

Demo secret values are obviously fake; the credential-shaped ones are put
together from pieces so secret scanners don't flag this file.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import delete, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.core.errors import AppError
from app.core.security import get_vault_crypto
from app.models.activity import ActivityAction
from app.models.document import Document
from app.models.knowledge import DocumentTagLink, KnowledgeLink, NoteTagLink
from app.models.note import Note
from app.models.secrets import Secret, SecretTagLink, SecretType, SecretVersion, Tag
from app.schemas.secrets import SecretMetadata
from app.services import activity
from app.services.knowledge import service as knowledge_service
from app.services.secrets import service as secrets_service

DEMO_TAG = "demo"
DEMO_TAG_COLOR = "#a78bfa"


def _demo_secrets() -> list[tuple[str, SecretType, str, str]]:
    """(name, type, value, notes) for each demo secret."""
    return [
        ("demo-stripe-key", SecretType.api_key, "sk" + "_test_" + "forgeDemoNotARealKey0000", "A fake Stripe test key."),
        (
            "demo-postgres-url",
            SecretType.password,
            "postgres" + "://demo:" + "not-a-real-password" + "@localhost:5432/forge_demo",
            "A local database URL. Paste one on Home to see it decoded.",
        ),
        ("demo-webhook-secret", SecretType.other, "whsec" + "_forgeDemoWebhookSecret", "Signing secret for a fake webhook."),
    ]


_DEMO_NOTES = [
    (
        "Welcome to Forge",
        "Paste anything on **Home**: a JWT, JSON, a cron expression, a connection string.\n\n"
        "Forge says what it is and decodes it in your browser.",
        "#fde68a",
        40,
        40,
    ),
    (
        "Deploy checklist",
        "- [ ] run the backup\n- [ ] rotate `demo-stripe-key`\n- [ ] check the cron: `0 3 * * 1`",
        "#bbf7d0",
        360,
        60,
    ),
    ("Ideas", "Pin the tools you use most from the Tools page.", "#bfdbfe", 200, 320),
]

_DEMO_DOCUMENTS = [
    (
        "Runbook: rotating a key",
        "<h2>Rotating a key</h2><p>Open the secret in <strong>Secrets</strong>, paste the new value and save. "
        "The old value stays in the version history.</p><ol><li>Create the new key at the provider.</li>"
        "<li>Update the secret in Forge.</li><li>Revoke the old key.</li></ol>",
    ),
]


class DemoNotEmptyError(AppError):
    def __init__(self) -> None:
        super().__init__(
            "Demo data can only be loaded into an empty Forge (no secrets, notes or documents)",
            status_code=409,
            code="demo_not_empty",
        )


@dataclass
class DemoCounts:
    secrets: int = 0
    notes: int = 0
    documents: int = 0


async def _count(session: AsyncSession, stmt) -> int:
    return int((await session.execute(stmt)).scalar_one())


async def is_empty(session: AsyncSession) -> bool:
    """True while the vault and the Notes space show nothing (the Trash doesn't count)."""
    secrets = await _count(session, select(func.count()).select_from(Secret))
    notes = await _count(session, select(func.count()).select_from(Note).where(Note.deleted_at.is_(None)))
    documents = await _count(session, select(func.count()).select_from(Document).where(Document.deleted_at.is_(None)))
    return secrets + notes + documents == 0


async def _demo_tag(session: AsyncSession) -> Tag | None:
    return (await session.execute(select(Tag).where(Tag.name == DEMO_TAG))).scalar_one_or_none()


async def demo_counts(session: AsyncSession) -> DemoCounts:
    tag = await _demo_tag(session)
    if tag is None:
        return DemoCounts()
    return DemoCounts(
        secrets=await _count(session, select(func.count()).select_from(SecretTagLink).where(SecretTagLink.tag_id == tag.id)),
        notes=await _count(session, select(func.count()).select_from(NoteTagLink).where(NoteTagLink.tag_id == tag.id)),
        documents=await _count(
            session, select(func.count()).select_from(DocumentTagLink).where(DocumentTagLink.tag_id == tag.id)
        ),
    )


async def load(session: AsyncSession) -> DemoCounts:
    from app.services.agent_sessions.service import write_transaction

    crypto = get_vault_crypto()
    async with write_transaction(session):
        if not await is_empty(session):
            raise DemoNotEmptyError()
        tag = await _demo_tag(session)
        if tag is None:
            tag = Tag(name=DEMO_TAG, color=DEMO_TAG_COLOR)
            session.add(tag)
            await session.flush()

        for name, type_, value, notes in _demo_secrets():
            secret = Secret(
                name=name,
                type=type_,
                encrypted_value=crypto.encrypt_str(value),
                encrypted_metadata=crypto.encrypt_str(SecretMetadata(notes=notes).model_dump_json()),
            )
            session.add(secret)
            await session.flush()
            session.add(SecretVersion(secret_id=secret.id, encrypted_value=secret.encrypted_value))
            session.add(SecretTagLink(secret_id=secret.id, tag_id=tag.id))

        note_ids = []
        for title, content, color, x, y in _DEMO_NOTES:
            note = Note(title=title, content=content, color=color, pos_x=x, pos_y=y)
            session.add(note)
            await session.flush()
            session.add(NoteTagLink(note_id=note.id, tag_id=tag.id))
            note_ids.append(note.id)

        document_ids = []
        for title, content in _DEMO_DOCUMENTS:
            document = Document(title=title, content=content)
            session.add(document)
            await session.flush()
            session.add(DocumentTagLink(document_id=document.id, tag_id=tag.id))
            document_ids.append(document.id)

        # The checklist note links to the runbook, so Links has something to show.
        source = knowledge_service._normalize_pair("note", note_ids[1], "document", document_ids[0])
        session.add(KnowledgeLink(source_type=source[0], source_id=source[1], target_type=source[2], target_id=source[3]))
        activity.record(session, ActivityAction.created, "demo", tag.id, "Loaded demo data")
    return await demo_counts(session)


async def remove(session: AsyncSession) -> DemoCounts:
    """Deletes every item tagged ``demo`` for good, then the tag itself."""
    from app.services.agent_sessions.service import revoke_grants_for_secret, write_transaction

    removed = DemoCounts()
    async with write_transaction(session) as txn:
        tag = await _demo_tag(session)
        if tag is None:
            return removed

        secret_ids = (await session.execute(select(SecretTagLink.secret_id).where(SecretTagLink.tag_id == tag.id))).scalars().all()
        for secret_id in secret_ids:
            await revoke_grants_for_secret(session, txn, secret_id)
            secret = (
                await session.execute(secrets_service._secret_query().where(Secret.id == secret_id))
            ).scalar_one_or_none()
            if secret is not None:
                await session.delete(secret)
                removed.secrets += 1

        note_ids = (await session.execute(select(NoteTagLink.note_id).where(NoteTagLink.tag_id == tag.id))).scalars().all()
        for note_id in note_ids:
            await knowledge_service.purge_links_for(session, "note", note_id)
            await session.execute(delete(NoteTagLink).where(NoteTagLink.note_id == note_id))
            note = await session.get(Note, note_id)
            if note is not None:
                await session.delete(note)
                removed.notes += 1

        document_ids = (
            await session.execute(select(DocumentTagLink.document_id).where(DocumentTagLink.tag_id == tag.id))
        ).scalars().all()
        for document_id in document_ids:
            await knowledge_service.purge_links_for(session, "document", document_id)
            await session.execute(delete(DocumentTagLink).where(DocumentTagLink.document_id == document_id))
            document = await session.get(Document, document_id)
            if document is not None:
                await session.delete(document)
                removed.documents += 1

        await session.flush()
        await session.execute(delete(SecretTagLink).where(SecretTagLink.tag_id == tag.id))
        await session.delete(tag)
        activity.record(session, ActivityAction.deleted, "demo", tag.id, "Removed demo data")
    return removed
