"""Toy Flask API for the agent sandbox. Speaks Redis so the chart is real, not a stub."""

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


# Intentionally missing: GET /greet/<name>
# The agent must deploy that route, then run_tests must see it on the live Service.


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080)
