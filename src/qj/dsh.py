from __future__ import annotations

import json
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

MCP_BEGIN = "# QJ:MCP:BEGIN"
MCP_END = "# QJ:MCP:END"
_MCP_ID_RE = re.compile(r"(?m)^-\s+id:\s*(?:mcp|mcp-manager)\s*$")


def _qj_executable() -> str:
    exe = Path(sys.executable)
    for name in ("qj.exe", "qj"):
        candidate = exe.with_name(name)
        if candidate.exists():
            return str(candidate)
    found = shutil.which("qj")
    return found or str(exe)


def default_profile_dir() -> Path | None:
    env = os.environ.get("DSH_PROFILE_DIR")
    if env:
        return Path(env)
    dsh_home = os.environ.get("DSH_HOME")
    if dsh_home:
        profile = os.environ.get("DSH_PROFILE") or "desktop"
        return Path(dsh_home) / "profiles" / profile
    return None


def mcp_entry(workspace: Path, command: str | None = None) -> str:
    workspace = workspace.resolve()
    executable = command or _qj_executable()
    return (
        "- id: mcp-manager\n"
        "  config:\n"
        "    servers:\n"
        "      qj:\n"
        "        transport: stdio\n"
        f"        command: {json.dumps(executable, ensure_ascii=False)}\n"
        f'        args: ["serve", "--workspace", {json.dumps(str(workspace), ensure_ascii=False)}]\n'
        f"        cwd: {json.dumps(str(workspace), ensure_ascii=False)}\n"
    )


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def install_dsh_mcp(
    workspace: Path,
    *,
    profile_dir: str | Path | None = None,
    command: str | None = None,
    remove: bool = False,
) -> dict[str, Any]:
    """Append/replace QJ's MCP manager entry in a DSH profile patch file."""

    workspace = workspace.resolve()
    profile = Path(profile_dir) if profile_dir else default_profile_dir()
    if profile is None:
        return {"ok": False, "reason": "dsh_profile_not_found"}
    patch = profile / "cordis.patch.yml"
    if not profile.is_dir():
        return {"ok": False, "reason": "dsh_profile_not_found", "profile": str(profile)}
    text = patch.read_text(encoding="utf-8") if patch.exists() else ""
    block_re = re.compile(
        re.escape(MCP_BEGIN) + r".*?" + re.escape(MCP_END) + r"\n?", re.S
    )
    block = f"{MCP_BEGIN}\n{mcp_entry(workspace, command)}{MCP_END}\n"
    if remove:
        if not block_re.search(text):
            return {"ok": False, "reason": "qj_mcp_block_not_found", "patch": str(patch)}
        new_text = block_re.sub("", text).rstrip() + ("\n" if text else "")
    elif block_re.search(text):
        new_text = block_re.sub(lambda _match: block, text, count=1)
        if new_text == text:
            return {"ok": True, "action": "unchanged", "patch": str(patch), "entry": mcp_entry(workspace, command)}
    else:
        if _MCP_ID_RE.search(text):
            return {
                "ok": False,
                "reason": "existing_mcp_entry",
                "patch": str(patch),
                "hint": "profile 已有 mcp 配置；请手动把 servers.qj 合并进去",
            }
        new_text = (text.rstrip() + "\n\n" if text.strip() else "") + block
    backup: str | None = None
    if patch.exists() and new_text != text:
        backup_path = patch.with_name(patch.name + f".qj-bak-{_timestamp()}")
        shutil.copy2(patch, backup_path)
        backup = str(backup_path)
    patch.write_text(new_text, encoding="utf-8")
    return {
        "ok": True,
        "action": "removed" if remove else "updated" if block_re.search(text) else "appended",
        "profile": str(profile),
        "patch": str(patch),
        "backup": backup,
        "entry": mcp_entry(workspace, command) if not remove else None,
    }
