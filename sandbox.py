"""Thin kubectl/helm wrappers: create → deploy → test → destroy.

Each task_id maps to an isolated namespace (sandbox-<task_id>) with its own
ResourceQuota + NetworkPolicy — the Okteto-shaped ephemeral environment.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CHART = ROOT / "chart"
RELEASE = "sandbox"


def _run(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
    # stderr only — stdout is the MCP stdio transport when run under mcp_server.
    print(f"$ {' '.join(cmd)}", flush=True, file=sys.stderr)
    return subprocess.run(cmd, check=check, text=True, capture_output=True)


def _ns(task_id: str) -> str:
    safe = "".join(c if c.isalnum() or c == "-" else "-" for c in task_id.lower())
    return f"sandbox-{safe}"[:63].strip("-")


def create_env(task_id: str) -> str:
    """Create namespace + helm install Flask+Redis (quota + netpol included)."""
    ns = _ns(task_id)
    _run(["kubectl", "create", "namespace", ns], check=False)
    result = _run(
        [
            "helm",
            "upgrade",
            "--install",
            RELEASE,
            str(CHART),
            "--namespace",
            ns,
            "--wait",
            "--timeout",
            "120s",
        ]
    )
    out = {
        "task_id": task_id,
        "namespace": ns,
        "release": RELEASE,
        "helm": (result.stdout or result.stderr).strip(),
    }
    return json.dumps(out, indent=2)


def deploy_change(code: str, task_id: str = "demo") -> str:
    """Replace the live app.py ConfigMap and roll the Deployment."""
    ns = _ns(task_id)
    patch_path = ROOT / ".last_patch.py"
    patch_path.write_text(code if code.endswith("\n") else code + "\n")

    rendered = _run(
        [
            "kubectl",
            "-n",
            ns,
            "create",
            "configmap",
            "sandbox-api-code",
            f"--from-file=app.py={patch_path}",
            "--dry-run=client",
            "-o",
            "yaml",
        ]
    )
    subprocess.run(
        ["kubectl", "apply", "-f", "-"],
        input=rendered.stdout,
        check=True,
        text=True,
        capture_output=True,
    )
    print(
        "$ kubectl apply -f -  # sandbox-api-code ConfigMap",
        flush=True,
        file=sys.stderr,
    )
    _run(["kubectl", "-n", ns, "rollout", "restart", "deployment/sandbox-api"])
    _run(
        [
            "kubectl",
            "-n",
            ns,
            "rollout",
            "status",
            "deployment/sandbox-api",
            "--timeout=90s",
        ]
    )
    return json.dumps(
        {
            "task_id": task_id,
            "namespace": ns,
            "deployed_bytes": len(code),
            "status": "rolled",
        },
        indent=2,
    )


def _curl_in_pod(ns: str, path: str) -> tuple[int, str, str]:
    """HTTP GET against the real gunicorn process inside the sandbox-api pod."""
    py = (
        "import urllib.request,sys\n"
        f"url='http://127.0.0.1:8080{path}'\n"
        "try:\n"
        "  body=urllib.request.urlopen(url, timeout=5).read().decode()\n"
        "  print(body)\n"
        "except Exception as e:\n"
        "  print(e, file=sys.stderr)\n"
        "  sys.exit(1)\n"
    )
    result = _run(
        [
            "kubectl",
            "-n",
            ns,
            "exec",
            "deploy/sandbox-api",
            "--",
            "python",
            "-c",
            py,
        ],
        check=False,
    )
    return result.returncode, (result.stdout or "").strip(), (result.stderr or "").strip()


def run_tests(task_id: str) -> str:
    """Hit the live Service process inside the cluster — not a mock."""
    ns = _ns(task_id)
    for _ in range(30):
        ready = _run(
            [
                "kubectl",
                "-n",
                ns,
                "get",
                "deploy",
                "sandbox-api",
                "-o",
                "jsonpath={.status.readyReplicas}",
            ],
            check=False,
        )
        if (ready.stdout or "").strip() == "1":
            break
        time.sleep(2)

    checks = [
        ("health", "/health", "ok"),
        ("hello", "/hello", "hello"),
        ("greet", "/greet/okteto", "Hello, okteto!"),
    ]
    results = []
    passed = 0
    for name, path, expect in checks:
        code, body, err = _curl_in_pod(ns, path)
        ok = expect in body and code == 0
        if ok:
            passed += 1
        results.append(
            {
                "name": name,
                "path": path,
                "expect_substring": expect,
                "body": body[:300],
                "pass": ok,
                "stderr": err[-400:],
            }
        )

    summary = {
        "task_id": task_id,
        "namespace": ns,
        "passed": passed,
        "total": len(checks),
        "verdict": "PASS" if passed == len(checks) else "FAIL",
        "results": results,
    }
    return json.dumps(summary, indent=2)


def destroy_env(task_id: str) -> str:
    """Helm uninstall + delete the task namespace."""
    ns = _ns(task_id)
    _run(["helm", "uninstall", RELEASE, "--namespace", ns], check=False)
    _run(["kubectl", "delete", "namespace", ns, "--wait=false"], check=False)
    return json.dumps(
        {"task_id": task_id, "namespace": ns, "status": "destroying"},
        indent=2,
    )


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print(
            "usage: sandbox.py create_env|deploy_change|run_tests|destroy_env ...",
            file=sys.stderr,
        )
        sys.exit(2)

    cmd = sys.argv[1]
    if cmd == "create_env":
        print(create_env(sys.argv[2]))
    elif cmd == "deploy_change":
        print(deploy_change(Path(sys.argv[2]).read_text(), sys.argv[3]))
    elif cmd == "run_tests":
        print(run_tests(sys.argv[2]))
    elif cmd == "destroy_env":
        print(destroy_env(sys.argv[2]))
    else:
        sys.exit(2)
