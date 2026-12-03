"""弹窗写入丢回应后，原请求必须阻止重发和依赖变更。"""

import asyncio
from civ_api import GameState


class LostPopupReply:
    is_connected = True

    def __init__(self):
        self.writes = []

    async def execute_write(self, source, timeout=5):
        self.writes.append(source)
        raise TimeoutError("Incomplete response from Civ 6 within 5.0s (Lua state 119); command outcome is unknown.")


def test_unknown_popup_blocks_direct_gameplay_before_game_io():
    async def scenario():
        connection = LostPopupReply()
        state = GameState(connection)
        await state.dismiss_popup()
        for operation in (
            lambda: state.set_research("TECH_MINING"),
            lambda: state.end_turn(),
            lambda: state.save_game("must_not_write"),
            lambda: state.return_to_main_menu(),
            lambda: state.launch_game(),
        ):
            result = await operation()
            assert "OUTCOME_UNKNOWN" in result
        assert len(connection.writes) == 1
    asyncio.run(scenario())


def test_cancelled_popup_keeps_the_gate():
    class Interrupted(LostPopupReply):
        def __init__(self):
            super().__init__()
            self.entered = asyncio.Event()

        async def execute_write(self, source, timeout=5):
            self.writes.append(source)
            if "POPUP_RECEIPT_READ" in source:
                return []
            self.entered.set()
            await asyncio.Event().wait()

    async def scenario():
        connection = Interrupted()
        state = GameState(connection)
        task = asyncio.create_task(state.dismiss_popup())
        await connection.entered.wait()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        assert state.popup_pending
        assert "OUTCOME_UNKNOWN" in await state.dismiss_popup()
        assert len(connection.writes) == 2
        assert "POPUP_RECEIPT_READ" in connection.writes[-1]
    asyncio.run(scenario())
