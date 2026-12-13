"""MCP protocol handling, tool results and stdio framing."""

import io
import json
from types import SimpleNamespace

import pytest

from app.mcp_server import MCP_PROTOCOL_VERSION, MCPServer, run_stdio

SOURCE = '''"""Greeting module."""
from pkg.names import default_name


def greet(name=None):
    """Build a greeting."""
    return "Hello " + (name or default_name())
'''
NAMES = '''def default_name():
    """Return the fallback name."""
    return "world"
'''
TOOL_NAMES = {"list_repositories", "search_code", "ask_codebase", "read_verified_lines",
              "get_module_docs", "get_architecture"}


@pytest.fixture
def indexed(tmp_path):
    from app.services.local_store import LocalWorkspaceStore

    package = tmp_path / "sample" / "pkg"
    package.mkdir(parents=True)
    (package / "greeting.py").write_bytes(SOURCE.encode("utf-8"))
    (package / "names.py").write_bytes(NAMES.encode("utf-8"))
    store = LocalWorkspaceStore(tmp_path / "workspace.db")
    repo_id = store.index_local_repo(tmp_path / "sample", name="sample")["id"]
    return MCPServer(store), repo_id


@pytest.fixture
def server():
    """A server whose store is never reached by protocol-level messages."""
    return MCPServer(SimpleNamespace())


def _request(method, request_id=1, **params):
    return {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}


def _call(server, name, **arguments):
    return server.handle_message(_request("tools/call", name=name, arguments=arguments))


def _data(response):
    """Return a successful tool payload after checking both representations agree."""
    result = response["result"]
    assert not result.get("isError"), result
    assert result["content"][0]["type"] == "text"
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
    return result["structuredContent"]


# ── Protocol ─────────────────────────────────────────────

def test_initialize(server):
    response = server.handle_message(_request("initialize", protocolVersion=MCP_PROTOCOL_VERSION))
    assert (response["jsonrpc"], response["id"]) == ("2.0", 1)
    assert response["result"]["protocolVersion"] == "2024-11-05"
    assert "tools" in response["result"]["capabilities"]
    assert response["result"]["serverInfo"]["name"]


def test_initialized_notification_has_no_response(server):
    assert server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_ping(server):
    assert server.handle_message(_request("ping", "abc")) == {"jsonrpc": "2.0", "id": "abc", "result": {}}


def test_tools_list_describes_every_tool(server):
    tools = {tool["name"]: tool for tool in server.handle_message(_request("tools/list"))["result"]["tools"]}
    assert tools.keys() == TOOL_NAMES
    for tool in tools.values():
        assert tool["description"] and tool["inputSchema"]["type"] == "object"
    search = tools["search_code"]["inputSchema"]
    assert search["required"] == ["repository_id", "query"]
    assert search["properties"]["top_k"]["default"] == 5
    read = tools["read_verified_lines"]["inputSchema"]
    assert read["required"] == ["repository_id", "file_path"]
    assert (read["properties"]["start_line"]["default"], read["properties"]["end_line"]["default"]) == (1, 80)
    assert tools["get_module_docs"]["inputSchema"]["required"] == ["repository_id"]


