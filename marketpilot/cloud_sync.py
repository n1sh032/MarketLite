"""Read saved cloud research without importing it into local trading state."""
import asyncio
import json
import os
import subprocess


def read_cloud(checkout):
    names = {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "USERPROFILE",
             "HOME", "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
             "PROGRAMDATA", "TEMP", "TMP", "LANG", "LC_ALL"}
    env = {k: v for k, v in os.environ.items() if k.upper() in names}
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    def git(*args):
        return subprocess.run(["git", "-C", str(checkout), *args], env=env, timeout=20,
                              capture_output=True, text=True, check=False)
    try:
        online = git("fetch", "--quiet", "origin", "main").returncode == 0
        ref = "refs/remotes/origin/main:results/latest.json"
        size = git("cat-file", "-s", ref)
        if size.returncode or not 0 < int(size.stdout) <= 131072:
            return {"online": False, "report": None}
        cached = git("show", ref)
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
