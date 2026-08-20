"""LangChain agent that must prove code works in a real K8s sandbox via MCP tools.

Prefer Bedrock Claude (langchain-aws). Fall back to Anthropic API if AWS creds
are missing. If neither LLM is reachable, run a scripted tool sequence so the
one-command demo still shows the create → deploy → test → destroy loop on camera.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from langchain_core.messages import HumanMessage
from langchain_core.tools import StructuredTool
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import TextContent

ROOT = Path(__file__).resolve().parent
PYTHON = sys.executable
TASK_ID = os.environ.get("TASK_ID", "demo")

TASK = f"""You are fixing a Flask service running in Kubernetes.

The service already has GET /health and GET /hello. It is missing GET /greet/<name>
which must return JSON like {{"greeting":"Hello, <name>!"}}.

Expected live-test substrings (do not invent alternate shapes):
- /health body contains: ok
- /hello body contains: hello
- /greet/okteto body contains: Hello, okteto!

Use your tools in this order:
1. create_env_tool(task_id="{TASK_ID}")
2. deploy_change_tool(code=<full app.py>, task_id="{TASK_ID}")
   — include /health, /hello, Redis usage, AND the new /greet/<name> route
3. run_tests_tool(task_id="{TASK_ID}")
4. If verdict is FAIL, fix the code and deploy_change_tool again, then re-test
5. Only if verdict is PASS: destroy_env_tool(task_id="{TASK_ID}")

