"""Victory and religion queries use the committed local-version fixture, never a live game."""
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


def test_belief_effect_and_spread_pressure_keep_source_link_and_distinct_ranges(committed_knowledge_root):
    facts = [entry['facts'] for entry in query(committed_knowledge_root, 'show', 'MECHANIC_VICTORY_BELIEFS_SPREAD', '--level', 'evidence')['evidence']]
    assert {'BeliefType': 'BELIEF_RELIGIOUS_COLONIZATION', 'ModifierID': 'RELIGIOUS_COLONIZATION_AUTO_SPREAD'} in facts
    assert any(row.get('BeliefClassType') == 'BELIEF_CLASS_ENHANCER' and row['MaxInReligion'] == 1 for row in facts)
    assert {'Name': 'RELIGION_SPREAD_ADJACENT_CITY_DISTANCE', 'Value': '10'} in facts
    assert {'Name': 'RELIGION_SPREAD_RANGE_COMBAT_VICTORY', 'Value': '6'} in facts
    belief = query(committed_knowledge_root, 'show', 'BELIEF_RELIGIOUS_COLONIZATION', '--level', 'rule')['rule']['facts']
    assert belief['BeliefClassType'] == 'BELIEF_CLASS_ENHANCER'
