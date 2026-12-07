"""Running a prompt against a project's default model.

Kept out of ``projects.service`` on purpose (eng review D12): that module is
imported by the MCP server, and this one reaches the model-playground
credentials, which decrypt provider keys with the vault key. Only the REST
route imports this module, so the vault stays outside the MCP import
closure (tests/test_mcp_tools_static_checks.py)."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.model_playground import PlaygroundRun
from app.services.model_playground import runs as model_playground_runs
from app.services.model_playground.runs import RunTarget
from app.services.projects.service import _get_or_404


async def run_project_prompt(session: AsyncSession, project_id: str, prompt: str) -> PlaygroundRun:
    project = await _get_or_404(session, project_id)
    if not project.default_provider or not project.default_model:
        raise AppError(
            "Project has no default AI provider/model configured",
            status_code=400,
            code="project_ai_not_configured",
        )

    run = await model_playground_runs.create_run(
        session,
        prompt=prompt,
        targets=[RunTarget(provider=project.default_provider, model=project.default_model)],
    )
    run.project_id = project_id
    session.add(run)
    await session.commit()
    # refresh() would expire `results` and force a lazy-load outside of an
    # async context on the next access - re-fetch with the eager-loaded
    # query create_run/get_run already use instead.
    return await model_playground_runs.get_run(session, run.id)