Do not claim success without a PASS from run_tests_tool.
"""

PATCHED_APP = '''"""Toy Flask API for the agent sandbox. Speaks Redis so the chart is real, not a stub."""

from __future__ import annotations

import os

import redis
from flask import Flask, jsonify

app = Flask(__name__)

REDIS_HOST = os.environ.get("REDIS_HOST", "redis")
REDIS_PORT = int(os.environ.get("REDIS_PORT", "6379"))


def _redis() -> redis.Redis:
    return redis.Redis(host=REDIS_HOST, port=REDIS_PORT, decode_responses=True)


@app.get("/health")
def health():
    r = _redis()
    r.ping()
    return jsonify({"status": "ok", "redis": "pong"})


@app.get("/hello")
def hello():
    r = _redis()
    count = r.incr("hello_count")
    return jsonify({"message": "hello", "count": count})


@app.get("/greet/<name>")
def greet(name: str):
    return jsonify({"greeting": f"Hello, {name}!"})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080)
'''


def _text_from_tool_result(result) -> str:
    parts = []
    for block in result.content or []:
        if isinstance(block, TextContent):
            parts.append(block.text)
        else:
            parts.append(str(block))
    return "\n".join(parts) if parts else str(result)


def _make_llm():
    """Bedrock first, then Anthropic API. Returns None if neither works."""
    region = os.environ.get("AWS_REGION", "us-east-1")
    try:
        import boto3
        from langchain_aws import ChatBedrock

        sts = boto3.client("sts", region_name=region)
        sts.get_caller_identity()
        model = os.environ.get(
            "BEDROCK_MODEL",
            "anthropic.claude-3-haiku-20240307-v1:0",
        )
        print(f"llm: Bedrock ({model})", flush=True)
        return ChatBedrock(model_id=model, region_name=region, model_kwargs={"temperature": 0})
    except Exception as exc:  # noqa: BLE001 — demo must keep going
        print(f"llm: Bedrock unavailable ({exc})", flush=True)

    key = os.environ.get("ANTHROPIC_API_KEY", "")
    if key:
        try:
            from langchain_anthropic import ChatAnthropic

            model = os.environ.get("ANTHROPIC_MODEL", "claude-haiku-4-5-20251001")
            print(f"llm: Anthropic API ({model})", flush=True)
            return ChatAnthropic(model=model, temperature=0, api_key=key)
        except Exception as exc:  # noqa: BLE001
            print(f"llm: Anthropic unavailable ({exc})", flush=True)

    print("llm: none — using scripted tool sequence", flush=True)
    return None


async def _bind_tools(session: ClientSession) -> dict[str, StructuredTool]:
    async def create_env_tool(task_id: str) -> str:
        """Create an isolated Kubernetes sandbox for this task."""
        result = await session.call_tool("create_env_tool", {"task_id": task_id})
        text = _text_from_tool_result(result)
        if result.is_error:
            raise RuntimeError(text)
        return text

    async def deploy_change_tool(code: str, task_id: str = "demo") -> str:
        """Deploy patched Flask app.py into the live sandbox."""
        result = await session.call_tool(
            "deploy_change_tool", {"code": code, "task_id": task_id}
        )
        text = _text_from_tool_result(result)
        if result.is_error:
            raise RuntimeError(text)
        return text

    async def run_tests_tool(task_id: str) -> str:
        """Run HTTP checks against the real in-cluster Service."""
        result = await session.call_tool("run_tests_tool", {"task_id": task_id})
        text = _text_from_tool_result(result)
        if result.is_error:
            raise RuntimeError(text)
        return text

    async def destroy_env_tool(task_id: str) -> str:
        """Destroy the sandbox namespace after a PASS."""
        result = await session.call_tool("destroy_env_tool", {"task_id": task_id})
        text = _text_from_tool_result(result)
        if result.is_error:
            raise RuntimeError(text)
        return text

    tools = {
        "create_env_tool": StructuredTool.from_function(
            name="create_env_tool",
            description="Create isolated K8s sandbox (ns + Helm Flask/Redis).",
            coroutine=create_env_tool,
        ),
        "deploy_change_tool": StructuredTool.from_function(
            name="deploy_change_tool",
            description="Deploy full app.py into the sandbox and roll pods.",
            coroutine=deploy_change_tool,
        ),
        "run_tests_tool": StructuredTool.from_function(
            name="run_tests_tool",
            description="Run live HTTP tests; returns PASS/FAIL JSON.",
            coroutine=run_tests_tool,
        ),
        "destroy_env_tool": StructuredTool.from_function(
            name="destroy_env_tool",
            description="Tear down the sandbox namespace.",
            coroutine=destroy_env_tool,
        ),
    }
    return tools


async def _scripted(tools: dict[str, StructuredTool]) -> None:
    print("\n=== scripted agent tool calls (LangChain → MCP → kubectl/helm) ===\n")
    steps = [
        ("create_env_tool", {"task_id": TASK_ID}),
        ("deploy_change_tool", {"code": PATCHED_APP, "task_id": TASK_ID}),
        ("run_tests_tool", {"task_id": TASK_ID}),
        ("destroy_env_tool", {"task_id": TASK_ID}),
    ]
    for name, args in steps:
        print(f"→ tool {name}({json.dumps({k: (v[:40]+'...' if k=='code' else v) for k,v in args.items()})})")
        out = await tools[name].ainvoke(args)
        print(out)
        print()
        if name == "run_tests_tool":
            data = json.loads(out)
            if data.get("verdict") != "PASS":
                raise SystemExit("tests FAILED — refusing to claim success")


async def _llm_loop(llm, tools: dict[str, StructuredTool]) -> None:
    from langchain.agents import create_agent

    print("\n=== LLM agent tool calls (LangChain → MCP → kubectl/helm) ===\n")
    agent = create_agent(llm, list(tools.values()), system_prompt=TASK)
    result = await agent.ainvoke({"messages": [HumanMessage(content=TASK)]})
    for msg in result["messages"]:
        kind = type(msg).__name__
        content = getattr(msg, "content", "")
        tool_calls = getattr(msg, "tool_calls", None)
        if tool_calls:
            for tc in tool_calls:
                args = tc.get("args", {})
                shown = {
                    k: (str(v)[:60] + "...") if k == "code" else v for k, v in args.items()
                }
                print(f"→ tool {tc.get('name')}({json.dumps(shown)})")
        if content and kind in ("AIMessage", "ToolMessage", "HumanMessage"):
            text = content if isinstance(content, str) else json.dumps(content)
            if text.strip():
                print(f"[{kind}] {text[:800]}")
                print()


async def run() -> None:
    params = StdioServerParameters(
        command=PYTHON,
        args=[str(ROOT / "mcp_server.py")],
        cwd=str(ROOT),
        env={**os.environ},
    )

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await _bind_tools(session)
            llm = _make_llm()
            if llm is None:
                await _scripted(tools)
            else:
                try:
                    await _llm_loop(llm, tools)
                except Exception as exc:  # noqa: BLE001
                    print(f"llm agent failed ({exc}); falling back to scripted loop", flush=True)
                    await _scripted(tools)


if __name__ == "__main__":
    asyncio.run(run())
