"""Both ways of reaching Claude, against stand-ins that speak the same protocol."""

import asyncio
import json
import os
import stat
import sys

import anthropic
import pytest
import tornado.web

from agentflow import schemas
from agentflow.backends import AgentError, ApiBackend, ClaudeCodeBackend

SCHEMA = schemas.obj(answer=schemas.STR, chance=schemas.INT)
GOOD = {"answer": "yes", "chance": 60}


def message(blocks, stop, container=None):
    """The events the Claude API streams for one reply."""
    start = {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-6", "content": [],
             "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 0}}
    yield {"type": "message_start", "message": start}
    for i, block in enumerate(blocks):
        body = block.get("input")
        yield {"type": "content_block_start", "index": i, "content_block": {**block, "input": {}} if body is not None else {**block, "text": ""}}
        yield {"type": "content_block_delta", "index": i, "delta":
               {"type": "input_json_delta", "partial_json": json.dumps(body)} if body is not None else {"type": "text_delta", "text": block["text"]}}
        yield {"type": "content_block_stop", "index": i}
    yield {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None, "container": container},
           "usage": {"output_tokens": 5}}
    yield {"type": "message_stop"}


def submit(data):
    return {"type": "tool_use", "id": "toolu_1", "name": "submit", "input": data}


def call_api(replies, status=200):
    seen = []

    class Messages(tornado.web.RequestHandler):
        def post(self):
            seen.append(json.loads(self.request.body))
            if status != 200:
                self.set_status(status)
                return self.write({"type": "error", "error": {"type": "authentication_error", "message": "no"}})
            self.set_header("Content-Type", "text/event-stream")
            for event in message(*replies[len(seen) - 1]):
                self.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n")

    async def go():
        server = tornado.web.Application([("/v1/messages", Messages)]).listen(0, "127.0.0.1")
        port = next(iter(server._sockets.values())).getsockname()[1]
        client = anthropic.AsyncAnthropic(api_key="test", base_url=f"http://127.0.0.1:{port}", max_retries=0)
        said = []
        try:
            return await ApiBackend(client=client).run("sys", "ask", SCHEMA, True, said.append), said
        finally:
            await client.close()
            server.stop()

    return seen, go


def test_api_searches_pauses_and_hands_in(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    search = {"type": "server_tool_use", "id": "srvtoolu_1", "name": "web_search", "input": {"query": "loaf prices"}}
    seen, go = call_api([([search], "pause_turn", {"id": "ctr_1", "expires_at": "2027-01-01T00:00:00Z"}),
                         ([{"type": "text", "text": "Done."}], "end_turn"),
                         ([submit({"answer": "yes"})], "tool_use"),
                         ([submit(GOOD)], "tool_use")])
    result, said = asyncio.run(go())
    assert result.data == GOOD and said == ["Searched for “loaf prices”"]
    assert result.usage["input"] == 40 and result.usage["output"] == 20
    assert [t["name"] for t in seen[0]["tools"]] == ["web_search", "web_fetch", "submit"]
    assert "container" not in seen[0] and seen[1]["container"] == "ctr_1"
    for before, after in zip(seen, seen[1:]):  # the conversation is only ever added to
        assert after["messages"][:len(before["messages"])] == before["messages"]
    assert "chance is missing" in json.dumps(seen[3]["messages"][-1])


@pytest.mark.parametrize("replies, status, words", [
    ([([{"type": "text", "text": ""}], "refusal")], 200, "refusal"),
    ([], 401, "ANTHROPIC_API_KEY"),
])
def test_api_problems_are_put_in_words(monkeypatch, replies, status, words):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    _, go = call_api(replies, status)
    with pytest.raises(AgentError, match=words):
        asyncio.run(go())


def claude(tmp_path, lines, code=0, stderr=""):
    script = tmp_path / "claude"
    script.write_text(f"#!{sys.executable}\nimport sys, json, pathlib\n"
                      f"pathlib.Path({str(tmp_path / 'seen.json')!r}).write_text(json.dumps([sys.argv[1:], sys.stdin.read()]))\n"
                      f"print({chr(10).join(json.dumps(x) for x in lines)!r})\n"
                      f"sys.stderr.write({stderr!r}); sys.exit({code})\n")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return ClaudeCodeBackend(command=str(script))


@pytest.mark.skipif(os.name == "nt", reason="needs a script that runs by its first line")
def test_claude_code(tmp_path):
    use = {"type": "tool_use", "name": "WebFetch", "input": {"url": "https://a.example"}}
    backend = claude(tmp_path, [
        {"type": "system"}, {"type": "assistant", "message": {"content": [use]}},
        {"type": "result", "is_error": False, "structured_output": GOOD, "total_cost_usd": 0.12,
         "usage": {"input_tokens": 3, "cache_read_input_tokens": 4, "output_tokens": 5}}])
    said = []
    result = asyncio.run(backend.run("sys", "ask", SCHEMA, True, said.append))
    assert result.data == GOOD and said == ["Opened https://a.example"]
    assert (result.usage["input"], result.usage["output"], result.usage["cost"]) == (7, 5, 0.12)
    args, prompt = json.loads((tmp_path / "seen.json").read_text())
    assert prompt.startswith("ask") and args[args.index("--tools") + 1] == "WebSearch,WebFetch"


@pytest.mark.skipif(os.name == "nt", reason="needs a script that runs by its first line")
@pytest.mark.parametrize("lines, stderr, words", [
    ([{"type": "result", "is_error": True, "result": "Please run /login"}], "", "Please run /login"),
    ([{"type": "result", "is_error": False, "structured_output": {"answer": 1}}], "", "wrong shape"),
    ([], "unknown option --json-schema", "unknown option"),
])
def test_claude_code_problems_are_put_in_words(tmp_path, lines, stderr, words):
    with pytest.raises(AgentError, match=words):
        asyncio.run(claude(tmp_path, lines, 1, stderr).run("sys", "ask", SCHEMA, False, print))


def test_missing_claude_command():
    with pytest.raises(AgentError, match="Install Claude Code"):
        asyncio.run(ClaudeCodeBackend(command="/nowhere/claude").run("s", "p", SCHEMA, False, print))
