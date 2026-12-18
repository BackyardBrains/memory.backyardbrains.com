"""MCP adapter for the Memory API. Exposes resources, prompts, and tools to LLM clients."""

import os
from typing import Optional

import httpx
from fastmcp import FastMCP
from fastmcp.server.dependencies import get_http_request

# Memory API base URL (e.g., http://127.0.0.1:8002 when API runs there)
MEMORY_API_URL = os.getenv("MEMORY_API_URL", "http://127.0.0.1:8002")
# API key for MCP->API calls (format: sk_byb_{user_id}_...)
MEMORY_API_KEY = os.getenv("MEMORY_API_KEY", "")


def _api_headers() -> dict:
    try:
        request = get_http_request()
    except RuntimeError:
        key = MEMORY_API_KEY  # Explicit credential for local stdio clients.
    else:
        key = request.headers.get("x-api-key", "")
    if not key:
        raise ValueError("Memory API authentication required: provide X-API-Key")
    return {"X-API-Key": key, "Content-Type": "application/json"}


def _source_message_ids(value: Optional[str]) -> list[str] | None:
    if not value:
        return None
    ids = [item.strip() for item in value.split(",") if item.strip()]
    return ids or None


mcp = FastMCP(
    name="Memory MCP",
    instructions=(
        "BYB Shared Memory is Greg Gage's memory for Backyard Brains and his family. In any conversation "
        "with Greg, call byb_memory_brief with his request BEFORE you answer or act, even when the request "
        "looks simple. It returns his standing rules, his vocabulary and the records that match the request, "
        "in a few kilobytes. Apply them and cite the capture IDs you used. Related evidence is not proof of an answer. "
        "If the call fails or its status is not ok, say so; do not answer as if memory had been read. "
        "byb_memory_context returns every active rule in full (hundreds of kilobytes without a project_slug); "
        "use it for deep work on one project, or when your instructions require the complete rule packet. "
        "Use byb_memory_feedback only for actual use or observed misses; loading context is not compliance. "
        "Use byb_memory_search for canonical recall and "
        "byb_memory_capture_verified for durable user memory. Use byb_memory_patch_capture "
        "or byb_memory_delete_capture to correct, supersede, retract, or tombstone stale "
        "captures with a reason and source message IDs. Do not claim a note was saved "
        "unless the verified capture tool reports verified=true."
    ),
)


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@mcp.tool
def search_memory(
    query: str = "",
    limit: int = 10,
    project_slug: Optional[str] = None,
) -> str:
    """Legacy alias for BYB Shared Memory search. Prefer byb_memory_search."""
    return byb_memory_search(query=query, limit=limit, project_slug=project_slug)


@mcp.tool
def byb_memory_search(
    query: str = "",
    limit: int = 10,
    project_slug: Optional[str] = None,
) -> str:
    """Search canonical BYB Shared Memory with exact, lexical, then semantic ranking."""
    params = {"q": query, "limit": limit}
    if project_slug:
        params["project_slug"] = project_slug
    r = httpx.get(
        f"{MEMORY_API_URL}/v1/search",
        params=params,
        headers=_api_headers(),
        timeout=30.0,
    )
    r.raise_for_status()
    data = r.json()
    if isinstance(data, list):
        return "\n".join(
            f"- [{c.get('created_at', '')}] system={c.get('memory_system', 'BYB Shared Memory')} "
            f"match={c.get('match_type', 'unknown')} source={c.get('source', 'unknown')} "
            f"id={c.get('capture_id', c.get('id', '?'))} {c.get('content') or c.get('raw_content', '')}"
            for c in data
        )
    return str(data)


@mcp.tool
def capture_note(raw_content: str, source: str = "mcp") -> str:
    """Legacy alias for verified BYB Shared Memory capture. Prefer byb_memory_capture_verified."""
    return byb_memory_capture_verified(raw_content=raw_content, source=source)


@mcp.tool
def byb_memory_rules(project_slug: Optional[str] = None) -> str:
    """Load active standing and project instructions, including older corrections."""
    r = httpx.get(f"{MEMORY_API_URL}/v1/rules", params={"project_slug": project_slug} if project_slug else {}, headers=_api_headers(), timeout=30.0)
    r.raise_for_status()
    import json
    return json.dumps(r.json())


@mcp.tool
def byb_memory_context(query: str = '', project_slug: Optional[str] = None, client: str = 'memory-mcp') -> str:
    """Start work with all applicable active rules and up to five source-linked evidence excerpts."""
    import json
    params={'q':query,'client':client}
    if project_slug:params['project_slug']=project_slug
    r=httpx.get(f'{MEMORY_API_URL}/v1/context',params=params,headers=_api_headers(),timeout=30.0)
    r.raise_for_status()
    return json.dumps(r.json())


