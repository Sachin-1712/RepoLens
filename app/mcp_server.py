"""Read indexed workspace evidence over JSON-RPC on standard input/output."""

import argparse
import contextlib
import json
import logging
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Optional

if TYPE_CHECKING:
    from app.services.local_store import LocalWorkspaceStore

MCP_PROTOCOL_VERSION = "2024-11-05"
MAX_MESSAGE_BYTES = 16 * 1024 * 1024

logger = logging.getLogger(__name__)


def _tool(name, description, **properties):
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "required": [key for key, spec in properties.items() if "default" not in spec],
            "additionalProperties": False,
        },
    }


POSITIVE = {"type": "integer", "minimum": 1}
TEXT = {"type": "string", "minLength": 1}
TOOLS = [
    _tool("list_repositories", "List indexed repositories."),
    _tool("search_code", "Find code spans matching a query.", repository_id=POSITIVE,
          query=TEXT, top_k=dict(POSITIVE, default=5)),
    _tool("ask_codebase", "Answer a question with indexed evidence.", repository_id=POSITIVE,
          question=TEXT),
    _tool("read_verified_lines", "Read an inclusive one-based source range.",
          repository_id=POSITIVE, file_path=TEXT, start_line=dict(POSITIVE, default=1),
          end_line=dict(POSITIVE, default=80)),
    _tool("get_module_docs", "Read AST documentation for one file or the repository.",
          repository_id=POSITIVE, file_path={"type": ["string", "null"], "minLength": 1, "default": None}),
    _tool("get_architecture", "Read the indexed import graph.", repository_id=POSITIVE),
]


def _arguments(schema, args):
    properties = schema["properties"]
    if not isinstance(args, dict) or args.keys() - properties.keys():
        raise ValueError("Invalid tool arguments")
    values = {}
    for key, spec in properties.items():
        value = args.get(key, spec.get("default"))
        if value is None and spec.get("default", 0) is None:
            continue
        if spec["type"] == "integer":
            if type(value) is not int or value < spec["minimum"]:
                raise ValueError(f"Expected positive integer: {key}")
        elif not isinstance(value, str) or not value.strip():
            raise ValueError(f"Expected nonempty string: {key}")
        values[key] = value
    # Without an explicit end, read one default-sized window from the requested start.
    if "end_line" in properties and "end_line" not in args:
        values["end_line"] = values["start_line"] + properties["end_line"]["default"] - 1
    if values.get("start_line", 1) > values.get("end_line", 1):
        raise ValueError("Invalid line range")
    return values


def _error(request_id, code, message):
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _result(data, failed=False):
    result = {"content": [{"type": "text", "text": json.dumps(data, indent=2, default=str)}],
              "structuredContent": data}
    if failed:
        result["isError"] = True
    return result


class MCPServer:
    def __init__(self, store: "LocalWorkspaceStore"):
        self.store = store

    def _call(self, name, args):
        if name == "list_repositories":
            return self.store.list_repositories(limit=100)
        repo_id = args.pop("repository_id")
        if name == "search_code":
            return self.store.search_code(repo_id, **args)
        if name == "ask_codebase":
            return self.store.answer_question(repo_id, **args)
        if name == "read_verified_lines":
            content = self.store.get_file_content(repo_id, **args)
            if content and not content["lines"]:
                raise ValueError(f"No lines in range; the file has {content['total_lines']} lines")
            return content
        if name == "get_architecture":
            return self.store.get_architecture(repo_id)
        docs = self.store.get_docs(repo_id)
        if docs and "file_path" in args:
            modules = [module for module in docs["modules"] if module["file_path"] == args["file_path"]]
            return dict(docs, modules=modules) if modules else None
        return docs

    def handle_message(self, message: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not isinstance(message, dict):
            return _error(None, -32600, "Invalid request")
        if message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            return _error(message.get("id"), -32600, "Invalid request")
        if "id" not in message:
            return None
        request_id = message["id"]
        method = message["method"]
        params = message.get("params", {})
        if not isinstance(params, dict):
            return _error(request_id, -32602, "Invalid params")
        if method == "initialize":
            result = {"protocolVersion": MCP_PROTOCOL_VERSION, "capabilities": {"tools": {}},
                      "serverInfo": {"name": "repolens", "version": "1.0.0"}}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            name = params.get("name")
            tool = next((tool for tool in TOOLS if tool["name"] == name), None)
            if not tool:
                return _error(request_id, -32602, f"Unknown tool: {name}")
            try:
                args = _arguments(tool["inputSchema"], params.get("arguments", {}))
            except ValueError as exc:
                return _error(request_id, -32602, str(exc))
            try:
                data = self._call(name, args)
                if data is None:
                    raise ValueError("Repository or file not found")
                result = _result(data, bool(data.get("error")))
            except (ValueError, LookupError, FileNotFoundError) as exc:
                result = _result({"error": str(exc)}, True)
            except Exception:
                logger.exception("Tool %s failed", name)
                return _error(request_id, -32603, "Internal workspace error")
        else:
            return _error(request_id, -32601, "Method not found")
        return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _payload(stream, header):
    """Read one framed body; Content-Length counts UTF-8 bytes even on text streams."""
    length = None
    while header.strip():
        name, _, value = header.partition(":")
        if name.strip().lower() == "content-length":
            length = int(value)
        header = stream.readline()
        header = header.decode("utf-8") if isinstance(header, bytes) else header
    if length is None or not 0 <= length <= MAX_MESSAGE_BYTES:
        raise ValueError("Invalid content length")
    if isinstance(stream.read(0), bytes):
        data = stream.read(length)
    else:
        data = bytearray()
        while len(data) < length and (char := stream.read(1)):
            data.extend(char.encode("utf-8"))
    if len(data) != length:
        raise ValueError("Truncated message")
    return data


def run_stdio(server: MCPServer, stdin=None, stdout=None):
    """Serve until EOF, answering each message in the framing it arrived in."""
    stdin = sys.stdin if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    reader = getattr(stdin, "buffer", stdin)
    writer = getattr(stdout, "buffer", stdout)
    while line := reader.readline():
        if not line.strip():
            continue
        framed = False
        try:
            header = line.decode("utf-8") if isinstance(line, bytes) else line
            framed = header.lower().startswith(("content-length:", "content-type:"))
            message = json.loads(_payload(reader, header) if framed else header)
            response = server.handle_message(message)
        except (ValueError, RecursionError):
            response = _error(None, -32700, "Parse error")
        if response is None:
            continue
        payload = json.dumps(response, default=str)
        payload_bytes = payload.encode("utf-8")
        if framed:
            output_bytes = (
                f"Content-Length: {len(payload_bytes)}\r\n\r\n".encode("ascii")
                + payload_bytes
            )
            output_text = f"Content-Length: {len(payload_bytes)}\r\n\r\n{payload}"
        else:
            output_bytes = payload_bytes + b"\n"
            output_text = payload + "\n"
        try:
            writer.write(output_bytes)
        except TypeError:
            writer.write(output_text)
        writer.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", default=os.environ.get("REPOLENS_LOCAL_WORKSPACE_DIR") or ".cache/workspace")
    args = parser.parse_args()
    os.environ["ENABLE_LOCAL_STORE"] = "true"
    os.environ["LOCAL_WORKSPACE_DIR"] = str(Path(args.workspace).resolve())
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    # stdout carries only protocol messages; anything a library prints goes to stderr.
    protocol_out = sys.stdout
    with contextlib.redirect_stdout(sys.stderr):
        from app.services.local_store import get_local_store

        run_stdio(MCPServer(get_local_store()), stdout=protocol_out)


if __name__ == "__main__":
    main()
