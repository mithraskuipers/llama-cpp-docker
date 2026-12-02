#!/usr/bin/env python3
"""Set one OpenCode MCP server protocol while preserving JSONC comments."""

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
    mode = stat.S_IMODE(path.stat().st_mode)
    prefix = "\ufeff" if had_bom else ""
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(prefix + updated)
    os.chmod(temporary, mode)
    os.replace(temporary, path)
    return True


def main() -> int:
    if len(sys.argv) != 3:
        print("Usage: set-opencode-mcp-protocol.py CONFIG_DIRECTORY SERVER_NAME", file=sys.stderr)
        return 2
    directory = Path(sys.argv[1])
    server_name = sys.argv[2]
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
