"""Public input boundaries and owner ordering on direct and MCP gameplay paths."""

import pytest
from civ_api import parse_command
from civ_api import CommandError


@pytest.mark.parametrize(("command", "field"), [
    ("city production 0 --item UNIT_SETTLER", "item_type"),
    ("city production 0 --item-type UNIT", "item_name"),
    ("city production 0 --item-type UNIT --item bad", "item_name"),
    ("spy action 0 escape: 0 0 --execute", "action"),
    ("spy action 0 escape 0 0 --execute", "action"),
    ("city focus -1 food --execute", "city_id"),
])
def test_named_command_rejects_bad_entity_or_incomplete_selection(command, field):
    with pytest.raises(CommandError) as error:
        parse_command(command)
    assert error.value.details["issues"][0]["path"] == [field]