@mcp.tool
def byb_memory_brief(query: str = '', project_slug: Optional[str] = None, client: str = 'memory-mcp') -> str:
    """Call this first in a chat, with the user's request as the query. Returns Greg's standing rules
    and his vocabulary whole, plus excerpts of the rules and records that match the request, in a few
    kilobytes. It is not the complete rule list; byb_memory_context is."""
    import json
    params={'q':query,'client':client}
    if project_slug:params['project_slug']=project_slug
    r=httpx.get(f'{MEMORY_API_URL}/v1/brief',params=params,headers=_api_headers(),timeout=30.0)
    r.raise_for_status()
    return json.dumps(r.json())


@mcp.tool
def byb_memory_feedback(context_id: str, outcome: str, capture_ids: list[int] | None = None) -> str:
    """Report observed used/missed/stale/irrelevant/user_repeated/abstained; never infer use from fetching."""
    import json
    r=httpx.post(f'{MEMORY_API_URL}/v1/feedback',json=dict(context_id=context_id,outcome=outcome,
                 capture_ids=capture_ids or []),headers=_api_headers(),timeout=30.0)
    r.raise_for_status()
    return json.dumps(r.json())


@mcp.tool
def byb_memory_capture_verified(raw_content: str, source: str = "mcp",
                               source_event_id: Optional[str] = None,
                               event_type: Optional[str] = None,
                               idempotency_key: Optional[str] = None,
                               observed_at: Optional[str] = None,
                               project_slug: Optional[str] = None,
                               memory_visibility: Optional[str] = None) -> str:
    """Save and verify a durable note. Use event IDs for distinct observations and retry keys for retries."""
    payload = {"raw_content": raw_content, "source": source}
    for name, value in (("source_event_id", source_event_id), ("event_type", event_type),
                        ("idempotency_key", idempotency_key), ("observed_at", observed_at),
                        ("project_slug", project_slug), ("memory_visibility", memory_visibility)):
        if value is not None:
            payload[name] = value
    r = httpx.post(
        f"{MEMORY_API_URL}/v1/captures",
        params={"sync": "true"},
        json=payload,
        headers=_api_headers(),
        timeout=60.0,
    )
    r.raise_for_status()
    out = r.json()
    capture_id = out.get("capture_id") or out.get("id") or "?"
    if out.get("memory_status", "active") != "active":
        return f"Existing capture {capture_id} is {out.get('memory_status')}; no new capture created. Replacement: {out.get('superseded_by_capture_id')}."
    if out.get("verified"):
        return f"Captured and verified in BYB Shared Memory (id={capture_id})."
    if out.get("indexed"):
        return f"Stored and indexed in BYB Shared Memory, but read-back verification failed (id={capture_id}). Do not rely on this memory yet."
    return f"Stored raw capture in BYB Shared Memory, but it is not searchable yet (id={capture_id})."


@mcp.tool
def byb_memory_get_capture(capture_id: int) -> str:
    """Get a BYB Shared Memory capture by exact capture ID."""
    r = httpx.get(
        f"{MEMORY_API_URL}/v1/captures/{capture_id}",
        headers=_api_headers(),
        timeout=30.0,
    )
    r.raise_for_status()
    return str(r.json())


@mcp.tool
def byb_memory_patch_capture(
    capture_id: int,
    reason: str,
    raw_content: Optional[str] = None,
    memory_status: Optional[str] = None,
    superseded_by_capture_id: Optional[int] = None,
    source_message_ids_csv: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    expected_revision: Optional[int] = None,
) -> str:
    """Correct or supersede a BYB Shared Memory capture with revision history."""
    payload = {"revision_reason": reason}
    if raw_content is not None:
        payload["raw_content"] = raw_content
    if memory_status is not None:
        payload["memory_status"] = memory_status
    if superseded_by_capture_id is not None:
        payload["superseded_by_capture_id"] = superseded_by_capture_id
    source_ids = _source_message_ids(source_message_ids_csv)
    if source_ids:
        payload["source_message_ids"] = source_ids
    if idempotency_key:
        payload["idempotency_key"] = idempotency_key
    if expected_revision is not None:
        payload["expected_revision"] = expected_revision
    r = httpx.patch(
        f"{MEMORY_API_URL}/v1/captures/{capture_id}",
        json=payload,
        headers=_api_headers(),
        timeout=60.0,
    )
    r.raise_for_status()
    out = r.json()
    return (
        f"Capture {capture_id} revised: status={out.get('memory_status')} "
        f"revision={out.get('revision')} revision_id={out.get('revision_id')}"
    )


