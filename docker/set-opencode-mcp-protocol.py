#!/usr/bin/env python3
"""Manage OpenCode MCP entries and protocol settings while preserving JSONC."""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path


def strip_jsonc_comments(source: str) -> str:
    output = list(source)
    in_string = False
    escaped = False
    index = 0
    while index < len(source):
        char = source[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
            index += 1
            continue
        if source.startswith("//", index):
            end = source.find("\n", index)
            if end < 0:
                end = len(source)
            for position in range(index, end):
                if output[position] != "\r":
                    output[position] = " "
            index = end
            continue
        if source.startswith("/*", index):
            end = source.find("*/", index + 2)
            if end < 0:
                raise ValueError("Unclosed JSONC block comment")
            end += 2
            for position in range(index, end):
                if output[position] not in "\r\n":
                    output[position] = " "
            index = end
            continue
        index += 1

    cleaned = "".join(output)
    output = list(cleaned)
    in_string = False
    escaped = False
    index = 0
    while index < len(cleaned):
        char = cleaned[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
        elif char == ",":
            lookahead = index + 1
            while lookahead < len(cleaned) and cleaned[lookahead].isspace():
                lookahead += 1
            if lookahead < len(cleaned) and cleaned[lookahead] in "}]":
                output[index] = " "
        index += 1
    return "".join(output)


def tokens(source: str) -> list[tuple[str, str, int, int]]:
    result: list[tuple[str, str, int, int]] = []
    index = 0
    punctuation = "{}[]:,"
    while index < len(source):
        char = source[index]
        if char.isspace():
            index += 1
            continue
        if source.startswith("//", index):
            end = source.find("\n", index)
            index = len(source) if end < 0 else end
            continue
        if source.startswith("/*", index):
            end = source.find("*/", index + 2)
            if end < 0:
                raise ValueError("Unclosed JSONC block comment")
            index = end + 2
            continue
        start = index
        if char in punctuation:
            result.append((char, char, start, start + 1))
            index += 1
            continue
        if char == '"':
            index += 1
            escaped = False
            while index < len(source):
                current = source[index]
                index += 1
                if escaped:
                    escaped = False
                elif current == "\\":
                    escaped = True
                elif current == '"':
                    break
            raw = source[start:index]
            result.append(("string", json.loads(raw), start, index))
            continue
        while index < len(source) and not source[index].isspace() and source[index] not in punctuation:
            if source.startswith("//", index) or source.startswith("/*", index):
                break
            index += 1
        if index == start:
            raise ValueError(f"Unexpected character at offset {index}")
        result.append(("atom", source[start:index], start, index))
    return result


def object_spans(source: str) -> dict[tuple[str, ...], tuple[int, int, int, dict[str, tuple[int, int]], int | None]]:
    items = tokens(source)
    spans: dict[tuple[str, ...], tuple[int, int, int, dict[str, tuple[int, int]], int | None]] = {}
    cursor = 0

    def parse_value(path: tuple[str, ...]) -> None:
        nonlocal cursor
        if cursor >= len(items):
            raise ValueError("Unexpected end of OpenCode config")
        token = items[cursor]
        if token[0] == "{":
            open_token = token
            cursor += 1
            children: dict[str, tuple[int, int]] = {}
            first_key_start: int | None = None
            if cursor < len(items) and items[cursor][0] == "}":
                close_token = items[cursor]
                cursor += 1
            else:
                while True:
                    if cursor >= len(items) or items[cursor][0] != "string":
                        raise ValueError("Expected a quoted key in OpenCode config")
                    key_token = items[cursor]
                    key = key_token[1]
                    if first_key_start is None:
                        first_key_start = key_token[2]
                    cursor += 1
                    if cursor >= len(items) or items[cursor][0] != ":":
                        raise ValueError("Expected ':' after OpenCode config key")
                    cursor += 1
                    value_start = items[cursor][2] if cursor < len(items) else len(source)
                    parse_value(path + (key,))
                    value_end = items[cursor - 1][3]
                    children[key] = (value_start, value_end)
                    if cursor < len(items) and items[cursor][0] == ",":
                        cursor += 1
                        if cursor < len(items) and items[cursor][0] == "}":
                            close_token = items[cursor]
                            cursor += 1
                            break
                        continue
                    if cursor < len(items) and items[cursor][0] == "}":
                        close_token = items[cursor]
                        cursor += 1
                        break
                    raise ValueError("Expected ',' or '}' in OpenCode config")
            spans[path] = (open_token[2], open_token[3], close_token[2], children, first_key_start)
            return
        if token[0] == "[":
            cursor += 1
            child_index = 0
            if cursor < len(items) and items[cursor][0] == "]":
                cursor += 1
                return
            while True:
                parse_value(path + (str(child_index),))
                child_index += 1
                if cursor < len(items) and items[cursor][0] == ",":
                    cursor += 1
                    if cursor < len(items) and items[cursor][0] == "]":
                        cursor += 1
                        return
                    continue
                if cursor < len(items) and items[cursor][0] == "]":
                    cursor += 1
                    return
                raise ValueError("Expected ',' or ']' in OpenCode config")
        if token[0] in ("}", "]", ":", ","):
            raise ValueError("Unexpected punctuation in OpenCode config")
        cursor += 1

    parse_value(())
    if cursor != len(items):
        raise ValueError("Unexpected content after OpenCode config")
    return spans


def patch_server(path: Path, server_name: str) -> bool:
    raw = path.read_text(encoding="utf-8-sig")
    had_bom = path.read_bytes().startswith(b"\xef\xbb\xbf")
    json.loads(strip_jsonc_comments(raw))
    target_path = ("mcp", "servers", server_name)
    spans = object_spans(raw)
    if target_path not in spans:
        return False
    open_start, open_end, _close_start, children, first_key_start = spans[target_path]
    if "protocol" in children:
        start, end = children["protocol"]
        current = json.loads(raw[start:end])
        if current == "legacy":
            return True
        updated = raw[:start] + '"legacy"' + raw[end:]
    else:
        newline = "\r\n" if "\r\n" in raw else "\n"
        line_start = raw.rfind("\n", 0, open_start) + 1
        base_indent_match = re.match(r"[ \t]*", raw[line_start:open_start])
        base_indent = base_indent_match.group(0) if base_indent_match else ""
        if first_key_start is None:
            updated = raw[:open_end] + '"protocol": "legacy"' + raw[open_end:]
        else:
            key_line_start = raw.rfind("\n", 0, first_key_start) + 1
            existing_indent = raw[key_line_start:first_key_start]
            if not existing_indent.strip():
                member_indent = existing_indent
                insertion = f'{newline}{member_indent}"protocol": "legacy",'
            else:
                member_indent = base_indent + "  "
                insertion = f'{newline}{member_indent}"protocol": "legacy",{newline}{member_indent}'
            updated = raw[:open_end] + insertion + raw[open_end:]
    json.loads(strip_jsonc_comments(updated))
    write_config(path, updated, had_bom=had_bom)
    return True


def write_text_file(path: Path, source: str, *, had_bom: bool | None = None) -> None:
    """Atomically write UTF-8 text, preserving its BOM and POSIX mode."""
    temporary: Path | None = None
    stage = "inspecting the existing file"
    try:
        exists = path.exists()
        if had_bom is None:
            had_bom = exists and path.read_bytes().startswith(b"\xef\xbb\xbf")
        mode = stat.S_IMODE(path.stat().st_mode) if exists else 0o600
        if os.name == "nt" and exists and mode & stat.S_IREAD and not mode & stat.S_IWRITE:
            raise PermissionError(f"OpenCode config is marked read-only: {path}")
        prefix = "\ufeff" if had_bom else ""
        stage = "creating the temporary file"
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(prefix + source)
            stream.flush()
        # Windows only maps chmod to the read-only attribute. The temporary
        # file inherits the profile directory's ACL, so applying POSIX mode
        # bits there is both unnecessary and can fail with EINVAL on Windows.
        if os.name != "nt":
            stage = "preserving file permissions"
            os.chmod(temporary, mode)
        stage = "replacing the file"
        os.replace(temporary, path)
        temporary = None
    except OSError as error:
        detail = error.strerror or str(error)
        raise OSError(error.errno, f"{detail} while {stage} at {path}") from error
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def write_config(path: Path, source: str, *, had_bom: bool | None = None) -> None:
    """Atomically write validated JSONC while preserving its formatting."""
    json.loads(strip_jsonc_comments(source))
    write_text_file(path, source, had_bom=had_bom)


def insert_member(source: str, parent_path: tuple[str, ...], key: str, value: object) -> str:
    """Add one object member without reserializing or removing JSONC comments."""
    spans = object_spans(source)
    if parent_path not in spans:
        raise ValueError(f"OpenCode config object {'.'.join(parent_path) or '<root>'} is missing")
    open_start, open_end, close_start, children, first_key_start = spans[parent_path]
    if key in children:
        raise ValueError(f"OpenCode config key {'.'.join(parent_path + (key,))} already exists")

    serialized = json.dumps(value, ensure_ascii=False, separators=(", ", ": "))
    newline = "\r\n" if "\r\n" in source else "\n"
    line_start = source.rfind("\n", 0, close_start) + 1
    close_indent = source[line_start:close_start]
    multiline = "\n" in source[open_end:close_start]

    if not children:
        if multiline and not close_indent.strip():
            parent_line_start = source.rfind("\n", 0, open_start) + 1
            parent_indent_match = re.match(r"[ \t]*", source[parent_line_start:open_start])
            parent_indent = parent_indent_match.group(0) if parent_indent_match else ""
            member_indent = parent_indent + "  "
            return source[:line_start] + f'{member_indent}{json.dumps(key)}: {serialized}{newline}' + source[line_start:]
        return source[:close_start] + f'{json.dumps(key)}: {serialized}' + source[close_start:]

    ordered_children = list(children.values())
    last_value_end = ordered_children[-1][1]
    cleaned_gap = strip_jsonc_comments(source[last_value_end:close_start]).strip()
    has_separator_comma = cleaned_gap.startswith(",")

    if multiline and not close_indent.strip():
        first_line_start = source.rfind("\n", 0, first_key_start) + 1 if first_key_start is not None else line_start
        member_indent = source[first_line_start:first_key_start] if first_key_start is not None else close_indent + "  "
        if member_indent.strip():
            parent_line_start = source.rfind("\n", 0, open_start) + 1
            parent_indent_match = re.match(r"[ \t]*", source[parent_line_start:open_start])
            member_indent = (parent_indent_match.group(0) if parent_indent_match else "") + "  "
        updated = source
        if not has_separator_comma:
            updated = updated[:last_value_end] + "," + updated[last_value_end:]
            close_start += 1
            line_start += 1
        member = f'{member_indent}{json.dumps(key)}: {serialized}{newline}'
        return updated[:line_start] + member + updated[line_start:]

    updated = source
    if not has_separator_comma:
        updated = updated[:last_value_end] + "," + updated[last_value_end:]
        close_start += 1
    return updated[:close_start] + f' {json.dumps(key)}: {serialized}' + updated[close_start:]


def config_files(directory: Path) -> list[Path]:
    return [directory / name for name in ("opencode.json", "opencode.jsonc") if (directory / name).is_file()]


SEARCH_GUIDANCE_BEGIN = "<!-- llama-cpp-docker: web search guidance begin -->"
SEARCH_GUIDANCE_END = "<!-- llama-cpp-docker: web search guidance end -->"


def search_guidance_block(newline: str) -> str:
    lines = [
        SEARCH_GUIDANCE_BEGIN,
        "When the user asks for web research, current facts, or information that should be verified against external sources, use the connected SearXNG MCP by default.",
        "Call `llama-cpp-web-search_searxng_web_search` before answering. Use `llama-cpp-web-search_web_url_read` to inspect relevant result pages when snippets are insufficient, and cite the source URLs in your answer.",
        "Do not claim to have searched or used a tool unless the tool call actually completed. If the SearXNG tools are unavailable or fail, say so and do not invent search results.",
        "Skip web search when the user explicitly asks you not to browse or the task is purely creative, translation, or simple arithmetic.",
        SEARCH_GUIDANCE_END,
    ]
    return newline.join(lines)


def read_instructions(path: Path) -> str:
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        return stream.read()


def install_search_guidance(directory: Path) -> bool:
    path = directory / "AGENTS.md"
    existed = path.exists()
    source = read_instructions(path) if existed else ""
    newline = "\r\n" if "\r\n" in source else "\n"
    start = source.find(SEARCH_GUIDANCE_BEGIN)
    end = source.find(SEARCH_GUIDANCE_END)
    if (start < 0) != (end < 0) or (
        start >= 0
        and (
            source.find(SEARCH_GUIDANCE_BEGIN, start + 1) >= 0
            or source.find(SEARCH_GUIDANCE_END, end + 1) >= 0
            or end < start
        )
    ):
        raise ValueError(f"Managed search instructions have incomplete or duplicate markers in {path}")
    block = search_guidance_block(newline)
    if start >= 0:
        block_end = end + len(SEARCH_GUIDANCE_END)
        updated = source[:start] + block + source[block_end:]
    else:
        if not source or source.endswith(newline * 2):
            separator = ""
        elif source.endswith(newline):
            separator = newline
        else:
            separator = newline * 2
        updated = source + separator + block + newline
    write_text_file(path, updated)
    return not existed


def remove_search_guidance(directory: Path, remove_empty_file: bool = False) -> bool:
    path = directory / "AGENTS.md"
    if not path.is_file():
        return False
    source = read_instructions(path)
    start = source.find(SEARCH_GUIDANCE_BEGIN)
    end = source.find(SEARCH_GUIDANCE_END)
    if start < 0 and end < 0:
        return False
    if start < 0 or end < start or source.find(SEARCH_GUIDANCE_BEGIN, start + 1) >= 0 or source.find(SEARCH_GUIDANCE_END, end + 1) >= 0:
        raise ValueError(f"Managed search instructions have incomplete or duplicate markers in {path}")
    block_end = end + len(SEARCH_GUIDANCE_END)
    updated = source[:start] + source[block_end:]
    if remove_empty_file and not updated.strip():
        path.unlink()
    else:
        write_text_file(path, updated)
    return True


def search_guidance_enabled(directory: Path) -> bool:
    path = directory / "AGENTS.md"
    if not path.is_file():
        return False
    source = read_instructions(path)
    start = source.find(SEARCH_GUIDANCE_BEGIN)
    end = source.find(SEARCH_GUIDANCE_END)
    if start < 0 and end < 0:
        return False
    if (start < 0 or end < start or
            source.find(SEARCH_GUIDANCE_BEGIN, start + 1) >= 0 or
            source.find(SEARCH_GUIDANCE_END, end + 1) >= 0):
        raise ValueError(f"Managed search instructions have incomplete or duplicate markers in {path}")
    return True


def server_exists(directory: Path, server_name: str) -> bool:
    for path in config_files(directory):
        value = json.loads(strip_jsonc_comments(path.read_text(encoding="utf-8-sig")))
        if not isinstance(value, dict):
            raise ValueError(f"{path} must contain a JSON object")
        if server_locations(value, server_name):
            return True
    return False


def managed_server_status(directory: Path, server_name: str, owner_marker: str, *, windows_docker: bool = False) -> str:
    """Report registration and flag obsolete WSL launchers without starting them."""
    found: list[object] = []
    for path in config_files(directory):
        value = json.loads(strip_jsonc_comments(path.read_text(encoding="utf-8-sig")))
        if not isinstance(value, dict):
            raise ValueError(f"{path} must contain a JSON object")
        locations = server_locations(value, server_name)
        if len(locations) > 1:
            return "conflict"
        if locations:
            parent = value["mcp"] if len(locations[0]) == 2 else value["mcp"]["servers"]
            found.append(parent[server_name])
    if not found:
        return "disconnected"
    if len(found) != 1:
        return "conflict"
    entry = found[0]
    command = entry.get("command") if isinstance(entry, dict) else None
    command_text = " ".join(str(part) for part in command).lower() if isinstance(command, list) else ""
    markers = [marker.strip().lower() for marker in owner_marker.split("|") if marker.strip()]
    managed_command = any(marker in command_text for marker in markers)
    if isinstance(command, list) and "rag_pipeline.py" in command_text and "mcp" in command:
        managed_command = True
    managed = (
        isinstance(entry, dict)
        and managed_command
        and set(entry).issubset({"type", "command", "environment", "codemode", "protocol"})
        and entry.get("type") == "local"
        and isinstance(command, list)
        and entry.get("environment", {}) == {}
    )
    if not managed:
        return "conflict"
    if windows_docker and not (command and str(command[0]).lower().endswith("/docker.exe")):
        return "outdated"
    return "connected"


def server_locations(config: dict, name: str) -> list[tuple[str, ...]]:
    mcp = config.get("mcp")
    if not isinstance(mcp, dict):
        return []
    locations = []
    if name in mcp:
        locations.append(("mcp", name))
    if isinstance(mcp.get("servers"), dict) and name in mcp["servers"]:
        locations.append(("mcp", "servers", name))
    return locations


def search_config_version(version: str) -> int:
    match = re.search(r"(?m)^[ \t]*v?(\d+)\.\d+\.\d+", version)
    return 1 if match and int(match[1]) < 2 else 2


def search_entry(docker_bin: str, network: str, image: str, schema: int) -> dict:
    entry = {
        "type": "local",
        "command": [docker_bin, "run", "--rm", "-i", "--network", network, "-e", "SEARXNG_URL=http://searxng:8080", image],
        "environment": {"SEARXNG_URL": "http://searxng:8080"},
    }
    if schema == 2:
        entry.update(codemode=False, protocol="legacy")
    return entry


def add_server(directory: Path, server_name: str, docker_bin: str, network: str, image: str, schema: int = 2) -> Path:
    return add_entry(directory, server_name, search_entry(docker_bin, network, image, schema), schema)


def replace_managed_server(
    directory: Path, server_name: str, docker_bin: str, network: str, image: str, schema: int = 2
) -> Path:
    """Refresh or migrate this app's connector while preserving unrelated entries."""
    entry = search_entry(docker_bin, network, image, schema)
    target_path = ("mcp", server_name) if schema == 1 else ("mcp", "servers", server_name)
    owner_markers = (network.lower(), image.lower())
    updated_paths: list[Path] = []
    for path in config_files(directory):
        raw = path.read_text(encoding="utf-8-sig")
        parsed = json.loads(strip_jsonc_comments(raw))
        locations = server_locations(parsed, server_name)
        if not locations:
            continue
        if len(locations) != 1:
            raise ValueError(f"OpenCode MCP server '{server_name}' is defined twice in {path}")
        source_path = locations[0]
        parent = parsed["mcp"] if len(source_path) == 2 else parsed["mcp"]["servers"]
        current = parent[server_name]
        current_text = json.dumps(current, ensure_ascii=False).lower()
        if not all(marker in current_text for marker in owner_markers):
            raise ValueError(f"OpenCode MCP server '{server_name}' is not owned by this app; it was left unchanged")
        current_command = current.get("command") if isinstance(current, dict) else None
        if (
            not isinstance(current, dict)
            or not set(current).issubset({"type", "command", "environment", "codemode", "protocol"})
            or current.get("type") != "local"
            or not isinstance(current_command, list)
            or len(current_command) != len(entry["command"])
            or current_command[1:] not in (
                entry["command"][1:],
                [*entry["command"][1:-2], "SEARXNG_URL", image],
            )
            or current.get("environment") != entry["environment"]
            or current.get("protocol", "legacy") not in ("auto", "legacy")
        ):
            raise ValueError(f"OpenCode MCP server '{server_name}' no longer matches the managed connector; it was left unchanged")
        if current == entry and source_path == target_path:
            updated_paths.append(path)
            continue
        if source_path != target_path:
            updated = remove_member(raw, source_path[:-1], server_name)
            # V1 interprets every key under mcp as a server. Remove an empty V2
            # wrapper, but leave other servers for the user to migrate.
            remaining = json.loads(strip_jsonc_comments(updated))["mcp"]
            if schema == 1 and "servers" in remaining:
                if remaining["servers"] != {}:
                    raise ValueError("Other V2 MCP servers exist in this file. Migrate those entries before switching to V1.")
                updated = remove_member(updated, ("mcp",), "servers")
            updated = insert_server_entry(updated, server_name, entry, schema)
            write_config(path, updated)
            updated_paths.append(path)
            continue
        spans = object_spans(raw)
        span = spans.get(source_path)
        if span is None:
            raise ValueError(f"Could not locate managed MCP server '{server_name}' in {path}")
        open_start, _open_end, close_start, _children, _first_key = span
        line_start = raw.rfind("\n", 0, open_start) + 1
        indent_match = re.match(r"[ \t]*", raw[line_start:open_start])
        indent = indent_match.group(0) if indent_match else ""
        replacement = json.dumps(entry, ensure_ascii=False, indent=2).replace("\n", "\n" + indent)
        updated = raw[:open_start] + replacement + raw[close_start + 1:]
        json.loads(strip_jsonc_comments(updated))
        write_config(path, updated)
        updated_paths.append(path)
    if not updated_paths:
        raise ValueError(f"No app-managed OpenCode MCP server '{server_name}' was found")
    return updated_paths[-1]


def add_entry(directory: Path, server_name: str, entry: object, schema: int = 2) -> Path:
    if not isinstance(entry, dict):
        raise ValueError("An OpenCode MCP server entry must be a JSON object")
    if server_exists(directory, server_name):
        raise ValueError(f"An OpenCode MCP server named '{server_name}' already exists; it was left untouched")

    paths = config_files(directory)
    path = paths[-1] if paths else directory / "opencode.jsonc"
    source = path.read_text(encoding="utf-8-sig") if path.exists() else "{}\n"
    source = insert_server_entry(source, server_name, entry, schema)
    write_config(path, source)
    return path


def replace_managed_entry(directory: Path, server_name: str, owner_marker: str, entry: object, version: str = "") -> Path:
    """Add or refresh a simple app-owned local MCP entry without touching user entries."""
    if not isinstance(entry, dict):
        raise ValueError("An OpenCode MCP server entry must be a JSON object")
    locations_found: list[tuple[Path, str, tuple[str, ...], dict]] = []
    for path in config_files(directory):
        raw = path.read_text(encoding="utf-8-sig")
        parsed = json.loads(strip_jsonc_comments(raw))
        locations = server_locations(parsed, server_name)
        if len(locations) > 1:
            raise ValueError(f"OpenCode MCP server '{server_name}' is defined twice in {path}")
        if locations:
            location = locations[0]
            parent = parsed["mcp"] if len(location) == 2 else parsed["mcp"]["servers"]
            locations_found.append((path, raw, location, parent[server_name]))
    schema = search_config_version(version)
    if schema == 2:
        entry = {"codemode": False, "protocol": "legacy", **entry}
    if not locations_found:
        return add_entry(directory, server_name, entry, schema)
    if len(locations_found) > 1:
        raise ValueError(f"OpenCode MCP server '{server_name}' is defined in multiple config files")

    path, raw, location, current = locations_found[0]
    markers = [marker.strip().lower() for marker in owner_marker.split("|") if marker.strip()]
    current_command = current.get("command") if isinstance(current, dict) else None
    command_text = " ".join(str(part) for part in current_command).lower() if isinstance(current_command, list) else ""
    managed_command = any(marker in command_text for marker in markers)
    if isinstance(current_command, list) and "rag_pipeline.py" in command_text and "mcp" in current_command:
        managed_command = True
    if (
        not isinstance(current, dict)
        or not managed_command
        or not set(current).issubset({"type", "command", "environment", "codemode", "protocol"})
        or current.get("type") != "local"
        or not isinstance(current_command, list)
        or current.get("environment", {}) != {}
    ):
        raise ValueError(f"OpenCode MCP server '{server_name}' is not a recognized app-managed RAG entry; it was left unchanged")

    target_location = ("mcp", server_name) if schema == 1 else ("mcp", "servers", server_name)
    if version and location != target_location:
        updated = remove_member(raw, location[:-1], server_name)
        remaining = json.loads(strip_jsonc_comments(updated))["mcp"]
        if schema == 1 and "servers" in remaining:
            if remaining["servers"]:
                raise ValueError(f"{path} still contains other V2 MCP servers. Migrate those before switching to V1.")
            updated = remove_member(updated, ("mcp",), "servers")
        updated = insert_server_entry(updated, server_name, entry, schema)
        write_config(path, updated)
        return path

    if not version and len(location) == 2:
        entry = {key: value for key, value in entry.items() if key not in ("codemode", "protocol")}
    spans = object_spans(raw)
    span = spans.get(location)
    if span is None:
        raise ValueError(f"Could not locate managed MCP server '{server_name}' in {path}")
    open_start, _open_end, close_start, _children, _first_key = span
    line_start = raw.rfind("\n", 0, open_start) + 1
    indent_match = re.match(r"[ \t]*", raw[line_start:open_start])
    indent = indent_match.group(0) if indent_match else ""
    replacement = json.dumps(entry, ensure_ascii=False, indent=2).replace("\n", "\n" + indent)
    updated = raw[:open_start] + replacement + raw[close_start + 1:]
    json.loads(strip_jsonc_comments(updated))
    write_config(path, updated)
    return path


def insert_server_entry(source: str, server_name: str, entry: dict, schema: int) -> str:
    value = json.loads(strip_jsonc_comments(source))
    if not isinstance(value, dict):
        raise ValueError("OpenCode config must contain a JSON object")
    mcp = value.get("mcp")
    if mcp is None:
        servers = {server_name: entry}
        return insert_member(source, (), "mcp", servers if schema == 1 else {"servers": servers})
    if not isinstance(mcp, dict):
        raise ValueError("OpenCode config 'mcp' must be an object")
    if schema == 1:
        if mcp.get("servers") == {}:
            source = remove_member(source, ("mcp",), "servers")
        elif isinstance(mcp.get("servers"), dict) and "type" not in mcp["servers"]:
            raise ValueError("Other V2 MCP servers exist in this file. Migrate those entries before switching to V1.")
        return insert_member(source, ("mcp",), server_name, entry)
    if "servers" not in mcp:
        return insert_member(source, ("mcp",), "servers", {server_name: entry})
    if not isinstance(mcp["servers"], dict):
        raise ValueError("OpenCode config 'mcp.servers' must be an object")
    return insert_member(source, ("mcp", "servers"), server_name, entry)


def remove_member(source: str, parent_path: tuple[str, ...], key: str) -> str:
    spans = object_spans(source)
    if parent_path not in spans or key not in spans[parent_path][3]:
        return source
    open_start, _open_end, close_start, children, _first_key = spans[parent_path]
    value_start, value_end = children[key]
    items = tokens(source)
    open_index = next(i for i, item in enumerate(items) if item[2] == open_start)
    value_index = next(i for i, item in enumerate(items) if item[2] == value_start)
    key_index = value_index - 2
    key_start = items[key_index][2]
    close_index = next(i for i, item in enumerate(items) if item[2] == close_start)
    value_end_index = next(i for i, item in enumerate(items) if item[3] == value_end)
    trailing_comma = items[value_end_index + 1] if value_end_index + 1 < close_index and items[value_end_index + 1][0] == "," else None
    ordered_keys = list(children)
    property_index = ordered_keys.index(key)
    has_previous = property_index > 0
    has_next = property_index + 1 < len(ordered_keys)

    line_start = source.rfind("\n", 0, key_start) + 1
    removal_start = line_start if not source[line_start:key_start].strip() else key_start
    if has_next:
        if trailing_comma is None:
            raise ValueError(f"Could not find the separator after OpenCode config key {key}")
        removal_end = trailing_comma[3]
    elif has_previous:
        previous_value_end = children[ordered_keys[property_index - 1]][1]
        previous_comma = next((item for item in items if previous_value_end <= item[2] < key_start and item[0] == ","), None)
        if previous_comma is None:
            raise ValueError(f"Could not find the separator before OpenCode config key {key}")
        removal_start = previous_comma[2]
        removal_end = trailing_comma[3] if trailing_comma else value_end
    else:
        removal_end = trailing_comma[3] if trailing_comma else value_end

    updated = source[:removal_start] + source[removal_end:]
    json.loads(strip_jsonc_comments(updated))
    return updated


def remove_server(directory: Path, server_name: str, owner_marker: str = "") -> int:
    removed = 0
    for path in config_files(directory):
        raw = path.read_text(encoding="utf-8-sig")
        parsed = json.loads(strip_jsonc_comments(raw))
        if not isinstance(parsed, dict):
            raise ValueError(f"{path} must contain a JSON object")
        updated = raw
        markers = [marker.strip().lower() for marker in owner_marker.split("|") if marker.strip()]
        for location in server_locations(parsed, server_name):
            mcp = parsed["mcp"]
            parent = mcp if len(location) == 2 else mcp["servers"]
            entry_text = json.dumps(parent[server_name], ensure_ascii=False).lower()
            if all(marker in entry_text for marker in markers):
                updated = remove_member(updated, location[:-1], server_name)
        if updated != raw:
            write_config(path, updated)
            removed += 1
    return removed


def main() -> int:
    mode = "protocol"
    args = sys.argv[1:]
    if args and args[0] in (
        "--add", "--add-entry", "--check", "--remove", "--replace-managed",
        "--install-search-instructions", "--remove-search-instructions", "--replace-managed-entry",
        "--search-instructions-status", "--status",
    ):
        mode = args.pop(0)[2:]
    if (mode == "protocol" and len(args) != 2) or (mode == "check" and len(args) != 2) or (mode == "status" and (len(args) not in (3, 4) or (len(args) == 4 and args[3] != "windows-docker"))) or (mode == "remove" and len(args) not in (2, 3)) or (mode in ("add", "replace-managed") and len(args) not in (5, 6)) or (mode == "add-entry" and len(args) != 3) or (mode == "replace-managed-entry" and len(args) not in (4, 5)) or (mode in ("install-search-instructions", "search-instructions-status") and len(args) != 1) or (mode == "remove-search-instructions" and len(args) not in (1, 2)):
        print("Usage: set-opencode-mcp-protocol.py CONFIG_DIRECTORY SERVER_NAME | --check CONFIG_DIRECTORY SERVER_NAME | --status CONFIG_DIRECTORY SERVER_NAME OWNER_MARKER | --remove CONFIG_DIRECTORY SERVER_NAME [OWNER_MARKER] | --add CONFIG_DIRECTORY SERVER_NAME DOCKER_PATH NETWORK IMAGE [OPENCODE_VERSION] | --replace-managed CONFIG_DIRECTORY SERVER_NAME DOCKER_PATH NETWORK IMAGE [OPENCODE_VERSION] | --add-entry CONFIG_DIRECTORY SERVER_NAME JSON|- | --replace-managed-entry CONFIG_DIRECTORY SERVER_NAME OWNER_MARKER JSON|- | --install-search-instructions CONFIG_DIRECTORY | --remove-search-instructions CONFIG_DIRECTORY [REMOVE_EMPTY_FILE] | --search-instructions-status CONFIG_DIRECTORY", file=sys.stderr)
        return 2
    directory = Path(args[0])
    if mode in ("install-search-instructions", "remove-search-instructions", "search-instructions-status"):
        try:
            if mode == "install-search-instructions":
                created = install_search_guidance(directory)
                print("created" if created else "existing")
            elif mode == "search-instructions-status":
                print("enabled" if search_guidance_enabled(directory) else "disabled")
            else:
                remove_empty_file = len(args) == 2 and args[1].lower() in ("1", "true", "yes")
                print("removed" if remove_search_guidance(directory, remove_empty_file) else "absent")
            return 0
        except (OSError, ValueError) as error:
            print(f"Could not safely update global OpenCode search instructions: {error}", file=sys.stderr)
            return 1
    server_name = args[1]
    if mode == "status":
        try:
            print(json.dumps({"status": managed_server_status(directory, server_name, args[2], windows_docker=len(args) == 4)}))
            return 0
        except (OSError, ValueError, json.JSONDecodeError) as error:
            print(f"Could not safely inspect OpenCode config: {error}", file=sys.stderr)
            return 1
    if mode == "check":
        try:
            if server_exists(directory, server_name):
                print(f"MCP server '{server_name}' is already configured.")
                return 3
            print(f"MCP server '{server_name}' is available.")
            return 0
        except (OSError, ValueError, json.JSONDecodeError) as error:
            print(f"Could not safely inspect OpenCode config: {error}", file=sys.stderr)
            return 1
    if mode == "add":
        try:
            path = add_server(directory, server_name, args[2], args[3], args[4], search_config_version(args[5] if len(args) == 6 else ""))
            print(f"Added MCP server '{server_name}' to {path}.")
            return 0
        except (OSError, ValueError, json.JSONDecodeError) as error:
            print(f"Could not safely configure OpenCode MCP server: {error}", file=sys.stderr)
            return 1
    if mode == "replace-managed":
        try:
            path = replace_managed_server(directory, server_name, args[2], args[3], args[4], search_config_version(args[5] if len(args) == 6 else ""))
            print(f"Updated app-managed MCP server '{server_name}' in {path}.")
            return 0
        except (OSError, ValueError, json.JSONDecodeError) as error:
            print(f"Could not safely update OpenCode MCP server: {error}", file=sys.stderr)
            return 1
    if mode == "add-entry":
        try:
            raw_entry = sys.stdin.read() if args[2] == "-" else args[2]
            entry = json.loads(raw_entry)
            path = add_entry(directory, server_name, entry)
            print(f"Added MCP server '{server_name}' to {path}.")
            return 0
        except (OSError, ValueError, json.JSONDecodeError) as error:
            print(f"Could not safely configure OpenCode MCP server: {error}", file=sys.stderr)
            return 1
    if mode == "replace-managed-entry":
        try:
            raw_entry = sys.stdin.read() if args[3] == "-" else args[3]
            entry = json.loads(raw_entry)
            path = replace_managed_entry(directory, server_name, args[2], entry, args[4] if len(args) == 5 else "")
            print(f"Added or refreshed app-managed MCP server '{server_name}' in {path}.")
            return 0
        except (OSError, ValueError, json.JSONDecodeError) as error:
            print(f"Could not safely update OpenCode MCP server: {error}", file=sys.stderr)
            return 1
    if mode == "remove":
        try:
            removed = remove_server(directory, server_name, args[2] if len(args) == 3 else "")
            print(f"Removed '{server_name}' from {removed} OpenCode config file(s)." if removed else f"No managed '{server_name}' entry was found.")
            return 0
        except (OSError, ValueError, json.JSONDecodeError) as error:
            print(f"Could not safely remove OpenCode MCP server: {error}", file=sys.stderr)
            return 1
    found = False
    try:
        for name in ("opencode.json", "opencode.jsonc"):
            path = directory / name
            if path.is_file() and patch_server(path, server_name):
                print(f"MCP server '{server_name}' uses the legacy protocol in {name}.")
                found = True
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"Could not safely update the OpenCode MCP protocol setting: {error}", file=sys.stderr)
        return 1
    if not found:
        print(f"MCP server '{server_name}' was not found in OpenCode global config.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
