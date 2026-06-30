from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path


BUNDLED_NODE = Path(
    r"C:\Users\pauld\.cache\codex-runtimes\codex-primary-runtime\dependencies\node\bin\node.exe"
)
BUNDLED_NODE_MODULES = Path(
    r"C:\Users\pauld\.cache\codex-runtimes\codex-primary-runtime\dependencies\node\node_modules"
)
BUNDLED_PNPM_NODE_MODULES = BUNDLED_NODE_MODULES / ".pnpm" / "node_modules"
RENDER_SCRIPT = Path(__file__).with_name("render_page.js")


@dataclass
class RenderResult:
    ok: bool
    url: str
    final_url: str | None
    status_code: int | None
    content_type: str | None
    html: str
    error: str | None
    renderer_available: bool


def render_url(url: str, timeout: int, user_agent: str) -> RenderResult:
    node = BUNDLED_NODE if BUNDLED_NODE.exists() else Path("node")
    if not RENDER_SCRIPT.exists():
        return unavailable(url, "render_script_missing")
    env = os.environ.copy()
    node_paths = [
        str(path)
        for path in [BUNDLED_NODE_MODULES, BUNDLED_PNPM_NODE_MODULES]
        if path.exists()
    ]
    if node_paths:
        env["NODE_PATH"] = os.pathsep.join(node_paths)
    try:
        completed = subprocess.run(
            [
                str(node),
                str(RENDER_SCRIPT),
                url,
                str(max(5000, timeout * 1000)),
                user_agent,
            ],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(10, timeout + 8),
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return unavailable(url, str(exc))

    stdout = completed.stdout.strip()
    if not stdout:
        return unavailable(url, completed.stderr.strip() or "empty_renderer_output")
    try:
        payload = json.loads(stdout.splitlines()[-1])
    except json.JSONDecodeError as exc:
        return unavailable(url, f"renderer_json_error:{exc}")
    if not payload.get("ok"):
        return RenderResult(
            ok=False,
            url=url,
            final_url=payload.get("final_url"),
            status_code=payload.get("status_code"),
            content_type=payload.get("content_type"),
            html="",
            error=payload.get("error") or completed.stderr.strip() or "render_failed",
            renderer_available=True,
        )
    return RenderResult(
        ok=True,
        url=url,
        final_url=payload.get("final_url") or url,
        status_code=payload.get("status_code"),
        content_type=payload.get("content_type"),
        html=payload.get("html") or "",
        error=None,
        renderer_available=True,
    )


def unavailable(url: str, reason: str) -> RenderResult:
    return RenderResult(
        ok=False,
        url=url,
        final_url=None,
        status_code=None,
        content_type=None,
        html="",
        error=f"playwright_unavailable:{reason}",
        renderer_available=False,
    )
