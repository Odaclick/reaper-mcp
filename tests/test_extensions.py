"""REAPER_MCP_EXTENSIONS: third-party tools served next to the REAPER ones.

The promise is fail-soft: an extension that is missing, broken or half-registered is reported
and leaves the server exactly as it was, so the REAPER tools keep working.
"""

import asyncio
import os
import sys

import pytest
from mcp.server.fastmcp import FastMCP

import reaper_mcp_server as srv

GOOD = '''
INSTRUCTIONS = "Chain greet before insert_audio_file."

def register(mcp):
    @mcp.tool()
    def greet(name: str) -> str:
        """Say hello."""
        return "hello " + name
'''

HALF = '''
def register(mcp):
    @mcp.tool()
    def leftover() -> str:
        """Registered before the failure."""
        return ""
    raise RuntimeError("broke halfway")
'''


@pytest.fixture
def server():
    return FastMCP("test", instructions="Base instructions.")


def names(server):
    return {tool.name for tool in server._tool_manager.list_tools()}


def write(folder, name, text):
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


def test_an_extension_adds_its_tools_and_instructions(server, tmp_path):
    path = write(tmp_path, "greeter.py", GOOD)
    loaded, failed = srv.load_extensions([path], server)
    assert failed == []
    assert loaded == [(str(path), ["greet"])]
    assert names(server) == {"greet"}
    assert server.instructions == "Base instructions.\n\nChain greet before insert_audio_file."
    result = asyncio.run(server.call_tool("greet", {"name": "REAPER"}))
    assert "hello REAPER" in str(result)


@pytest.mark.parametrize("text, reason", [
    ("def register(mcp):\n    raise ValueError('nope')\n", "ValueError: nope"),
    ("def register(mcp)\n", "SyntaxError"),
    ("x = 1\n", "defines no register(mcp)"),
    ("import sys\nsys.exit(3)\n", "SystemExit"),
    (HALF, "RuntimeError: broke halfway"),
])
def test_a_broken_extension_is_reported_and_leaves_nothing_behind(server, tmp_path, text, reason):
    broken = write(tmp_path, "broken.py", text)
    good = write(tmp_path, "good.py", GOOD)
    loaded, failed = srv.load_extensions([broken, good], server)
    assert [path for path, _ in failed] == [str(broken)]
    assert reason in failed[0][1]
    assert loaded == [(str(good), ["greet"])]
    assert names(server) == {"greet"}
    assert "leftover" not in names(server)
    assert not [m for m in sys.modules if m.startswith("reaper_mcp_extension_1_")]


def test_a_missing_or_relative_path_is_reported(server, tmp_path):
    loaded, failed = srv.load_extensions([tmp_path / "nowhere.py", srv.Path("relative.py")], server)
    assert loaded == []
    assert [reason for _, reason in failed] == ["FileNotFoundError: no such file", "ValueError: not a full path"]


def test_failed_instructions_are_rolled_back(server, tmp_path):
    path = write(tmp_path, "late.py", 'INSTRUCTIONS = "never"\ndef register(mcp):\n    raise OSError("late")\n')
    srv.load_extensions([path], server)
    assert server.instructions == "Base instructions."


def test_the_variable_lists_files_and_folders(tmp_path):
    folder = tmp_path / "extensions"
    folder.mkdir()
    for name in ("b.py", "a.py", "_private.py", "notes.txt"):
        write(folder, name, "")
    single = write(tmp_path, "single.py", "")
    raw = os.pathsep.join([str(single), "", f"  {folder}  "])
    assert srv.parse_extension_paths(raw) == [single, folder / "a.py", folder / "b.py"]
    assert srv.parse_extension_paths(None) == []
    assert srv.parse_extension_paths("") == []


def test_the_server_starts_with_its_extensions_and_reports_them(monkeypatch, capsys, tmp_path):
    good = write(tmp_path, "greeter.py", GOOD)
    broken = write(tmp_path, "broken.py", "raise ImportError('missing dependency')\n")
    monkeypatch.setenv("REAPER_MCP_EXTENSIONS", os.pathsep.join([str(good), str(broken)]))
    monkeypatch.setattr(srv, "BRIDGE_DIR", tmp_path)
    monkeypatch.setattr(srv, "BRIDGE_DIR_PROBLEM", None)
    served = []
    monkeypatch.setattr(srv.mcp, "run", lambda: served.append(names(srv.mcp)))
    monkeypatch.setattr(sys, "argv", ["twelvetake-reaper-mcp"])
    try:
        srv.main()
        err = capsys.readouterr().err
        assert served and "greet" in served[0] and "insert_audio_file" in served[0]
        assert f"extension: {good} adds greet" in err
        assert f"extension: error: {broken} was not loaded: ImportError: missing dependency" in err
    finally:
        if "greet" in names(srv.mcp):
            srv.mcp.remove_tool("greet")
        srv.mcp._mcp_server.instructions = srv.mcp._mcp_server.instructions.split("\n\nChain greet")[0]


def test_a_disabled_extension_tool_is_not_offered(monkeypatch, capsys, tmp_path):
    good = write(tmp_path, "greeter.py", GOOD)
    monkeypatch.setenv("REAPER_MCP_EXTENSIONS", str(good))
    monkeypatch.setattr(srv, "DISABLED_TOOLS_UNKNOWN", ["greet"])
    monkeypatch.setattr(srv, "DISABLED_TOOLS_REMOVED", [])
    monkeypatch.setattr(srv, "BRIDGE_DIR", tmp_path)
    monkeypatch.setattr(srv, "BRIDGE_DIR_PROBLEM", None)
    served = []
    monkeypatch.setattr(srv.mcp, "run", lambda: served.append(names(srv.mcp)))
    monkeypatch.setattr(sys, "argv", ["twelvetake-reaper-mcp"])
    try:
        srv.main()
        assert served and "greet" not in served[0]
        assert "disabled tools: greet" in capsys.readouterr().err
    finally:
        if "greet" in names(srv.mcp):
            srv.mcp.remove_tool("greet")
        srv.mcp._mcp_server.instructions = srv.mcp._mcp_server.instructions.split("\n\nChain greet")[0]
