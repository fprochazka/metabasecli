"""Output formatting and file handling utilities.

This module provides functions for formatting CLI output, writing export files,
and handling API errors consistently across all commands.
"""

import json
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from .client.base import (
    AuthenticationError,
    MetabaseAPIError,
    NotFoundError,
    PermissionDeniedError,
    SessionExpiredError,
)
from .constants import EXPORT_VERSION
from .logging import console, error_console

__all__ = [
    "create_export_dir",
    "write_json_file",
    "write_export_file",
    "write_csv_file",
    "output_json",
    "output_error_json",
    "handle_api_error",
    "get_collection_path",
    "get_collection_path_parts",
    "get_item_collection_id",
    "filter_items_by_collections",
]


def create_export_dir() -> Path:
    """Create and return a timestamped export directory in the system temp dir."""
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dir_path = Path(tempfile.gettempdir()) / f"metabase-{timestamp}"
    dir_path.mkdir(parents=True, exist_ok=True)
    return dir_path


def write_json_file(dir_path: Path, filename: str, data: dict[str, Any]) -> Path:
    """Write data to a JSON file.

    Args:
        dir_path: Directory to write to.
        filename: Name of the file (without path).
        data: Data to write.

    Returns:
        Full path to the written file.
    """
    file_path = dir_path / filename
    file_path.write_text(json.dumps(data, indent=2, default=str))
    return file_path


def write_export_file(
    dir_path: Path,
    filename: str,
    data: dict[str, Any],
    export_type: str,
    source_info: dict[str, Any] | None = None,
) -> Path:
    """Write an export file with standard envelope.

    Args:
        dir_path: Directory to write to.
        filename: Name of the file (without path).
        data: The main data to export.
        export_type: Type of export ("card", "dashboard", etc.).
        source_info: Optional source information dict.

    Returns:
        Full path to the written file.
    """
    export_data = {
        "export_version": EXPORT_VERSION,
        "export_timestamp": datetime.now().isoformat() + "Z",
        "type": export_type,
        "source": source_info or {},
        export_type: data,
    }
    return write_json_file(dir_path, filename, export_data)


def write_csv_file(
    dir_path: Path,
    filename: str,
    headers: list[str],
    rows: list[list[Any]],
) -> Path:
    """Write data to a CSV file.

    Args:
        dir_path: Directory to write to.
        filename: Name of the file (without path).
        headers: Column headers.
        rows: Data rows.

    Returns:
        Full path to the written file.
    """
    import csv

    file_path = dir_path / filename
    with open(file_path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)
    return file_path


def output_json(data: dict[str, Any], success: bool = True) -> None:
    """Output data as JSON to stdout.

    Wraps data in the standard response envelope.
    Automatically includes the api_calls count from the context singleton
    when a client has been used.
    """
    from .context import get_context

    meta: dict[str, Any] = {
        "timestamp": datetime.now().isoformat() + "Z",
    }

    ctx = get_context()
    api_calls = ctx.api_call_count
    if api_calls > 0:
        meta["api_calls"] = api_calls

    envelope = {
        "success": success,
        "data": data,
        "meta": meta,
    }
    console.print_json(json.dumps(envelope, default=str))