@mcp.tool
def byb_memory_delete_capture(
    capture_id: int,
    reason: str,
    source_message_ids_csv: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    expected_revision: Optional[int] = None,
) -> str:
    """Soft-delete a BYB Shared Memory capture with a tombstone reason."""
    payload = {"reason": reason}
    source_ids = _source_message_ids(source_message_ids_csv)
    if source_ids:
        payload["source_message_ids"] = source_ids
    if idempotency_key:
        payload["idempotency_key"] = idempotency_key
    if expected_revision is not None:
        payload["expected_revision"] = expected_revision
    r = httpx.request(
        "DELETE",
        f"{MEMORY_API_URL}/v1/captures/{capture_id}",
        json=payload,
        headers=_api_headers(),
        timeout=30.0,
    )
    r.raise_for_status()
    out = r.json()
    return (
        f"Capture {capture_id} soft-deleted: status={out.get('memory_status')} "
        f"revision={out.get('revision')} revision_id={out.get('revision_id')}"
    )


@mcp.tool
def byb_memory_get_tasks(
    project_slug: Optional[str] = None,
    status: Optional[str] = None,
    include_complete: bool = True,
    today_eligible: bool = False,
    limit: int = 50,
) -> str:
    """List canonical BYB Shared Memory tasks."""
    params = {"include_complete": include_complete, "today_eligible": today_eligible, "limit": limit}
    if project_slug:
        params["project_slug"] = project_slug
    if status:
        params["status"] = status
    r = httpx.get(f"{MEMORY_API_URL}/v1/tasks", params=params, headers=_api_headers(), timeout=30.0)
    r.raise_for_status()
    return str(r.json())


@mcp.tool
def byb_memory_get_projects(state: str | None = None, include_closed: bool = False) -> str:
    """List canonical BYB Shared Memory projects. Defaults to active/open projects."""
    params = {}
    if state:
        params["state"] = state
    if include_closed:
        params["include_closed"] = "true"
    r = httpx.get(f"{MEMORY_API_URL}/v1/projects", params=params, headers=_api_headers(), timeout=30.0)
    r.raise_for_status()
    return str(r.json())


@mcp.tool
def byb_memory_patch_task(task_id: int, status: str) -> str:
    """Patch a canonical BYB Shared Memory task status."""
    return set_task_status(task_id=task_id, status=status)


@mcp.tool
def byb_memory_audit(limit: int = 20) -> str:
    """Return lightweight BYB Shared Memory health and recent capture audit data."""
    health = httpx.get(f"{MEMORY_API_URL}/health", headers=_api_headers(), timeout=30.0)
    health.raise_for_status()
    recent = httpx.get(
        f"{MEMORY_API_URL}/v1/search",
        params={"q": "", "limit": max(1, min(limit, 50))},
        headers=_api_headers(),
        timeout=30.0,
    )
    recent.raise_for_status()
    return str({"health": health.json(), "recent": recent.json()})


@mcp.tool
def upsert_task(
    description: str,
    status: str = "To Do",
    project_id: Optional[int] = None,
    snooze_until: Optional[str] = None,
    attention_state: Optional[str] = None,
    attention_reason: Optional[str] = None,
    blocker_type: Optional[str] = None,
    blocker_label: Optional[str] = None,
    blocker_task_id: Optional[int] = None,
    blocker_capture_id: Optional[int] = None,
    owner: Optional[str] = None,
    project_slug: Optional[str] = None,
    links: Optional[list[dict]] = None,
) -> str:
    """Create or update a task. Use for structured work items.

    Always set owner ("greg", or the agent that will do the work) and a
    project: a task with no owner lands on Greg's Cortex To Do. Keep the
    description to a one-line action; links are up to 10 {"label", "url"}.
    """
    payload = {
        "description": description,
        "status": status,
        "project_id": project_id,
    }
    for key, value in {
        "snooze_until": snooze_until,
        "attention_state": attention_state,
        "attention_reason": attention_reason,
        "blocker_type": blocker_type,
        "blocker_label": blocker_label,
        "blocker_task_id": blocker_task_id,
        "blocker_capture_id": blocker_capture_id,
        "owner": owner,
        "project_slug": project_slug,
        "links": links,
    }.items():
        if value is not None:
            payload[key] = value
    r = httpx.post(
        f"{MEMORY_API_URL}/v1/tasks",
        json=payload,
        headers=_api_headers(),
        timeout=30.0,
    )
    r.raise_for_status()
    out = r.json()
    warnings = out.get("warnings") or []
    suffix = f" warnings: {'; '.join(warnings)}" if warnings else ""
    return f"Task created (id={out.get('id', '?')}){suffix}"


