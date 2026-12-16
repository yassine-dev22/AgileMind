from datetime import date, datetime
from typing import Any, Dict, List, Optional
from app.schemas import DocumentChunkCreate

try:
    from langchain_text_splitters import RecursiveCharacterTextSplitter
except ImportError:
    try:
        from langchain.text_splitter import RecursiveCharacterTextSplitter  # type: ignore
    except ImportError:
        RecursiveCharacterTextSplitter = None  # type: ignore


SUPPORTED_SOURCE_TYPES = (
    "DecisionNote",
    "Task",
    "TaskStatusHistory",
    "AiInsight",
    "Sprint",
)


def _format_timestamp(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    text = str(value).strip()
    return text if text else None


def _require_positive_int(record: Dict[str, Any], *keys: str, field_label: str) -> int:
    for key in keys:
        val = record.get(key)
        if val is not None:
            try:
                parsed = int(val)
                if parsed > 0:
                    return parsed
            except (TypeError, ValueError):
                pass
    raise ValueError(f"{field_label} must be a positive integer")


def split_text_into_chunks(
    text: str,
    chunk_size: int = 800,
    chunk_overlap: int = 120
) -> List[str]:
    """
    Splits narrative prose into overlapping chunks using LangChain's
    RecursiveCharacterTextSplitter when available, with a deterministic pure-Python fallback.
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return []

    if len(cleaned) <= chunk_size:
        return [cleaned]

    if RecursiveCharacterTextSplitter is not None:
        splitter = RecursiveCharacterTextSplitter(
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            separators=["\n\n", "\n", ". ", " ", ""],
        )
        chunks = [c.strip() for c in splitter.split_text(cleaned) if c.strip()]
        if chunks:
            return chunks

    # Deterministic overlapping fallback splitter
    step = max(1, chunk_size - chunk_overlap)
    chunks: List[str] = []
    start = 0
    while start < len(cleaned):
        end = min(len(cleaned), start + chunk_size)
        if end < len(cleaned):
            # Prefer breaking on whitespace when possible
            space_idx = cleaned.rfind(" ", start + step // 2, end)
            if space_idx > start:
                end = space_idx
        piece = cleaned[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(cleaned):
            break
        start = max(start + 1, end - chunk_overlap)
    return chunks


def _build_chunks(
    project_id: int,
    source_type: str,
    source_id: int,
    author: Optional[str],
    created_at: Optional[str],
    narrative: str,
    chunk_size: int = 800,
    chunk_overlap: int = 120,
) -> List[DocumentChunkCreate]:
    parts = split_text_into_chunks(narrative, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
    return [
        DocumentChunkCreate(
            project_id=project_id,
            source_type=source_type,
            source_id=source_id,
            author=author,
            created_at=created_at,
            content=part,
            chunk_index=idx,
        )
        for idx, part in enumerate(parts)
    ]


def chunk_decision_note(
    record: Dict[str, Any],
    chunk_size: int = 800,
    chunk_overlap: int = 120
) -> List[DocumentChunkCreate]:
    """Converts a DecisionNote record into narrative prose chunks with source metadata."""
    project_id = _require_positive_int(record, "project_id", "projectId", field_label="project_id")
    source_id = _require_positive_int(record, "id", "source_id", "note_id", field_label="id")
    author = record.get("author") or record.get("user_name") or record.get("full_name") or "Unknown"
    created_at = _format_timestamp(record.get("created_at") or record.get("createdAt"))
    task_id = record.get("task_id") or record.get("taskId")
    task_title = record.get("task_title") or record.get("taskTitle")
    what = str(record.get("what") or "").strip()
    why = str(record.get("why") or "").strip()

    task_ref = f"Task #{task_id}" if task_id else "a project task"
    if task_title:
        task_ref = f"{task_ref} ({task_title})"

    narrative = (
        f"Decision Note #{source_id} authored by {author}"
        f"{f' on {created_at}' if created_at else ''} for {task_ref}. "
        f"Decision taken: {what}. "
        f"Rationale: {why}."
    )
    return _build_chunks(
        project_id, "DecisionNote", source_id, str(author), created_at, narrative, chunk_size, chunk_overlap
    )


def chunk_task(
    record: Dict[str, Any],
    chunk_size: int = 800,
    chunk_overlap: int = 120
) -> List[DocumentChunkCreate]:
    """Converts a Task (subtask) record into narrative prose chunks with source metadata."""
    project_id = _require_positive_int(record, "project_id", "projectId", field_label="project_id")
    source_id = _require_positive_int(record, "id", "source_id", "task_id", field_label="id")
    author = record.get("assignee_name") or record.get("author") or record.get("full_name") or "Unassigned"
    created_at = _format_timestamp(
        record.get("status_changed_at") or record.get("created_at") or record.get("createdAt")
    )
    title = str(record.get("title") or "").strip()
    description = str(record.get("description") or "").strip()
    priority = record.get("priority") or "MEDIUM"
    status = record.get("status") or "TODO"
    effort_points = record.get("effort_points") if record.get("effort_points") is not None else record.get("effortPoints", 0)
    estimated_hours = record.get("estimated_hours") if record.get("estimated_hours") is not None else record.get("estimatedHours", 0)
    req_title = record.get("requirement_title") or record.get("requirementTitle")
    sprint_objective = record.get("sprint_objective") or record.get("sprintObjective")

    parts = [
        f"Task #{source_id}: '{title}' has status {status} and priority {priority}.",
        f"Assigned to: {author}. Effort: {effort_points} story points, {estimated_hours} estimated hours.",
    ]
    if req_title:
        parts.append(f"Parent requirement: {req_title}.")
    if sprint_objective:
        parts.append(f"Sprint: {sprint_objective}.")
    if description:
        parts.append(f"Description: {description}")

    narrative = " ".join(parts)
    return _build_chunks(
        project_id, "Task", source_id, str(author), created_at, narrative, chunk_size, chunk_overlap
    )


def chunk_task_status_history(
    record: Dict[str, Any],
    chunk_size: int = 800,
    chunk_overlap: int = 120
) -> List[DocumentChunkCreate]:
    """Converts a TaskStatusHistory transition event into narrative prose chunks."""
    project_id = _require_positive_int(record, "project_id", "projectId", field_label="project_id")
    source_id = _require_positive_int(record, "id", "source_id", field_label="id")
    author = record.get("changed_by_name") or record.get("author") or "System"
    changed_at = _format_timestamp(record.get("changed_at") or record.get("changedAt") or record.get("created_at"))
    task_id = record.get("task_id") or record.get("taskId")
    task_title = record.get("task_title") or record.get("taskTitle")
    from_status = record.get("from_status") or record.get("fromStatus") or "NONE"
    to_status = record.get("to_status") or record.get("toStatus") or "UNKNOWN"

    task_label = f"Task #{task_id}" if task_id else "Task"
    if task_title:
        task_label = f"{task_label} ('{task_title}')"

    narrative = (
        f"Status Transition #{source_id} for {task_label}: "
        f"moved from {from_status} to {to_status} by {author}"
        f"{f' at {changed_at}' if changed_at else ''}."
    )
    return _build_chunks(
        project_id, "TaskStatusHistory", source_id, str(author), changed_at, narrative, chunk_size, chunk_overlap
    )


def chunk_ai_insight(
    record: Dict[str, Any],
    chunk_size: int = 800,
    chunk_overlap: int = 120
) -> List[DocumentChunkCreate]:
    """Converts an AiInsight diagnostic record into narrative prose chunks."""
    project_id = _require_positive_int(record, "project_id", "projectId", field_label="project_id")
    source_id = _require_positive_int(record, "id", "source_id", field_label="id")
    author = record.get("author") or "AgileMind AI Diagnostics"
    created_at = _format_timestamp(record.get("created_at") or record.get("createdAt"))
    insight_type = record.get("insight_type") or record.get("insightType") or "DIAGNOSTIC"
    risk_level = record.get("risk_level") or record.get("riskLevel")
    health_score = record.get("sprint_health_score") if record.get("sprint_health_score") is not None else record.get("sprintHealthScore")
    confidence = record.get("confidence_score") if record.get("confidence_score") is not None else record.get("confidenceScore")
    sprint_id = record.get("sprint_id") or record.get("sprintId")
    sprint_objective = record.get("sprint_objective") or record.get("sprintObjective")
    explanation = str(record.get("explanation") or "").strip()
    standup = str(record.get("automated_standup_summary") or record.get("automatedStandupSummary") or "").strip()
    bottlenecks = str(record.get("bottlenecks_json") or record.get("bottlenecksJson") or "").strip()

    parts = [f"AI Insight #{source_id} (type: {insight_type})"]
    if sprint_id or sprint_objective:
        parts.append(f"for Sprint #{sprint_id or '?'} ({sprint_objective or 'Active Sprint'})")
    if health_score is not None:
        parts.append(f"with Sprint Health Score {health_score}/100")
    if risk_level:
        parts.append(f"and risk level {risk_level}")
    if confidence is not None:
        parts.append(f"(confidence {confidence}%)")
    header = " ".join(parts) + "."

    body_segments = [header]
    if explanation:
        body_segments.append(f"Analysis: {explanation}")
    if bottlenecks and bottlenecks not in ("[]", "null"):
        body_segments.append(f"Bottlenecks: {bottlenecks}")
    if standup:
        body_segments.append(f"Standup summary: {standup}")

    narrative = " ".join(body_segments)
    return _build_chunks(
        project_id, "AiInsight", source_id, str(author), created_at, narrative, chunk_size, chunk_overlap
    )


def chunk_sprint(
    record: Dict[str, Any],
    chunk_size: int = 800,
    chunk_overlap: int = 120
) -> List[DocumentChunkCreate]:
    """Converts a Sprint record into narrative prose chunks."""
    project_id = _require_positive_int(record, "project_id", "projectId", field_label="project_id")
    source_id = _require_positive_int(record, "id", "sprint_id", "sprintId", "source_id", field_label="id")
    author = record.get("author") or record.get("project_name") or "Sprint Lifecycle"
    created_at = _format_timestamp(record.get("created_at") or record.get("start_date") or record.get("startDate"))
    objective = str(record.get("objective") or "").strip()
    sprint_status = record.get("sprint_status") or record.get("sprintStatus") or "PLANNED"
    start_date = _format_timestamp(record.get("start_date") or record.get("startDate")) or "N/A"
    end_date = _format_timestamp(record.get("end_date") or record.get("endDate")) or "N/A"
    planned_points = record.get("planned_points") if record.get("planned_points") is not None else record.get("plannedPoints", 0)
    project_name = record.get("project_name") or record.get("projectName")

    narrative = (
        f"Sprint #{source_id}"
        f"{f' in project {project_name}' if project_name else ''}: "
        f"objective is '{objective}'. "
        f"Status: {sprint_status}. Window: {start_date} to {end_date}. "
        f"Planned points: {planned_points}."
    )
    return _build_chunks(
        project_id, "Sprint", source_id, str(author), created_at, narrative, chunk_size, chunk_overlap
    )


_CHUNKERS = {
    "DecisionNote": chunk_decision_note,
    "Task": chunk_task,
    "TaskStatusHistory": chunk_task_status_history,
    "AiInsight": chunk_ai_insight,
    "Sprint": chunk_sprint,
}


def chunk_entity(
    source_type: str,
    record: Dict[str, Any],
    chunk_size: int = 800,
    chunk_overlap: int = 120
) -> List[DocumentChunkCreate]:
    """Dispatches entity chunking by source_type and validates input support."""
    chunker = _CHUNKERS.get(source_type)
    if chunker is None:
        raise ValueError(
            f"Unsupported source_type '{source_type}'. Supported types: {', '.join(SUPPORTED_SOURCE_TYPES)}"
        )
    return chunker(record, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
