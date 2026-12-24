import shutil
import uuid
from pathlib import Path

from qj.dsh import MCP_BEGIN, MCP_END, install_dsh_mcp


def test_dsh_mcp_install_update_and_remove():
    base = Path(__file__).resolve().parent / ".tmp"
    base.mkdir(exist_ok=True)
    root = base / f"dsh-{uuid.uuid4().hex[:10]}"
    profile = root / "profile"
    profile.mkdir(parents=True)
    patch = profile / "cordis.patch.yml"
    patch.write_text("# existing profile\n- id: ui-settings\n  config:\n    enabled: true\n", encoding="utf-8")
    workspace = root / "workspace"
    workspace.mkdir()
    try:
        result = install_dsh_mcp(workspace, profile_dir=profile, command="qj.exe")
        assert result["ok"] is True
        assert result["action"] == "appended"
        text = patch.read_text(encoding="utf-8")
        assert MCP_BEGIN in text and MCP_END in text
        assert "- id: mcp-manager" in text
        assert '["serve", "--workspace"' in text
        assert "qj.exe" in text
        assert Path(result["backup"]).exists()

        again = install_dsh_mcp(workspace, profile_dir=profile, command="qj.exe")
        assert again["ok"] is True
        assert again["action"] == "unchanged"

        removed = install_dsh_mcp(workspace, profile_dir=profile, remove=True)
        assert removed["ok"] is True
        assert removed["action"] == "removed"
        final = patch.read_text(encoding="utf-8")
        assert MCP_BEGIN not in final
        assert "existing profile" in final
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_dsh_mcp_refuses_unmanaged_existing_mcp_entry():
    base = Path(__file__).resolve().parent / ".tmp"
    base.mkdir(exist_ok=True)
    root = base / f"dsh-{uuid.uuid4().hex[:10]}"
    profile = root / "profile"
    profile.mkdir(parents=True)
    patch = profile / "cordis.patch.yml"
    patch.write_text(
        "- id: mcp-manager\n  config:\n    servers:\n      other:\n        transport: stdio\n",
        encoding="utf-8",
    )
    workspace = root / "workspace"
    workspace.mkdir()
    try:
        result = install_dsh_mcp(workspace, profile_dir=profile, command="qj.exe")
        assert result["ok"] is False
        assert result["reason"] == "existing_mcp_entry"
    finally:
        shutil.rmtree(root, ignore_errors=True)
