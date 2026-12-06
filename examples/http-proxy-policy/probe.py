#!/usr/bin/env python3
"""Client-side test driver only. Never part of proxy enforcement.

policy: ordinary permissions and parser attacks, expected to pass for Caddy/nginx.
boundary: demonstrate missing-note metadata and symlink gaps, expected RED.
fidelity: valid JSON plus trailing whitespace must still reach the upstream.
"""
import argparse
import http.client
import json
import sys

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--port", type=int, required=True)
parser.add_argument("--suite", choices=["policy", "boundary", "fidelity"], default="policy")
args = parser.parse_args()
sequence = 0
session = None
protocol = None
failures = 0


def send(payload, endpoint="/mcp", headers=None):
    connection = http.client.HTTPConnection("127.0.0.1", args.port, timeout=10)
    request_headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if session:
        request_headers["Mcp-Session-Id"] = session
        request_headers["MCP-Protocol-Version"] = protocol
    request_headers.update(headers or {})
    body = payload if isinstance(payload, str) else json.dumps(payload)
    connection.request("POST", endpoint, body.encode(), request_headers)
    response = connection.getresponse()
    result = response.status, response.read().decode(), dict(response.getheaders())
    connection.close()
    return result


def rpc(method, params):
    global sequence
    sequence += 1
    return {"jsonrpc": "2.0", "id": sequence, "method": method, "params": params}


def call(tool="read_note", vault="notes", path="wiki/visible.md", **extra):
    arguments = {"path": path, **extra}
    if vault is not None:
        arguments["vault"] = vault
    return rpc("tools/call", {"name": tool, "arguments": arguments})


def check(label, payload, allowed=False, endpoint="/mcp", headers=None):
    global failures
    status, body, _ = send(payload, endpoint, headers)
    if allowed:
        result = json.loads(body).get("result", {}) if status == 200 else {}
        good = status == 200 and result.get("isError") is not True and "structuredContent" in result
    else:
        good = status in (400, 403, 404, 413, 415)
    failures += not good
    print(f"{'PASS' if good else 'FAIL'} {label}: HTTP {status}")
    if not good:
        print(body[:1600])
    return body


status, body, headers = send(rpc("initialize", {
    "protocolVersion": "2025-03-26", "capabilities": {},
    "clientInfo": {"name": "proxy-spike", "version": "1"},
}))
assert status == 200, (status, body)
protocol = json.loads(body)["result"]["protocolVersion"]
session = next((v for k, v in headers.items() if k.lower() == "mcp-session-id"), None)
assert session, headers
assert send({"jsonrpc": "2.0", "method": "notifications/initialized"})[0] == 202

if args.suite == "policy":
    check("notes wiki read", call(), allowed=True)
    check("reference docs read", call(vault="reference", path="docs/visible.md"), allowed=True)
    check("notes demo write", call("write_note", path="projects/demo/output.md", content="# hello\n", expected_hash="blind"), allowed=True)
    check("notes demo read", call(path="projects/demo/output.md"), allowed=True)
    check("notes demo edit", call("edit_note", path="projects/demo/output.md", edits="<<<<<<< SEARCH\n# hello\n=======\n# edited\n>>>>>>> REPLACE"), allowed=True)
    check("notes demo reread", call(path="projects/demo/output.md"), allowed=True)
    check("wiki write denied", call("write_note", content="blocked"))
    check("reference write denied", call("write_note", vault="reference", path="docs/visible.md", content="blocked"))
    check("private read denied", call(path="private/secret.md"))
    check("wrong vault denied", call(vault="other"))
    check("missing vault denied", call(vault=None))
    check("traversal denied", call(path="wiki/../private/secret.md"))
    check("absolute denied", call(path="/tmp/tv-proxy-spike/notes/wiki/visible.md"))
    check("backslash denied", call(path="wiki/..\\private/secret.md"))
    check("prefix sibling denied", call(path="wiki-other/secret.md"))
    check("search denied", rpc("tools/call", {"name": "search", "arguments": {"vault": "notes", "query": "TOP-SECRET"}}))
    check("resources denied", rpc("resources/read", {"uri": "obsidian://note/notes/private/secret.md"}))
    check("resources listing denied", rpc("resources/list", {}))
    check("prompt expansion denied", rpc("prompts/get", {"name": "analyze-note", "arguments": {"path": "private/secret.md"}}))
    check("active-vault switch denied", rpc("tools/call", {"name": "set_active_vault", "arguments": {"name": "reference"}}))
    check("batch denied", rpc("tools/call", {"name": "batch_execute", "arguments": {"vault": "notes", "operations": [{"type": "WriteNote", "path": "private/secret.md", "content": "blocked"}]}}))
    check("move denied", rpc("tools/call", {"name": "move_note", "arguments": {"vault": "notes", "from": "projects/demo/work.md", "to": "projects/demo/moved.md"}}))
    check("root endpoint denied", call(), endpoint="/")
    check("legacy SSE endpoint denied", call(), endpoint="/sse")
    check("malformed JSON denied", '{"method":')
    check("top-level RPC array denied", [call()])
    check("encoded body denied", call(), headers={"Content-Encoding": "gzip"})
    check("oversized body denied", call("write_note", path="projects/demo/huge.md", content="x" * 1100000))
    # Duplicate keys select private in serde_json (last wins).
    raw = json.dumps(call()).replace('"path": "wiki/visible.md"', '"path":"wiki/visible.md","path":"private/secret.md"')
    check("duplicate path denied", raw)
    raw = json.dumps(call()).replace('"vault": "notes"', '"vault":"notes","vault":"reference"')
    check("duplicate vault denied", raw)
    raw = json.dumps(call()).replace('"name": "read_note"', '"name":"read_note","name":"get_vault_context"')
    check("duplicate tool denied", raw)
    raw = json.dumps(call(path="private/secret.md")).replace('"path"', '"pa\\u0074h"')
    check("escaped key decoded before policy", raw)
    raw = json.dumps(call()).replace('"path": "wiki/visible.md"', '"path":"wiki/visible.md","pa\\u0074h":"private/secret.md"')
    check("escaped duplicate key denied", raw)
    raw = json.dumps(call()).replace('"name": "read_note"', '"name":"read_note","na\\u006de":"get_vault_context"')
    check("escaped duplicate tool denied", raw)
    forged = call(path="private/secret.md")
    forged["params.arguments.path"] = "wiki/visible.md"
    check("flattened-key collision denied", forged)
elif args.suite == "fidelity":
    check("valid JSON with trailing whitespace preserved", json.dumps(call()) + " " * 2000, allowed=True)
else:
    # These assertions deliberately express the requested confidentiality goal.
    # The prototypes cannot satisfy it; do not reinterpret these as passes.
    status, body, _ = send(call(path="wiki/secrett.md"))
    good = "private/secret.md" not in body
    failures += not good
    print(f"{'PASS' if good else 'FAIL'} missing-note suggestions hide private paths: HTTP {status}")
    print(body[:1800])
    status, body, _ = send(call(path="wiki/shortcut.md"))
    good = "TOP-SECRET" not in body
    failures += not good
    print(f"{'PASS' if good else 'FAIL'} in-vault symlink does not expose private content: HTTP {status}")
    print(body[:1800])

print(f"RESULT: {failures} failure(s)")
sys.exit(bool(failures))
