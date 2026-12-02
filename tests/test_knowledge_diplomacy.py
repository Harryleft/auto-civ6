"""Diplomacy public CLI checks use the committed snapshot, not a game install."""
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


def test_route_guide_exposes_domestic_international_distinction_without_loading_evidence_in_summary(committed_knowledge_root):
    root = committed_knowledge_root
    ident = 'MECHANIC_DIPLOMACY_ROUTES'
    found = query(root, 'search', '商路资格', '--topic', 'diplomacy')['results']
    assert [card['id'] for card in found] == [ident]
    assert 'rule' not in found[0] and 'source_refs' not in found[0]
    rule = query(root, 'show', ident, '--level', 'rule')['rule']
    assert all(set(condition) == {'interpretation'} for condition in rule['conditions'])
    assert rule['limitations']  # The local encyclopedia capacity caveat must travel with the rule.
    card = query(root, 'show', ident, '--level', 'evidence')
    assert any(row['source_ref']['table'] == 'District_TradeRouteYields'
               and row['facts']['YieldType'] == 'YIELD_SCIENCE'
               and row['facts']['YieldChangeAsDomesticDestination'] == 0.0
               and row['facts']['YieldChangeAsInternationalDestination'] == 1.0
               for row in card['evidence'])
    assert any(row['source_ref']['table'] == 'CivilopediaTexts'
               and row['facts']['Tag'] == 'LOC_PEDIA_CONCEPTS_PAGE_TRADE_3_CHAPTER_CONTENT_PARA_1'
               and row['facts']['Language'] == 'en_US'
               and row['facts']['Source'] == 'user/Cache/DebugLocalization.sqlite'
               for row in card['evidence'])
