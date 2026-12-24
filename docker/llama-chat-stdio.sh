#!/usr/bin/env bash
set -euo pipefail

case "${1:-}" in
    llama-cpp-chat-rag|llama-cpp-chat-search) host="$1" ;;
    *) echo "Unknown Llama Chat MCP service." >&2; exit 2 ;;
esac

exec 3<>"/dev/tcp/$host/8766"
exec 4<&0
cat <&3 &
reader=$!
cat <&4 >&3 &
writer=$!
cleanup() {
    kill "$reader" "$writer" 2>/dev/null || true
    wait "$reader" "$writer" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 1' TERM INT
wait -n "$reader" "$writer"
