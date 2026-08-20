#!/usr/bin/env bash
# One-command demo: kind → Helm sandbox → MCP tools → LangChain agent → destroy.
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(pwd)"
VENV="${ROOT}/.venv"
CLUSTER="${CLUSTER:-okteto-sandbox}"
IMAGE="sandbox-api:demo"
TASK_ID="${TASK_ID:-demo}"

need_bin() {
  command -v "$1" >/dev/null 2>&1 || {
    echo "missing required binary: $1" >&2
    exit 1
  }
}

need_docker() {
  if docker info >/dev/null 2>&1; then
    return 0
  fi
  if sg docker -c 'docker info' >/dev/null 2>&1; then
    exec sg docker -c "\"$0\" $*"
  fi
  echo "Docker is required (and your user must reach the docker socket)." >&2
  exit 1
}

load_secrets() {
  # Optional: Anthropic / AWS keys for the LLM path. K8s loop works without them.
  # Skip empty assignments so a blank ANTHROPIC_API_KEY in one file cannot wipe another.
  for f in \
    "${ROOT}/../../../.env" \
    "${HOME}/.config/startup-demos.env" \
    "${ROOT}/.env"; do
    if [[ -f "$f" ]]; then
      while IFS= read -r line || [[ -n "$line" ]]; do
        [[ -z "$line" || "$line" =~ ^[[:space:]]*# ]] && continue
        [[ "$line" == *"="* ]] || continue
        key="${line%%=*}"
        val="${line#*=}"
        key="${key#"${key%%[![:space:]]*}"}"
        key="${key%"${key##*[![:space:]]}"}"
        val="${val#\"}"
        val="${val%\"}"
        val="${val#\'}"
        val="${val%\'}"
        if [[ -n "$key" && -n "$val" && -z "${!key:-}" ]]; then
          export "$key=$val"
        fi
      done < "$f"
    fi
  done
  export AWS_REGION="${AWS_REGION:-us-east-1}"
  export TASK_ID
  if [[ -n "${ANTHROPIC_API_KEY:-}" ]]; then
    echo "==> ANTHROPIC_API_KEY loaded (LLM path available)"
  elif [[ -n "${AWS_ACCESS_KEY_ID:-}" || -n "${AWS_PROFILE:-}" ]]; then
    echo "==> AWS credentials present (Bedrock path available)"
  else
    echo "==> no LLM credentials — agent will use scripted MCP tool sequence"
  fi
}

need_docker "$@"
need_bin kubectl
need_bin helm
need_bin kind
need_bin python3.11
load_secrets

if [[ ! -d "$VENV" ]]; then
  echo "==> creating venv"
  python3.11 -m venv "$VENV"
fi
# shellcheck disable=SC1091
source "${VENV}/bin/activate"
pip install -q -r requirements.txt

if ! kind get clusters 2>/dev/null | grep -qx "$CLUSTER"; then
  echo "==> creating kind cluster ${CLUSTER}"
  kind create cluster --name "$CLUSTER"
else
  echo "==> reusing kind cluster ${CLUSTER}"
  kind export kubeconfig --name "$CLUSTER" >/dev/null
fi
kubectl cluster-info >/dev/null

echo "==> building ${IMAGE}"
docker build -t "$IMAGE" "${ROOT}/app"
echo "==> loading image into kind"
kind load docker-image "$IMAGE" --name "$CLUSTER"

echo
echo "========== namespaces BEFORE agent =========="
kubectl get ns
echo "============================================="
echo

echo "==> agent (LangChain → MCP → create/deploy/test/destroy)"
python agent.py

echo
echo "========== namespaces AFTER agent =========="
kubectl get ns
echo "============================================"
echo
echo "Done. Cluster kept for inspection: kind delete cluster --name ${CLUSTER}"
