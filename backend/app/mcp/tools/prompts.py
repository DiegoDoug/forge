"""forge_list_prompts, forge_get_prompt (Agent Sessions v1, "MCP surface
(v1)"). Read-only access to the Prompt Studio prompts of a project-bound
token's project, through services/prompt_studio like the REST routes. Both
need a project-bound token and forge:read; prompts in other projects and
unscoped prompts behave as not found (Invariant 4). forge_get_prompt records
a ``prompt_fetched`` event on the session timeline."""

from __future__ import annotations

import json

from mcp.server.mcpserver import Context, MCPServer

from app.mcp.auth import require_scope
from app.mcp.tools._common import check_item_project, current_scope, record_bound_event, require_bound, tool_session
from app.models.prompt_studio import Prompt
from app.services.prompt_studio import service as prompt_studio_service


def _prompt_summary(prompt: Prompt) -> dict:
    return {
        "id": prompt.id,
        "name": prompt.name,
        "description": prompt.description,
        "project_id": prompt.project_id,
        "tags": json.loads(prompt.tags_json),
        "variables": json.loads(prompt.variables_json),
        "version_number": prompt.version_number,
        "updated_at": prompt.updated_at,
    }


def register(server: MCPServer) -> None:
    @server.tool(
        name="forge_list_prompts",
        description=(
            "List the Prompt Studio prompts saved in this token's project: id, name, "
            "description, tags, variables and version. Use forge_get_prompt for a prompt's "
            "body. Needs a project-bound token."
        ),
    )
    async def forge_list_prompts(ctx: Context) -> list[dict]:
        async with tool_session() as session:
            scope = await current_scope(ctx, session)
            project_id = require_bound(scope)
            require_scope(scope, "forge:read")
            prompts = await prompt_studio_service.list_prompts(session, project_id=project_id)
            return [_prompt_summary(p) for p in prompts]

    @server.tool(
        name="forge_get_prompt",
        description=(
            "Get one Prompt Studio prompt from this token's project by id, including its body. "
            "Placeholders in the body look like $name and are listed in variables. Needs a "
            "project-bound token."
        ),
    )
    async def forge_get_prompt(ctx: Context, prompt_id: str) -> dict:
        async with tool_session() as session:
            scope = await current_scope(ctx, session)
            require_bound(scope)
            require_scope(scope, "forge:read")
            prompt = await prompt_studio_service.get(session, prompt_id)
            check_item_project(scope, prompt.project_id, "Prompt not found")
            result = {**_prompt_summary(prompt), "body": prompt.body, "created_at": prompt.created_at}
            await record_bound_event(session, scope, "prompt_fetched", ref_type="prompt", ref_id=prompt.id)
            return result
