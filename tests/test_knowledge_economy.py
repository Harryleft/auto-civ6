"""Economy queries use the committed local-version fixture, never a live game."""
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
KNOWLEDGE = ROOT / 'civ6_knowledge'


def query(root, *args):
    result = subprocess.run(
        [sys.executable, str(KNOWLEDGE / 'query.py'), '--root', str(root), *args],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


def test_building_comparison_preserves_yield_cost_maintenance_and_river_condition(committed_knowledge_root):
    rows = query(committed_knowledge_root, 'show', 'MECHANIC_ECONOMY_PRODUCTION', '--level', 'evidence')['evidence']
    facts = [row['facts'] for row in rows]
    assert {'BuildingType': 'BUILDING_GRANARY', 'YieldChange': 1, 'YieldType': 'YIELD_FOOD'} in facts
    mill = next(row for row in facts if row.get('BuildingType') == 'BUILDING_WATER_MILL' and 'Cost' in row)
    assert (mill['Cost'], mill['Maintenance'], mill['RequiresAdjacentRiver']) == (80, 0, 1)
    granary = query(committed_knowledge_root, 'show', 'BUILDING_GRANARY', '--level', 'rule')
    assert (granary['rule']['facts']['Cost'], granary['rule']['facts']['PrereqTech']) == (65, 'TECH_POTTERY')


def test_common_rules_resolve_from_names_and_preserve_source_rows(committed_knowledge_root):
    root = committed_knowledge_root
    matches = query(root, 'search', '农场', '--topic', 'economy')
    assert 'IMPROVEMENT_FARM' in {entry['id'] for entry in matches['results']}
    farm = query(root, 'show', 'IMPROVEMENT_FARM', '--level', 'rule')
    assert any(record['facts'].get('ResourceType') == 'RESOURCE_WHEAT'
               for record in farm['rule']['related_records'])
    laser = query(root, 'show', 'PROJECT_TERRESTRIAL_LASER', '--level', 'rule')
    assert {'TECH_OFFWORLD_MISSION', 'DISTRICT_SPACEPORT'} <= {
        item['id'] for item in laser['rule']['prerequisites']
    }
