# MCP-Driven Agent Sandbox: Create, Test, Destroy

AI agent + real runtime environment validation loop, exposed via MCP tools, with resource-scoped isolation on K8s.

**Live demo:** https://okteto.ashanpraba.com

The demo runs entirely in the browser against seeded data — no API keys,
no accounts, and no external services required.

## Stack

- Python
- Kubernetes
- Helm
- MCP
- LangChain
- Bedrock
- AWS (EKS or kind for demo)

## How it works

- Write a minimal Helm chart for a toy Flask+Redis service with a ResourceQuota and NetworkPolicy template.
- Write a small Python script exposing create_env(task_id), deploy_change(code), run_tests(task_id), destroy_env(task_id) as shell wrappers around kubectl/helm.
- Wrap those functions as MCP tools using the MCP Python SDK, run as a local MCP server.
- Write a short LangChain agent (Bedrock Claude) that receives a coding task, calls create_env, writes a patched config/route, calls run_tests, and reads pass/fail before calling destroy_env.
- Record terminal: kubectl get ns before/after, agent tool-call log, and test output — narrate that agent verified against a real running service, not a mock.

## Running locally

```bash
cd src
bash run.sh
```

Then open the printed URL. A prebuilt static version of the UI lives in
`src/web/` and can be opened directly with no server.