@pytest.mark.parametrize("message, code", [
    ([], -32600),
    ({"jsonrpc": "1.0", "id": 1, "method": "ping"}, -32600),
    ({"jsonrpc": "2.0", "id": 1}, -32600),
    ({"jsonrpc": "2.0", "id": 1, "method": "nope"}, -32601),
    ({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": []}, -32602),
])
def test_invalid_requests(server, message, code):
    assert server.handle_message(message)["error"]["code"] == code


def test_unknown_tool(server):
    error = _call(server, "delete_everything")["error"]
    assert error["code"] == -32602 and "delete_everything" in error["message"]


@pytest.mark.parametrize("name, arguments", [
    ("search_code", {"repository_id": 1}),
    ("search_code", {"repository_id": "1", "query": "x"}),
    ("search_code", {"repository_id": True, "query": "x"}),
    ("search_code", {"repository_id": 1, "query": " "}),
    ("search_code", {"repository_id": 1, "query": "x", "top_k": 0}),
    ("search_code", {"repository_id": 1, "query": "x", "extra": 1}),
    ("read_verified_lines", {"repository_id": 1, "file_path": "a.py", "start_line": 9, "end_line": 2}),
    ("get_architecture", {}),
])
def test_invalid_tool_arguments(server, name, arguments):
    assert _call(server, name, **arguments)["error"]["code"] == -32602


def test_unexpected_store_failure_hides_details():
    def fail(**_):
        raise RuntimeError("secret path")

    error = _call(MCPServer(SimpleNamespace(list_repositories=fail)), "list_repositories")["error"]
    assert error["code"] == -32603 and "secret" not in error["message"]


def test_start_line_alone_reads_one_window():
    seen = []

    def read(repo_id, file_path, start_line, end_line):
        seen.append((start_line, end_line))
        return {"lines": [{"line_number": start_line, "text": "x"}], "total_lines": 500}

    server = MCPServer(SimpleNamespace(get_file_content=read))
    _data(_call(server, "read_verified_lines", repository_id=1, file_path="a.py"))
    _data(_call(server, "read_verified_lines", repository_id=1, file_path="a.py", start_line=200))
    assert seen == [(1, 80), (200, 279)]


# ── Tools over an indexed workspace ──────────────────────

def test_list_repositories(indexed):
    server, repo_id = indexed
    data = _data(_call(server, "list_repositories"))
    assert [(repo["id"], repo["name"]) for repo in data["repositories"]] == [(repo_id, "sample")]


def test_search_code(indexed):
    server, repo_id = indexed
    data = _data(_call(server, "search_code", repository_id=repo_id, query="greet", top_k=3))
    assert "pkg/greeting.py" in json.dumps(data)


def test_ask_codebase(indexed):
    server, repo_id = indexed
    data = _data(_call(server, "ask_codebase", repository_id=repo_id,
                       question="Where is the greet function defined?"))
    assert "pkg/greeting.py" in json.dumps(data)


def test_read_verified_lines(indexed):
    server, repo_id = indexed
    data = _data(_call(server, "read_verified_lines", repository_id=repo_id,
                       file_path="pkg/greeting.py", start_line=5, end_line=7))
    assert [line["text"] for line in data["lines"]] == SOURCE.splitlines()[4:7]
    assert [line["line_number"] for line in data["lines"]] == [5, 6, 7]


def test_get_module_docs(indexed):
    server, repo_id = indexed
    assert len(_data(_call(server, "get_module_docs", repository_id=repo_id))["modules"]) == 2
    data = _data(_call(server, "get_module_docs", repository_id=repo_id, file_path="pkg/greeting.py"))
    assert [module["module_docstring"] for module in data["modules"]] == ["Greeting module."]


def test_get_architecture(indexed):
    server, repo_id = indexed
    edges = _data(_call(server, "get_architecture", repository_id=repo_id))["edges"]
    assert [(edge["source"], edge["target"]) for edge in edges] == [("pkg/greeting.py", "pkg/names.py")]


@pytest.mark.parametrize("name, arguments", [
    ("search_code", {"repository_id": 999, "query": "greet"}),
    ("ask_codebase", {"repository_id": 999, "question": "greet?"}),
    ("get_architecture", {"repository_id": 999}),
    ("get_module_docs", {"repository_id": 1, "file_path": "missing.py"}),
    ("read_verified_lines", {"repository_id": 1, "file_path": "../secret.py"}),
    ("read_verified_lines", {"repository_id": 1, "file_path": "pkg/names.py", "start_line": 90}),
])
def test_domain_errors_are_tool_results(indexed, name, arguments):
    server, repo_id = indexed
    if arguments["repository_id"] == 1:
        arguments = dict(arguments, repository_id=repo_id)
    result = _call(server, name, **arguments)["result"]
    assert result["isError"] is True
    assert result["structuredContent"]["error"]


# ── Stdio framing ────────────────────────────────────────

def _frame(message, *headers):
    body = json.dumps(message, ensure_ascii=False).encode("utf-8")
    lines = [*headers, f"Content-Length: {len(body)}"]
    return "\r\n".join(lines).encode("ascii") + b"\r\n\r\n" + body


def _run(server, data):
    """Run bytes through the server and split the output by framing."""
    output = io.BytesIO()
    run_stdio(server, io.BytesIO(data), output)
    output.seek(0)
    replies = []
    while line := output.readline():
        if line.lower().startswith(b"content-length:"):
            assert output.readline() == b"\r\n"
            replies.append(("framed", json.loads(output.read(int(line.split(b":")[1])))))
        else:
            replies.append(("line", json.loads(line)))
    return replies


def test_newline_framing(server):
    messages = [_request("initialize"), {"jsonrpc": "2.0", "method": "notifications/initialized"},
                _request("ping", 2)]
    replies = _run(server, b"\n".join(json.dumps(message).encode() for message in messages))
    assert [(kind, reply["id"]) for kind, reply in replies] == [("line", 1), ("line", 2)]


def test_content_length_framing(server):
    assert [(kind, reply["id"]) for kind, reply in _run(
        server, _frame(_request("initialize")) + _frame(_request("ping", "é"))
    )] == [("framed", 1), ("framed", "é")]


def test_framing_is_detected_per_message(server):
    data = (json.dumps(_request("ping", 1)).encode() + b"\n"
            + _frame(_request("ping", 2), "Content-Type: application/json") + b"\n"
            + json.dumps(_request("ping", 3)).encode() + b"\r\n")
    assert [(kind, reply["id"]) for kind, reply in _run(server, data)] == [
        ("line", 1), ("framed", 2), ("line", 3)]


def test_text_streams(server):
    body = json.dumps(_request("ping", "é"), ensure_ascii=False)
    data = f"Content-Length: {len(body.encode('utf-8'))}\r\n\r\n{body}\n" + json.dumps(_request("ping", 2)) + "\n"
    output = io.StringIO()
    run_stdio(server, io.StringIO(data, newline=""), output)
    assert output.getvalue().startswith("Content-Length: ")
    assert output.getvalue().endswith('{"jsonrpc": "2.0", "id": 2, "result": {}}\n')


@pytest.mark.parametrize("bad", [b"{not json\n", b"Content-Length: x\r\n\r\n", b"\xff\xfe\n"])
def test_parse_errors_do_not_stop_the_server(server, bad):
    replies = [reply for _, reply in _run(server, bad + json.dumps(_request("ping", 7)).encode() + b"\n")]
    assert replies[0]["error"]["code"] == -32700 and replies[0]["id"] is None
    assert replies[-1] == {"jsonrpc": "2.0", "id": 7, "result": {}}