@mcp.tool
def set_task_status(task_id: int, status: str) -> str:
    """Set a task's lifecycle status. Prefer set_task_attention for snooze/defer."""
    r = httpx.patch(
        f"{MEMORY_API_URL}/v1/tasks/{task_id}",
        json={"status": status},
        headers=_api_headers(),
        timeout=30.0,
    )
    r.raise_for_status()
    return f"Task {task_id} status set to {status}"


@mcp.tool
def set_task_attention(
    task_id: int,
    attention_state: str,
    attention_reason: Optional[str] = None,
    snooze_until: Optional[str] = None,
    blocker_type: Optional[str] = None,
    blocker_label: Optional[str] = None,
    blocker_task_id: Optional[int] = None,
    blocker_capture_id: Optional[int] = None,
) -> str:
    """Set whether an open task can compete for today's attention."""
    payload = {"attention_state": attention_state}
    for key, value in {
        "attention_reason": attention_reason,
        "snooze_until": snooze_until,
        "blocker_type": blocker_type,
        "blocker_label": blocker_label,
        "blocker_task_id": blocker_task_id,
        "blocker_capture_id": blocker_capture_id,
    }.items():
        if value is not None:
            payload[key] = value
    r = httpx.patch(
        f"{MEMORY_API_URL}/v1/tasks/{task_id}",
        json=payload,
        headers=_api_headers(),
        timeout=30.0,
    )
    r.raise_for_status()
    out = r.json()
    return (
        f"Task {task_id} attention set to {out.get('attention_state')} "
        f"reason={out.get('attention_reason')}"
    )


@mcp.tool
def link_entities(
    from_type: str,
    from_id: str,
    relation: str,
    to_type: str,
    to_id: str,
) -> str:
    """Link two entities (e.g., project-task, person-event).
    Placeholder: full implementation will use a relations/links API.
    """
    return "link_entities: Not yet implemented. Use project_id on tasks for project-task links."


# ---------------------------------------------------------------------------
# Resources
# ---------------------------------------------------------------------------

@mcp.resource("memory://brief/daily")
def daily_brief() -> str:
    """Daily brief: priority tasks and relevant context."""
    try:
        r = httpx.get(
            f"{MEMORY_API_URL}/v1/search",
            params={"q": "", "limit": 20},
            headers=_api_headers(),
            timeout=30.0,
        )
        r.raise_for_status()
        data = r.json()
        if isinstance(data, list) and data:
            return "\n".join(
                f"- {c.get('raw_content', '')}"
                for c in data[:15]
            )
        return "No recent captures."
    except Exception as e:
        return f"Error fetching daily brief: {e}"


@mcp.resource("memory://project/{slug}")
def project_dossier(slug: str) -> str:
    """Project dossier: project details and linked context."""
    try:
        r = httpx.get(
            f"{MEMORY_API_URL}/v1/projects/{slug}",
            headers=_api_headers(),
            timeout=30.0,
        )
        r.raise_for_status()
        return str(r.json())
    except Exception as e:
        return f"Error fetching project {slug}: {e}"


@mcp.resource("memory://task/{task_id}")
def task_detail(task_id: str) -> str:
    """Task detail by ID."""
    try:
        r = httpx.get(
            f"{MEMORY_API_URL}/v1/tasks/{task_id}",
            headers=_api_headers(),
            timeout=30.0,
        )
        r.raise_for_status()
        return str(r.json())
    except Exception as e:
        return f"Error fetching task {task_id}: {e}"


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

@mcp.prompt
def daily_brief_prompt() -> str:
    """Generate the daily brief prompt for the LLM."""
    return """You are preparing a daily brief. Use the memory://brief/daily resource
to fetch recent captures and context. Summarize priorities and suggest
what to focus on today."""


@mcp.prompt
def weekly_review_prompt() -> str:
    """Generate the weekly review prompt."""
    return """You are preparing a weekly review. Use search_memory and
memory://brief/daily to gather context. Summarize accomplishments,
outstanding tasks, and suggest priorities for next week."""


@mcp.prompt
def capture_inbox_prompt() -> str:
    """Prompt for capturing notes into the inbox."""
    return """The user wants to capture a note. Use capture_note with their
raw content. Suggest a source (e.g., claude-ios, watson, slack) if known."""


if __name__ == "__main__":
    mcp.run(transport="stdio")
