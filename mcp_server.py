"""MCP server: expose create_env / deploy_change / run_tests / destroy_env."""

from __future__ import annotations

from mcp.server import MCPServer

from sandbox import create_env, deploy_change, destroy_env, run_tests

app = MCPServer("okteto-sandbox")


@app.tool()
def create_env_tool(task_id: str) -> str:
    """Create an isolated Kubernetes sandbox (namespace + Helm Flask/Redis).

    Args:
        task_id: Short id for this coding task; becomes namespace sandbox-<task_id>.
    """
    return create_env(task_id)


@app.tool()
def deploy_change_tool(code: str, task_id: str = "demo") -> str:
    """Deploy patched Flask app.py into the live sandbox and roll the Deployment.

    Args:
        code: Full contents of app.py to mount into the running Service.
        task_id: Same id passed to create_env_tool.
    """
    return deploy_change(code, task_id)


@app.tool()
def run_tests_tool(task_id: str) -> str:
    """Run HTTP checks against the real in-cluster Service (health/hello/greet).

    Args:
        task_id: Same id passed to create_env_tool.
    """
    return run_tests(task_id)


@app.tool()
def destroy_env_tool(task_id: str) -> str:
    """Tear down the sandbox namespace after tests.

    Args:
        task_id: Same id passed to create_env_tool.
    """
    return destroy_env(task_id)


if __name__ == "__main__":
    app.run()
