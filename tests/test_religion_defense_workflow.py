"""Cross-feature public workflows use one Lua engine and native-only adapters."""
from civ_api import patch_runtime
import asyncio

import pytest

from civ_api import server


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)


def test_fresh_stdio_metadata_advertises_defense_without_any_network_connection():
    import sys
    from pathlib import Path
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    # A connection attempt fails the fresh child service immediately. Metadata
    # discovery must work before any FireTuner or game operation is requested.
    child = '''
import socket

original_connect = socket.socket.connect
original_socketpair = socket.socketpair

def forbidden_connection(*args, **kwargs):
    raise AssertionError("Metadata discovery must not connect to FireTuner or any network")

socket.socket.connect = forbidden_connection
def internal_socketpair(*args, **kwargs):
    # Windows 用回环 TCP 构造内部唤醒管道，构造期间只放行标准库 socketpair。
    socket.socket.connect = original_connect
    try:
        return original_socketpair(*args, **kwargs)
    finally:
        socket.socket.connect = forbidden_connection
socket.socketpair = internal_socketpair
from civ_mcp.server import main
main()
'''

    async def discover():
        params = StdioServerParameters(
            command=sys.executable, args=['-c', child],
            cwd=str(Path(__file__).resolve().parents[1]),
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                assert tools['get_religion_defense'].annotations.readOnlyHint is True
                action = tools['unit_action']
                assert 'remove_heresy' in action.description
                assert 'religious_attack' in action.description
                assert {'unit_id', 'action'} <= set(action.inputSchema['required'])
                assert 'target_x' in action.inputSchema['properties']
                assert 'target_y' in action.inputSchema['properties']

    asyncio.run(discover())
