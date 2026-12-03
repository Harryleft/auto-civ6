"""Optional native culture observations stay read-only and scoped to contacts."""

from dataclasses import asdict
import json

from civ_api import lua as lq
from civ_api import GameState
from civ_api import observe_victory_progress_response
from civ_api import narrate_victory_progress
from test_victory_lua_execution import VictoryConn, run


def frame(rows):
    payload = json.dumps({"schema_version": 1, "rows": rows}, separators=(",", ":"))
    return [f"VICTORY_JSON|{payload}"]


def test_native_dominance_is_not_inferred_from_tourist_totals_and_keeps_both_directions():
    conn = VictoryConn()
    conn.lua.execute('''
Players[1]:GetCulture().IsDominantOver=function(_, target) assert(target==0); return true end
Players[1]:GetCulture().GetTurnsUntilVictory=function() return 17 end
''')
    facts = run(GameState(conn).get_victory_progress())
    assert facts.culture_dominance == {0: {1: False}, 1: {0: True}}
    assert facts.culture_turns_until_victory == {0: None, 1: 17}
    assert facts.players[1].culture_visiting == 1
    assert facts.players[1].culture_required == 41
    assert asdict(facts)["culture_dominance"][1][0] is True
    assert "Known rival -> Our civilization: native cultural dominance true" in narrate_victory_progress(facts)
    rows = [json.loads(row) for row in narrate_victory_progress(facts, compact=True).splitlines() if row.startswith("[")]
    assert ["Known rival", "Our civilization", True] in rows
    assert ["Known rival", 17, "native estimate"] in rows
    assert not any("Request" in source or "Network.SaveGame" in source for source in conn.calls)


def test_typed_native_rows_validate_player_ids_boolean_and_finite_forecast():
    for row in [["CULTURE_NATIVE", 1, float("nan")], ["CULTURE_NATIVE", 63, 1],
                ["CULTURE_NATIVE", 1.5, 3], ["CULTURE_DOMINANCE", 1, 2, "invalid"],
                ["CULTURE_DOMINANCE", 1, 1, True]]:
        assert observe_victory_progress_response(frame([row])).problems
    facts = lq.parse_victory_progress_response(frame([
        ["CULTURE_NATIVE", 1, -1], ["CULTURE_DOMINANCE", 1, 2, None],
    ]))
    assert facts.culture_turns_until_victory[1] == -1
    assert facts.culture_dominance[1][2] is None
