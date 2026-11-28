"""Own the original Congress intent; native q remains the only phase protocol.

Congress may register a native event handler and explicitly advance turn segments.
That lifecycle cannot use ActionLifecycle's strict same-turn completion check.
This bridge stores only the intent/binding; it never casts or resumes a phase.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass

from civ_mcp.actions import _action_result
from civ_mcp.connection import LuaError
from civ_mcp.results import ResultText
from civ_mcp.submission import complete_submission, enter_submission, observe_submission
from civ_mcp.lua._helpers import native_game_identity, native_integer
from civ_mcp.lua.congress import build_congress_receipt, build_congress_scope_guard, build_open_world_congress, build_register_wc_voter, build_hotseat_congress_handoff


_FOLLOWING_STAGES = {"STAGE1": {"STAGE2", "RESOLUTION", "NONE"}, "STAGE2": {"RESOLUTION", "NONE"}}
_STAGES = _FOLLOWING_STAGES.keys() | {"NONE", "RESOLUTION", "UNKNOWN"}


@dataclass
class CongressRequest:
    kind: str
    token: str
    intent: str
    world: tuple[str, str, str]
    turn: int
    stage: str
    state: str = "UNKNOWN"
    invalidated: bool = False
    journal_id: int | None = None


class CongressProgress:
    def __init__(self):
        self.request: CongressRequest | None = None
        self.completed: tuple[CongressRequest, str] | None = None

    @property
    def pending(self) -> bool:
        return self.request is not None

    def invalidate_scope(self) -> None:
        self.completed = None
        if self.request:
            self.request.invalidated = True

    def unknown(self) -> str:
        q = self.request
        return (f"ERR:OUTCOME_UNKNOWN|Congress {q.kind if q else ''} original request remains pending; "
                f"state:{q.state if q else 'UNKNOWN'}; plan:{q.intent if q else ''}. "
                "Repeat the original Congress call to inspect; no native request is replayed.")

    @staticmethod
    def scope(rows):
        scopes = [row.split('|') for row in rows if row.startswith('WC_SCOPE|')]
        if len(scopes) != 1 or len(scopes[0]) != 6:
            raise ValueError('Congress world scope unavailable')
        _, owner, civ, seed, turn, stage = scopes[0]
        _, seed_number = native_game_identity(civ, seed)
        if stage not in _STAGES:
            raise ValueError('Congress stage unavailable')
        player = native_integer(owner, minimum=0, maximum=63)
        return (str(player), civ, str(seed_number)), native_integer(turn, minimum=0), stage

    async def confirm(self, conn) -> str:
        q = self.request
        if q is None:
            return "NO_CHANGE|No pending Congress request."
        observe_submission(q.journal_id)
        if q.invalidated:
            return self.unknown()
        # A failed fresh read must not authorize end_turn using old REGISTERED data.
        q.state = 'UNKNOWN'
        try:
            rows = await conn.execute_write(build_congress_receipt(q.kind, q.token))
            scopes = [row for row in rows if row.startswith('WC_SCOPE|')]
            for row in scopes:
                try:
                    observed_world, observed_turn, _ = self.scope([row])
                except ValueError:
                    continue
                if observed_world != q.world or observed_turn < q.turn:
                    q.invalidated = True
                    return self.unknown()
            _, now, current_stage = self.scope(scopes)
            receipts = [row.split('|') for row in rows if row.startswith('WC_RECEIPT|')]
            if len(receipts) != 1 or len(receipts[0]) != 6 or receipts[0][1] != q.token:
                return self.unknown()
            _, _, state, stage, turn, allocation = receipts[0]
            if native_integer(turn, minimum=0) != q.turn:
                q.invalidated = True
                return self.unknown()
            if stage != q.stage and not (q.kind == 'votes' and q.stage == 'NONE' and stage in _FOLLOWING_STAGES):
                return self.unknown()
            if state == 'OPENED' and (q.kind != 'open' or stage != current_stage or now != q.turn):
                return self.unknown()
            if state == 'FINISHED' and (q.kind != 'votes' or now > q.turn + 1
                                        or current_stage not in _FOLLOWING_STAGES.get(stage, ())):
                return self.unknown()
            if state == 'REGISTERED' and (q.kind != 'votes' or now != q.turn
                                          or (stage != 'NONE' and stage != current_stage)):
                return self.unknown()
            q.state = state
            if state == 'STALE':
                q.invalidated = True
            elif state in ('OPENED', 'FINISHED', 'FAILED'):
                complete_submission(q.journal_id)
                self.request = None
                if state == 'OPENED':
                    return f"WC_VOTING_ALREADY_OPEN|stage:{stage}|turn:{turn}"
                if state == 'FAILED':
                    if q.kind == 'open':
                        return 'ERR:WC_OPEN_REFUSED|Original start failed before entry; no start event submitted.'
                    return 'ERR:WC_VOTE_PREFERENCES|Original plan failed before any vote; no votes submitted.'
                result = f"WC_STAGE_FINISHED|stage:{stage}|requested allocation:{allocation}|Native stage advanced; voting outcomes require review."
                self.completed = (q, result)
                return result
            return f"{self.unknown()} WC_REQUEST|{state}|stage:{stage}|allocation:{allocation}"
        except (OSError, TimeoutError, LuaError, ValueError):
            return self.unknown()

    async def confirm_hotseat_handoff(self, conn) -> str:
        """Explicit hotseat owner confirmation, separate from global stage finish.

        Native Congress END TURN hands control to another human in the same
        stage. Keep normal single-player scope checks strict; only this exact
        plan's continued latch plus paused human handoff can retire its owner.
        The last human may also close the session and hand off at the next turn.
        """
        q = self.request
        if q is None:
            return "NO_CHANGE|No pending Congress request."
        observe_submission(q.journal_id)
        if q.kind != 'votes':
            return self.unknown()
        try:
            rows = await conn.execute_write(build_hotseat_congress_handoff(q.token, q.world, q.turn))
            receipts = [row for row in rows if row.startswith('HS_HANDOFF|')]
            if len(receipts) == 1:
                fields = receipts[0].split('|')
                if (len(fields) not in (7, 8) or fields[1] != f'from:{q.world[0]}'
                        or not fields[2].startswith('to:') or not fields[3].startswith('turn:')
                        or fields[4:7] != ['both_human:true', 'via:WORLD_CONGRESS', f'token:{q.token}']
                        or fields[7:] not in ([], ['stage_finished:true'])):
                    return self.unknown()
                recipient = native_integer(fields[2][3:], minimum=0, maximum=63)
                turn = native_integer(fields[3][5:], minimum=0)
                if recipient == int(q.world[0]) or turn != q.turn + int(len(fields) == 8):
                    return self.unknown()
                complete_submission(q.journal_id)
                self.request = None
                self.completed = (q, receipts[0])
                return receipts[0]
        except (OSError, TimeoutError, LuaError, ValueError):
            pass
        return self.unknown()

    async def submit(self, conn, kind: str, votes=None, *, allows_world=None) -> str:
        token = uuid.uuid4().hex
        # Validate the full public input even if an earlier plan is pending.
        code = build_open_world_congress(token=token) if kind == 'open' else build_register_wc_voter(votes, token=token)
        intent = 'open' if kind == 'open' else json.dumps(votes, sort_keys=True, separators=(',', ':'))
        if self.request:
            same = self.request.kind == kind and self.request.intent == intent
            result = await self.confirm(conn)
            # A repeat never confirms an old operation and submits again in one call.
            if same or self.pending:
                return result
        try:
            world, turn, stage = self.scope(await conn.execute_write(build_congress_receipt(kind, token)))
        except (OSError, TimeoutError, LuaError, ValueError):
            return ResultText("ERR:OUTCOME_UNKNOWN|Congress scope unavailable; no request submitted.",
                              kind="action", status="not_submitted", code="OUTCOME_UNKNOWN",
                              data={"submitted": False, "next_command": "congress show"})
        # 结束回合也可能消费完成回执；紧接着的同计划重查不能登记未来投票。
        if self.completed:
            previous, result = self.completed
            if (previous.kind == kind and previous.intent == intent
                    and previous.world == world and stage == 'NONE'
                    and previous.turn <= turn <= previous.turn + 1):
                return result
        if allows_world is not None and not allows_world((world[1], int(world[2]), int(world[0]))):
            return ResultText("ERR:OUTCOME_UNKNOWN|Congress cannot resolve a pending end-turn from another or unknown world; no request submitted.",
                              kind="action", status="not_submitted", code="OUTCOME_UNKNOWN",
                              data={"submitted": False, "next_command": "congress show"})
        guard = build_congress_scope_guard(world, turn, stage)
        self.request = CongressRequest(kind, token, intent, world, turn, stage, journal_id=enter_submission())
        try:
            rows = await conn.execute_write(guard + code)
        except (OSError, TimeoutError, LuaError):
            return self.unknown()
        refusals = ('ERR:WC_SCOPE_REFUSED|', 'ERR:WC_OPEN_REFUSED|', 'ERR:WC_OPEN_UNAVAILABLE|', 'ERR:WC_CHOICES_UNKNOWN|',
                    'ERR:WC_NO_CHOICES|', 'ERR:WC_PHASE_UNKNOWN|', 'ERR:WC_PAUSED|', 'ERR:WC_VOTE_PREFERENCES|')
        if len(rows) == 1 and rows[0].startswith(refusals):
            complete_submission(self.request.journal_id)
            self.request = None
            return _action_result(rows)
        result = await self.confirm(conn)
        if self.pending:
            # Acknowledgements remain visible as requested/registered, not completion.
            return result + '\n' + _action_result(rows)
        if kind == 'open' and any(row.startswith('OK:WC_VOTING_OPEN|') for row in rows):
            return _action_result(rows)
        return result
