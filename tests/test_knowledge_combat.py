"""Combat knowledge through the public build/query CLI; committed local snapshot only."""
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def command(script, *args):
    result = subprocess.run(
        [sys.executable, str(ROOT / 'civ6_knowledge' / script), *map(str, args)],
        text=True, capture_output=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


def query(root, *args):
    return command('query.py', '--root', root, *args)


def test_upgrade_and_formation_keep_target_resources_and_different_eligibility(committed_knowledge_root):
    upgrade = query(committed_knowledge_root, 'show', 'MECHANIC_COMBAT_UPGRADE', '--level', 'evidence')
    rows = [row['facts'] for row in upgrade['evidence']]
    assert {'Unit': 'UNIT_WARRIOR', 'UpgradeUnit': 'UNIT_SWORDSMAN'} in rows
    assert any(row.get('UnitType') == 'UNIT_SWORDSMAN' and row.get('ResourceCost') == 20 for row in rows)
    assert any(row.get('UnitType') == 'UNIT_SWORDSMAN' and row.get('StrategicResource') == 'RESOURCE_IRON' for row in rows)
    formation = query(committed_knowledge_root, 'show', 'MECHANIC_COMBAT_FORMATIONS', '--level', 'evidence')
    rows = [row['facts'] for row in formation['evidence']]
    assert any(row.get('UnitType') == 'UNIT_SWORDSMAN' and row.get('CanFormMilitaryFormation') == 1 for row in rows)
    assert any(row.get('UnitType') == 'UNIT_SIEGE_TOWER' and row.get('CanFormMilitaryFormation') == 0 for row in rows)
    assert {'Name': 'COMBAT_CORPS_STRENGTH_MODIFIER', 'Value': '10'} in rows
    assert {'Name': 'COMBAT_ARMY_STRENGTH_MODIFIER', 'Value': '17'} in rows
    assert any('may not be broken apart' in row.get('Text', '') for row in rows)
