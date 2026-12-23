"""How agents reach Claude. Nothing connects to the app from outside: it makes the calls.

Two ways, and an agent does the same job through either:

    api          the Claude API, with an API key or an `ant auth login` sign-in
    claude-code  the `claude` command, using whatever account Claude Code is signed in to
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import schemas

DEFAULT_MODEL = "claude-opus-5-6"
MAX_TURNS = 12  # API requests in one agent's work, counting paused searches and corrections


class AgentError(Exception):
    """An agent did not give a usable answer; the message is shown to the user."""


@dataclass
class Result:
    data: dict
    usage: dict = field(default_factory=lambda: {"input": 0, "output": 0, "cost": None, "seconds": 0})


def _describe(tool: str, args: dict) -> str:
    if tool.lower() in ("web_search", "websearch") and args.get("query"):
        return f"Searched for “{args['query']}”"
    if tool.lower() in ("web_fetch", "webfetch") and args.get("url"):
        return f"Opened {args['url']}"
    return ""


class ApiBackend:
    name = "api"

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium", searches: int = 12,
                 client=None):
        import anthropic

        self.model, self.effort, self.searches = model, effort, searches
        self.client = client or anthropic.AsyncAnthropic()

    async def run(self, system: str, prompt: str, schema: dict, web: bool,
                  activity: Callable[[str], None]) -> Result:
        import anthropic

        tools = [{"name": "submit", "description": "Hand in your finished work. Call this once, at the end.",
                  "strict": True, "input_schema": schema}]
        if web:
            tools = [{"type": "web_search_20260318", "name": "web_search", "max_uses": self.searches},
                     {"type": "web_fetch_20260318", "name": "web_fetch", "max_uses": self.searches * 2},
                     *tools]
        messages = [{"role": "user", "content": prompt + "\n\nWhen you are done, call the submit tool."}]
        usage = {"input": 0, "output": 0, "cost": None, "seconds": 0}
        started, extra = time.monotonic(), {}
        try:
            for _ in range(MAX_TURNS):
                async with self.client.beta.messages.stream(
                    model=self.model, max_tokens=64000, system=system, messages=messages, tools=tools,
                    output_config={"effort": self.effort}, cache_control={"type": "ephemeral"},
                    # If a safety check declines a harmless question, another Claude model answers it.
                    betas=["server-side-fallback-2026-07-01"], fallbacks="default", **extra,
                ) as stream:
                    async for event in stream:
                        if event.type == "content_block_stop" and event.content_block.type == "server_tool_use":
                            line = _describe(event.content_block.name, dict(event.content_block.input or {}))
                            if line:
                                activity(line)
                    reply = await stream.get_final_message()
                used = reply.usage
                usage["input"] += (used.input_tokens + (used.cache_creation_input_tokens or 0)
                                   + (used.cache_read_input_tokens or 0))
                usage["output"] += used.output_tokens
                usage["seconds"] = round(time.monotonic() - started, 1)
                if getattr(reply, "container", None):
                    extra = {"container": reply.container.id}
                if reply.stop_reason == "pause_turn":
                    messages.append({"role": "assistant", "content": reply.content})
                    continue
                if reply.stop_reason == "schema_enforcement_failed":
                    continue  # that reply can't be used; asking again can work
                calls = [b for b in reply.content if b.type == "tool_use"]
                if reply.stop_reason == "tool_use" and calls:
                    wrong = schemas.problems(schema, calls[0].input)
                    if not wrong:
                        return Result(calls[0].input, usage)
                    messages += [{"role": "assistant", "content": reply.content},
                                 {"role": "user", "content": [
                                     {"type": "tool_result", "tool_use_id": c.id, "is_error": True,
                                      "content": "; ".join(wrong[:5])} for c in calls]}]
                    continue
                if reply.stop_reason != "end_turn":
                    raise AgentError(f"Claude stopped early ({reply.stop_reason})")
                messages += [{"role": "assistant", "content": reply.content},
                             {"role": "user", "content": "Now hand in your work with the submit tool."}]
        except anthropic.AuthenticationError:
            raise AgentError("The Claude API did not accept your key. Check ANTHROPIC_API_KEY.") from None
        except anthropic.RateLimitError:
            raise AgentError("The Claude API's rate limit was reached. Wait a little, then resume.") from None
        except anthropic.APIStatusError as err:
            raise AgentError(f"The Claude API answered {err.status_code}: {err.message}") from None
        except anthropic.APIConnectionError:
            raise AgentError("Could not reach the Claude API. Check your connection, then resume.") from None
        raise AgentError("The agent never handed in its work")


class ClaudeCodeBackend:
    name = "claude-code"

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium", searches: int = 12,
                 command: str | None = None):
        self.model, self.effort, self.searches = model, effort, searches
        self.command = command or shutil.which("claude") or "claude"

    def args(self, system: str, schema: dict, web: bool) -> list[str]:
        tools = "WebSearch,WebFetch" if web else ""
        out = [self.command, "-p", "--output-format", "stream-json", "--verbose",
               "--model", self.model, "--effort", self.effort, "--system-prompt", system,
               "--json-schema", json.dumps(schema), "--tools", tools,
               # Only this app's instructions: none of the user's own settings, tools or history.
               "--strict-mcp-config", "--setting-sources", "", "--no-session-persistence"]
        return out + (["--allowedTools", tools] if web else [])

    async def run(self, system: str, prompt: str, schema: dict, web: bool,
                  activity: Callable[[str], None]) -> Result:
        if web:
            prompt += f"\n\nUse at most about {self.searches} searches."
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="agentflow-") as folder:
            try:
                process = await asyncio.create_subprocess_exec(
                    *self.args(system, schema, web), cwd=folder, limit=64 * 1024 * 1024,
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE)
            except OSError:
                raise AgentError("The claude command was not found. Install Claude Code, or set "
                                 "ANTHROPIC_API_KEY.") from None
            try:
                errors = asyncio.create_task(process.stderr.read())
                final = None
                try:
                    process.stdin.write(prompt.encode())
                    await process.stdin.drain()
                    process.stdin.close()
                except (BrokenPipeError, ConnectionResetError):
                    pass  # it ended early; its output says why
                async for line in process.stdout:
                    try:
                        message = json.loads(line)
                    except ValueError:
                        continue
                    if message.get("type") == "result":
                        final = message
                    elif message.get("type") == "assistant":
                        for part in message["message"].get("content", []):
                            if part.get("type") == "tool_use":
                                text = _describe(part["name"], part.get("input") or {})
                                if text:
                                    activity(text)
                await process.wait()
            finally:
                if process.returncode is None:  # the run was stopped
                    process.kill()
                    await process.wait()
        if final is None:
            detail = (await errors).decode(errors="replace").strip().splitlines()
            raise AgentError("Claude Code ended without an answer" + (f": {detail[-1]}" if detail else ""))
        if final.get("is_error") or final.get("structured_output") is None:
            raise AgentError(f"Claude Code: {final.get('result') or final.get('subtype') or 'no answer'}")
        wrong = schemas.problems(schema, final["structured_output"])
        if wrong:
            raise AgentError("The agent's answer had the wrong shape: " + "; ".join(wrong[:3]))
        used = final.get("usage") or {}
        return Result(final["structured_output"], {
            "input": sum(used.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens",
                                                    "cache_read_input_tokens")),
            "output": used.get("output_tokens") or 0, "cost": final.get("total_cost_usd"),
            "seconds": round(time.monotonic() - started, 1)})


def has_api_credentials() -> bool:
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    home = Path(os.environ.get("ANTHROPIC_CONFIG_DIR") or Path.home() / ".config" / "anthropic")
    return (home / "credentials").is_dir() and any((home / "credentials").iterdir())


def pick(choice: str = "auto") -> str:
    """Which backend to use: 'api', 'claude-code', or '' when neither is set up."""
    if choice != "auto":
        return choice
    if has_api_credentials():
        return "api"
    return "claude-code" if shutil.which("claude") else ""


def make(choice: str, **options):
    return {"api": ApiBackend, "claude-code": ClaudeCodeBackend}[choice](**options)
