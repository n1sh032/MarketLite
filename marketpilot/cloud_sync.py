"""Read saved cloud research without importing it into local trading state."""
import asyncio
import json
import os
import subprocess


def read_cloud(checkout):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    def git(*args):
        return subprocess.run(["git", "-C", str(checkout), *args], env=env, timeout=20,
                              capture_output=True, text=True, check=False)
    try:
        online = git("fetch", "--quiet", "origin", "main").returncode == 0
        cached = git("show", "refs/remotes/origin/main:results/latest.json")
        report = json.loads(cached.stdout) if cached.returncode == 0 else None
        return {"online": online, "report": report}
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {"online": False, "report": None}


async def sync_cloud(checkout, state):
    while True:
        result = await asyncio.to_thread(read_cloud, checkout)
        if result["report"] is None and state.get("cloud"):
            result["report"] = state["cloud"]["report"]
        state["cloud"] = result
        await asyncio.sleep(300)
