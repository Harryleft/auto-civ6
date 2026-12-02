"""Resources public CLI checks using the committed local-version fixture only."""
import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def query(root, *args):
    result = subprocess.run([
        sys.executable, str(ROOT / 'civ6_knowledge/query.py'),
        '--root', str(root), *args,
    ], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


def test_flood_evidence_retains_independent_damage_yield_and_frequency_definitions(committed_knowledge_root):
    root = committed_knowledge_root
    flood = query(root, 'show', 'RANDOM_EVENT_FLOOD_MAJOR', '--level', 'evidence')
    facts = [(row['source_ref']['table'], row['facts']) for row in flood['evidence']]
    assert any(table == 'RandomEvent_Damages' and row['DamageType'] == 'POPULATION_LOSS'
               and row['Percentage'] == 15 for table, row in facts)
    assert any(table == 'RandomEvent_Yields' and row['FeatureType'] == 'FEATURE_FLOODPLAINS'
               and row['YieldType'] == 'YIELD_FOOD' and row['Percentage'] == 30
               for table, row in facts)
    assert any(table == 'RandomEvent_Frequencies' and row['RealismSettingType'] == 'REALISM_SETTING_MODERATE'
               and row['OccurrencesPerGame'] == 1.5 for table, row in facts)