def output_error_json(
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> None:
    """Output an error as JSON to stdout."""
    envelope: dict[str, Any] = {
        "success": False,
        "error": {
            "code": code,
            "message": message,
        },
    }
    if details:
        envelope["error"]["details"] = details
    console.print_json(json.dumps(envelope, default=str))


def handle_api_error(e: Exception, json_output: bool, entity_name: str = "Resource") -> None:
    """Handle API errors consistently across all commands.

    Args:
        e: The exception that was raised.
        json_output: Whether to output in JSON format.
        entity_name: Name of the entity type for human-readable messages.
    """
    if isinstance(e, SessionExpiredError):
        if json_output:
            output_error_json(
                code="SESSION_EXPIRED",
                message=str(e),
                details={"status_code": e.status_code} if e.status_code else None,
            )
        else:
            error_console.print(f"[red]Session expired: {e}[/red]")
    elif isinstance(e, AuthenticationError):
        if json_output:
            output_error_json(
                code="AUTHENTICATION_ERROR",
                message=str(e),
                details={"status_code": e.status_code} if e.status_code else None,
            )
        else:
            error_console.print(f"[red]Authentication error: {e}[/red]")
    elif isinstance(e, NotFoundError):
        if json_output:
            output_error_json(
                code="NOT_FOUND",
                message=str(e),
                details={"status_code": e.status_code} if e.status_code else None,
            )
        else:
            error_console.print(f"[red]{entity_name} not found: {e}[/red]")
    elif isinstance(e, PermissionDeniedError):
        if json_output:
            output_error_json(
                code="PERMISSION_DENIED",
                message=str(e),
                details={"status_code": e.status_code} if e.status_code else None,
            )
        else:
            error_console.print(f"[red]Permission denied: {e}[/red]")
    elif isinstance(e, MetabaseAPIError):
        if json_output:
            output_error_json(
                code="API_ERROR",
                message=str(e),
                details={"status_code": e.status_code} if e.status_code else None,
            )
        else:
            error_console.print(f"[red]API error: {e}[/red]")
    else:
        if json_output:
            output_error_json(code="ERROR", message=str(e))
        else:
            error_console.print(f"[red]Error: {e}[/red]")


def get_item_collection_id(item: dict[str, Any]) -> int | None:
    """Return the id of the collection a search/list item lives in.

    Items expose their parent collection either as a top-level ``collection_id`` or
    nested under ``collection.id``; search results use the latter.
    """
    collection_id = item.get("collection_id")
    if collection_id is not None:
        return cast("int | None", collection_id)
    collection = item.get("collection")
    if isinstance(collection, dict):
        return collection.get("id")
    return None


def filter_items_by_collections(items: list[dict[str, Any]], collection_ids: set[int]) -> list[dict[str, Any]]:
    """Keep only items whose parent collection is one of ``collection_ids``.

    The server's ``collection`` search filter matches a whole subtree, so callers pass
    the target collection plus all its descendants here. This mirrors that filter
    client-side for servers that ignore the param (0.48), keeping both versions
    consistent; on servers that honour it (0.60) the results already match, so this is
    a no-op.
    """
    return [item for item in items if get_item_collection_id(item) in collection_ids]


def get_collection_path(item_or_collection: dict[str, Any]) -> str:
    """Get the collection path as a human-readable string.

    This works for both:
    - Items that have a 'collection' field (cards, dashboards)
    - Collection objects directly

    Args:
        item_or_collection: A dict containing collection info

    Returns:
        Human-readable collection path string
    """
    _, path_parts = get_collection_path_parts(item_or_collection)
    if not path_parts:
        return "Root Collection"
    return " / ".join(path_parts)


def get_collection_path_parts(item_or_collection: dict[str, Any]) -> tuple[str, list[str]]:
    """Get the collection path as both a formatted string and list of parts.

    This works for both:
    - Items that have a 'collection' field (cards, dashboards)
    - Collection objects directly

    Args:
        item_or_collection: A dict containing collection info

    Returns:
        Tuple of (formatted_path_string, path_parts_list)
        The formatted string uses "/" as separator and starts with "/"
    """
    # Check if this is an item with a collection field or a collection itself
    collection = item_or_collection.get("collection") or item_or_collection
    if not collection or not isinstance(collection, dict):
        return ("Root Collection", [])

    # Try to build path from effective_ancestors if available
    ancestors = collection.get("effective_ancestors", [])
    if ancestors:
        path_parts = [a.get("name", "") for a in ancestors if a.get("name")]
        path_parts.append(collection.get("name", ""))
        return ("/" + "/".join(path_parts), path_parts)

    # Fallback to just collection name
    name = collection.get("name", "Root Collection")
    if name == "Root Collection":
        return ("Root Collection", [])
    return (f"/{name}", [name])
