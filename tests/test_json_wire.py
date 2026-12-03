import pytest

from civ_api import decode_rows
from civ_api import (
    observe_victory_progress_response,
)
from test_units_aux_json_wire import frame


@pytest.mark.parametrize("payload", [
    '{"schema_version":1,"rows":[],"rows":[]}',
    '{"schema_version":1,"rows":[NaN]}',
    '{"schema_version":1,"rows":[Infinity]}',
    '{"schema_version":1,"rows":[-Infinity]}',
    '{"schema_version":1,"rows":[1e999]}',
    '{"schema_version":1,"rows":[' + '9' * 400 + ']}',
    '{"schema_version":1,"rows":[],}',
])
def test_python_decoder_rejects_duplicate_keys_nonfinite_numbers_and_malformed_json(payload):
    with pytest.raises(ValueError):
        decode_rows(["VICTORY_JSON|" + payload], "VICTORY_JSON")


@pytest.mark.parametrize("rows", [
    [], ["VICTORY_JSON|{}", "VICTORY_JSON|{}"], ["OTHER|{}"], ["VICTORY_JSON|null"],
    ["VICTORY_JSON|" + '{"schema_version":1,"rows":{}}'],
    ["VICTORY_JSON|" + '{"schema_version":1,"rows":[{}]}'],
    ["VICTORY_JSON|" + '{"schema_version":1,"rows":[],"extra":true}'],
])
def test_json_envelope_requires_one_versioned_array_of_tagged_arrays(rows):
    with pytest.raises(ValueError):
        decode_rows(rows, "VICTORY_JSON")


def test_native_json_preserves_unknown_false_and_zero_without_legacy_defaults():
    rows = frame("VICTORY_JSON", [
        ["VICTORY_CONTEXT", 12, 0], ["VICTORY_ENABLED_KNOWN", True],
        ["VICTORY_CONTACTS_KNOWN", False],
        ["PLAYER", 0, "Rome", 0, None, 0, None, 0, 0, 0, 0, 0, None, False, 0, 0.0, 0.0, 0.0],
        ["VFACT", 0, "Rome", None, 0, None, 0, None, 0, 1, 0, 0, 1, 0],
        ["VICTORY_COMPLETE"],
    ])
    facts = observe_victory_progress_response(rows).require_complete()
    player = facts.players[0]
    assert player.science_vp is None and player.science_vp_needed == 0
    assert player.spaceports is None and player.culture_required == 1
    assert player.has_religion is False and facts.contacts_known is False
    assert facts.enabled_victories == set() and facts.diplomatic_vp_needed is None
