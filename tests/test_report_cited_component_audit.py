"""writer-cited-component-audit.v1 and the numeric repair that carries it (#1049): deterministic, zero-network."""
from copy import deepcopy
import json

import pytest

from tests.model_selection import pool_configuration
from tests.test_report_adaptive_sections import run_adaptive
from tests.test_report_planner_led_runtime import prepared
from tests.test_report_section_plan import candidate_output
from tests.test_report_writer_completeness import (
    FIGURE_CLAIM, FIGURE_PASSAGE, REPAIR, V2, drivers_claim, patch_of, repair_input, writer_args,
)
from tests.synthetic_money import NET_SALES_AMOUNT

AUDIT = 'writer-cited-component-audit.v1'
NETWORK = ('At the end of 2025 we operated 1,595 branch locations in 25 countries, supported by '
           '15 distribution centers, and employed 24,489 people.')
COUNTS_CLAIM = 'Enterprise software contracts. At the end of 2025 it had 1,595 branch locations in 25 countries. [P1]'


def claim(text, section='economics', citation_ids=('P1',)):
    return {**candidate_output()['claims'][0], 'section': section, 'text': text, 'citation_ids': list(citation_ids)}


def audit_args(*bodies):
    """P1.. carry the given bodies; every other input is the synthetic adaptive v2 fixture."""
    from stock_mates.research.report_planner_led import expand_candidates, factor_candidates
    args = writer_args()
    base = expand_candidates(args['package']['passages'])[0]
    args['package']['passages'] = factor_candidates([
        {**base, 'id': f'P{n}', 'chunk_id': f'synthetic-{n}', 'body': body, 'context': ''} for n, body in enumerate(bodies, 1)])
    return args


def findings(body, *claims, limitations=(), extra=()):
    from stock_mates.research.report_cited_component_audit import audit_findings
    args = audit_args(body, *extra)
    return audit_findings(list(claims), limitations=list(limitations), package=args['package'], report_plan=args['report_plan'])


def values(found, kind=None):
    return sorted(i['value'] for f in found for i in f['items'] if kind is None or i['kind'] == kind)


# --- extraction ------------------------------------------------------------------------------

def test_counts_are_items_until_a_claim_of_the_section_carries_them():
    found = findings(NETWORK, claim('Enterprise software contracts. [P1]'))
    # Items keep the passage's own surface form.
    assert values(found, 'numeral') == ['1,595', '15', '24,489', '25']
    assert [(f['section_id'], f['alias']) for f in found] == [('economics', 'P1')]
    assert found[0]['sentence'] == NETWORK
    # The carried figures drop out; the rest stay listed, figures compared without separators.
    assert values(findings(NETWORK, claim(COUNTS_CLAIM.replace('1,595', '1595'))), 'numeral') == ['15', '24,489']


@pytest.mark.parametrize('sentence,expected', [
    # Policy v8 bars narrative monetary amounts: a monetary sentence yields only its percent and basis-point figures.
    (f'Net sales grew 8.2% to {NET_SALES_AMOUNT} in the third quarter of 2026 across 40 regions.', ['8.2%']),
    ('Pricing contributed about 240 basis points to net sales growth in the quarter.', ['240 basis points']),
    # Scale words and currency never become items, nor do years, dates and filing references.
    ('The backlog stood at 450 million units of demand at quarter end.', []),
    ('On June 30, 2026 the company opened its new campus in the region.', []),
    ('See Item 7 and Note 12 of the annual report for more detail.', []),
])
def test_numerals_follow_numeric_policy_v8_exclusions(sentence, expected):
    assert values(findings(sentence, claim('Enterprise software contracts. [P1]')), 'numeral') == expected


def test_names_lists_and_cues_are_items():
    body = ('Our competitors include Northwind Devices, Contoso Semiconductor and Fabrikam Power. '
            'The industry is large, fragmented and highly competitive. '
            'Storage was our largest end market in 2025. '
            'Jane Roe ceased serving as Chief Financial Officer, and John Doe was named Interim Chief Financial Officer.')
    found = findings(body, claim('Enterprise software contracts. The industry is large. [P1]'))
    names = values(found, 'name')
    assert {'Northwind Devices', 'Contoso Semiconductor', 'Fabrikam Power', 'Jane Roe', 'John Doe'} <= set(names)
    lists = values(found, 'list')
    assert {'fragmented', 'highly competitive'} <= set(lists)
    assert 'large' not in lists  # carried by the claim
    assert values(found, 'cue') == ['largest']


def test_issuer_initials_sentence_starts_and_short_lines_are_not_items():
    body = ('Acme Widget Systems designs power chips for data centers worldwide. '
            'The Company sells through distributors in many regions.\n\nTable of Contents\n\n7\n\nPART I')
    found = findings(body, claim('AWS designs power chips for data centers. The company sells through distributors. [P1]'))
    assert values(found) == []


def test_names_are_carried_anywhere_in_the_report_other_items_only_in_the_section():
    body = 'Our competitors include Northwind Devices and Contoso Semiconductor across 25 countries.'
    other = claim('Northwind Devices and Contoso Semiconductor compete in 25 countries. [P2]', section='risks', citation_ids=('P2',))
    found = findings(body, claim('Enterprise software contracts. [P1]'), other, extra=(body,))
    economics = [f for f in found if f['section_id'] == 'economics']
    assert values(economics, 'name') == [] and values(economics, 'numeral') == ['25']


def test_a_limitation_declares_an_item_and_uncited_passages_are_never_audited():
    found = findings(NETWORK, claim('Enterprise software contracts. [P1]'),
                     limitations=['The branch count of 1,595 and 25 countries are omitted; 15 and 24,489 are not compared. [P1]'])
    assert values(found) == []
    assert findings('Enterprise software contracts.', claim('Enterprise software contracts. [P1]'), extra=(NETWORK,)) == []


# --- routing into the numeric repair ------------------------------------------------------------

def audit_initial():
    value = candidate_output()
    value['claims'] = [claim('Enterprise software contracts. [P1]'), drivers_claim(FIGURE_CLAIM)]
    return json.dumps(value)


def test_the_repair_is_the_adaptive_v2_default_with_a_bounded_suffix():
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.canonical import canonical_json_bytes_v1
    assert writer.NUMERIC_REPAIR_POLICY == REPAIR and writer.NUMERIC_REPAIR_POLICIES == {REPAIR}
    assert writer.ADAPTIVE_REPAIR_POLICIES == {V2: 'report-numeric-repair.v12'}  # #1100, #1115, #1163
    assert len(canonical_json_bytes_v1(writer.NUMERIC_PATCH_SUFFIX)) - 2 <= 4096 - 1024


def test_an_optional_audit_item_is_offered_beside_required_items():
    from stock_mates.research import report_pool_direct_writer as writer
    args = audit_args(NETWORK, FIGURE_PASSAGE)
    initial = audit_initial()
    items = writer.numeric_repair_items(initial, **args, repair_policy=REPAIR)['items']
    assert [(i['ordinal'], i['violations'][0]['rule']) for i in items] == [(2, 'N3'), (1, 'retention')]
    assert items[1]['violations'][0]['reason'] == writer.AUDIT_REASON
    assert items[1]['uncarried'] == [{'alias': 'P1', 'sentence': NETWORK, 'missing': ['1,595', '25', '15', '24,489']}]
    messages, _, _ = writer.pool_writer_request(configuration=pool_configuration(), **args, repair_code='writer_numeric_invalid',
                                                repair_policy=REPAIR, initial_response=initial)
    assert messages[0].content.endswith(writer.NUMERIC_PATCH_SUFFIX + writer.NUMERIC_PATCH_DATES)


def test_a_claim_that_carries_another_item_is_never_extended():
    from stock_mates.research import report_pool_direct_writer as writer
    args = audit_args(NETWORK)
    value = candidate_output()
    value['claims'] = [claim('Enterprise software contracts grew 7.5%. [P1]')]
    items = writer.numeric_repair_items(json.dumps(value), **args, repair_policy=REPAIR)['items']
    assert [(i['ordinal'], i['violations'][0]['rule']) for i in items] == [(1, 'N3')]


# Audit items return only the added sentences; the original claim is never re-sent, so it cannot drift.
ADDED = 'It had 1,595 branch locations in 25 countries and 24,489 employees. [P1]'
EXTENDED = 'Enterprise software contracts. [P1] ' + ADDED


@pytest.mark.parametrize('case,outcome', [
    ('extended', 'extended'), ('null', 'kept'), ('omitted', 'kept'), ('unknown_name', 'reverted'),
    ('unknown_figure', 'reverted'), ('ids', 'reverted'), ('three_sentences', 'reverted'), ('unmarked', 'reverted'),
    ('echo', 'reverted'),
    ('foreign_marker', 'reverted')])
def test_extension_outcomes_never_withhold(case, outcome):
    from stock_mates.research import report_pool_direct_writer as writer
    args = audit_args(NETWORK, FIGURE_PASSAGE)
    initial = audit_initial()
    text, ids = {'extended': (ADDED, ['P1']), 'null': (None, []), 'omitted': (None, None),
                 'unknown_name': ('Northwind Devices runs 1,595 branch locations. [P1]', ['P1']),
                 'unknown_figure': ('It had 1,700 branch locations. [P1]', ['P1']),
                 'ids': (ADDED[:-5] + ' [P1] [P2]', ['P1', 'P2']),
                 'three_sentences': ('It had 1,595 branches. It had 25 countries. It had 24,489 employees. [P1]', ['P1']),
                 'unmarked': ('It had 1,595 branch locations in 25 countries.', ['P1']),
                 # An echo of the original would deliver the claim's sentence twice.
                 'echo': ('Enterprise software contracts. It had 1,595 branch locations. [P1]', ['P1']),
                 'foreign_marker': ('It had 1,595 branch locations in 25 countries. [P2]', ['P1'])}[case]
    rows = [(2, None, [])] + ([] if case == 'omitted' else [(1, text, ids)])
    result = writer.parse_pool_writer(patch_of(*rows), **args, repair_policy=REPAIR, initial_response=initial, allow_withholding=True)
    assert result['withholding']['extensions'] == [{'ordinal': 1, 'outcome': outcome}]
    assert [i['ordinal'] for i in result['withholding']['items']] == [2]
    assert result['claims'][0]['text'] == ('Enterprise software contracts. [P1] ' + text if outcome == 'extended'
                                           else 'Enterprise software contracts. [P1]')


@pytest.mark.parametrize('added,supported', [
    # Sentence starts, the issuer's acronym and hyphenation variants are not new names.
    ('New stores opened. Research continued. [P1]', True),
    ('AWS runs DC-to-DC converters. [P1]', True),
    ('Northwind Devices supplies AWS. [P1]', False),
])
def test_name_check_reads_each_added_sentence(added, supported):
    from stock_mates.research.report_cited_component_audit import added_names_supported
    evidence = 'Acme Widget Systems sells DC to DC converters. New stores opened and research continued.'
    assert added_names_supported('Acme Widget Systems designs chips. [P1]', added, evidence) is supported


def test_audit_items_give_way_first_to_the_unchanged_limits(monkeypatch):
    from stock_mates.research import report_pool_direct_writer as writer
    args = audit_args(NETWORK, FIGURE_PASSAGE)
    initial = audit_initial()
    full = writer.numeric_repair_items(initial, **args, repair_policy=REPAIR)
    required = {**full, 'items': full['items'][:1]}
    from stock_mates.research.canonical import canonical_json_bytes_v1
    monkeypatch.setattr(writer, 'NUMERIC_REPAIR_LIMIT', len(canonical_json_bytes_v1(required)))
    assert writer.numeric_repair_items(initial, **args, repair_policy=REPAIR) == required
    monkeypatch.undo()
    monkeypatch.setattr(writer, 'EXTENSION_LIMIT', 0)
    assert writer.numeric_repair_items(initial, **args, repair_policy=REPAIR) == required


# --- the record ---------------------------------------------------------------------------------

def test_record_outcomes_and_remaining_items_after_the_patch():
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.report_cited_component_audit import POLICY
    args = audit_args(NETWORK, FIGURE_PASSAGE)
    initial = audit_initial()
    generated = writer.parse_pool_writer(patch_of((2, None, []), (1, ADDED, ['P1'])), **args, repair_policy=REPAIR,
                                         initial_response=initial, allow_withholding=True)
    record = writer.cited_component_audit(generated, initial_response=initial, **args, repair_policy=REPAIR)
    assert POLICY == AUDIT and record['policy'] == AUDIT and record['basis'] == 'initial'
    [row] = [f for f in record['findings'] if f['section_id'] == 'economics']
    assert (row['ordinal'], row['outcome'], row['remaining']) == (1, 'extended', ['15'])
    # Accepted without a patch: the same misses are recorded against the delivered claims, never repaired.
    accepted = writer.parse_pool_writer(json.dumps({**candidate_output(), 'claims': [claim('Enterprise software contracts. [P1]')]}),
                                        **args, repair_policy=REPAIR)
    record = writer.cited_component_audit(accepted, initial_response=None, **args, repair_policy=REPAIR)
    assert record['basis'] == 'final'
    assert [(f['outcome'], f['reason'], f['remaining']) for f in record['findings']] == [
        ('not_offered', 'no_patch', ['1,595', '25', '15', '24,489'])]


# --- native receipts -----------------------------------------------------------------------------

@pytest.mark.parametrize('route', ['numeric', 'accepted'])
def test_native_receipt_records_the_audit_replays_and_tamper_fails(tmp_path, route):
    from stock_mates.research.report_planner_led_receipt import (
        RetiredReceiptError, load_planner_receipt, seal_record, verify_planner_receipt)
    outputs = {'numeric': [repair_input(), {'items': [{'kind': 'claim', 'ordinal': 2, 'text': None, 'citation_ids': []}]}],
               'accepted': [candidate_output()]}[route]
    receipt, _, directory = run_adaptive(tmp_path, variant=V2, writer_outputs=outputs)
    record = receipt.record
    assert record['repair_policy'] == REPAIR
    assert record['cited_component_audit']['policy'] == AUDIT
    assert record['cited_component_audit']['basis'] == ('initial' if route == 'numeric' else 'final')
    assert ('extensions' in record['withholding']) == (route == 'numeric')
    assert 'grounding' not in record['withholding']
    assert load_planner_receipt(next(directory.glob('*.json'))) == receipt
    faults = ['repair_relabel', 'audit_drop', 'audit_relabel', 'audit_basis', 'grounding_add']
    faults += ['extensions_add'] if route == 'numeric' else ['extensions_add_accepted']
    for fault in faults:
        changed = deepcopy(record)
        if fault == 'repair_relabel': changed['repair_policy'] = 'report-numeric-repair.v3'
        if fault == 'audit_drop': changed.pop('cited_component_audit')
        if fault == 'audit_relabel': changed['cited_component_audit']['policy'] = 'writer-cited-component-audit.v2'
        if fault == 'audit_basis': changed['cited_component_audit']['basis'] = 'initial' if route == 'accepted' else 'final'
        if fault == 'grounding_add': changed['withholding']['grounding'] = 'report-claim-grounding.v1'
        if fault == 'extensions_add': changed['withholding']['extensions'].append({'ordinal': 1, 'outcome': 'extended'})
        if fault == 'extensions_add_accepted': changed['withholding']['extensions'] = []
        tampered = receipt.model_copy(update={'record': changed, 'receipt_digest': seal_record(changed)})
        # An older repair policy is retired (#1185); every other field still fails integrity.
        error, code = ((RetiredReceiptError, 'planner_receipt_retired') if fault == 'repair_relabel'
                       else (ValueError, 'planner_receipt_integrity_failed'))
        with pytest.raises(error, match=code):
            verify_planner_receipt(tampered)


# --- the added-sentence cap: a setting, recorded and replayed ---------------------------------------

THREE = 'It had 1,595 branches. It had 25 countries. It had 24,489 employees. [P1]'


def test_the_cap_setting_defaults_to_two_and_admits_only_two_or_three(monkeypatch):
    from pydantic import ValidationError
    from stock_mates.config import Settings
    assert Settings(_env_file=None).report_extension_sentences == 2
    monkeypatch.setenv('STOCK_MATES_REPORT_EXTENSION_SENTENCES', '3')  # environment values arrive as strings
    assert Settings(_env_file=None).report_extension_sentences == 3
    monkeypatch.delenv('STOCK_MATES_REPORT_EXTENSION_SENTENCES')
    assert Settings(_env_file=None, report_extension_sentences=3).report_extension_sentences == 3
    with pytest.raises(ValidationError):
        Settings(_env_file=None, report_extension_sentences=4)


def test_the_cap_governs_the_patch_prompt_and_which_extensions_apply():
    from stock_mates.research import report_pool_direct_writer as writer
    args = audit_args(NETWORK, FIGURE_PASSAGE)
    initial = audit_initial()
    request = lambda **cap: writer.pool_writer_request(configuration=pool_configuration(), **args, **cap,
        repair_code='writer_numeric_invalid', repair_policy=REPAIR, initial_response=initial)[0][0].content
    assert request() == request(extension_sentences=2) and 'one or two new sentences' in request()
    assert 'one to three new sentences' in request(extension_sentences=3)
    parse = lambda **cap: writer.parse_pool_writer(patch_of((2, None, []), (1, THREE, ['P1'])), **args, **cap, repair_policy=REPAIR,
                                                   initial_response=initial, allow_withholding=True)['withholding']['extensions']
    assert parse() == [{'ordinal': 1, 'outcome': 'reverted'}]
    assert parse(extension_sentences=3) == [{'ordinal': 1, 'outcome': 'extended'}]
    for bad in (1, 4):
        with pytest.raises(ValueError, match='writer_repair_code_invalid'):
            parse(extension_sentences=bad)


@pytest.mark.parametrize('cap', [None, 3])
def test_native_receipts_record_the_cap_and_replay_with_it(tmp_path, cap):
    from stock_mates.research.report_planner_led_receipt import seal_record, verify_planner_receipt
    outputs = [repair_input(), {'items': [{'kind': 'claim', 'ordinal': 2, 'text': None, 'citation_ids': []}]}]
    receipt, _, _ = run_adaptive(tmp_path, variant=V2, writer_outputs=outputs,
                                 producer_options={} if cap is None else {'extension_sentences': cap})
    assert receipt.record['cited_component_audit']['extension_sentences'] == (cap or 2)
    verify_planner_receipt(receipt)
    changed = deepcopy(receipt.record)
    changed['cited_component_audit']['extension_sentences'] = 5 - (cap or 2)
    with pytest.raises(ValueError, match='planner_receipt_integrity_failed'):
        verify_planner_receipt(receipt.model_copy(update={'record': changed, 'receipt_digest': seal_record(changed)}))


# --- restated extensions revert (#1091) -------------------------------------

@pytest.mark.parametrize('added,own,others,expected', [
    # The #1030 shapes: a sentence copied onto another claim, a reworded own sentence, a Fact echoing the Outlook.
    ('The service plan covers repairs and replacements worldwide.', ['Stores sell devices.'],
     ['The service plan covers repairs and replacements worldwide.'], True),
    ('In fiscal 2026 versus fiscal 2025, phone sales increased due to higher sales of premium models.',
     ['During fiscal 2026 compared with fiscal 2025, phone sales increased due to higher sales of premium models.'], [], True),
    ('Supply constraints and rising component costs are expected to continue to affect results.', ['Margins fell.'],
     ['The company expects supply constraints and rising component costs to continue to affect results.'], True),
    # A genuinely new sentence, and parallel wording about a different subject, still extend.
    ('It had branch locations in many countries and thousands of employees.', ['Enterprise software contracts.'],
     ['Margins fell on mix.'], False),
    ('In fiscal 2026 versus fiscal 2025, tablet sales were flat due to lower education demand.', ['Laptops grew.'],
     ['In fiscal 2026 versus fiscal 2025, phone sales increased due to higher sales of premium models.'], False),
    # Adding the figure a short claim lacks is the defect 1 fix, not a restatement.
    ('Segment sales grew 7.5% in the third quarter of 2026.', ['Segment sales grew in the latest quarter.'], [], False),
])
def test_restatement_rule(added, own, others, expected):
    from stock_mates.research.report_pool_direct_writer import restates
    assert restates(added, own, others) is expected


@pytest.mark.parametrize('text,outcome', [
    (ADDED, 'extended'),
    ('Enterprise software contracts are in place. [P1]', 'reverted'),
])
def test_a_reworded_own_sentence_reverts(text, outcome):
    from stock_mates.research import report_pool_direct_writer as writer
    args = audit_args(NETWORK, FIGURE_PASSAGE)
    result = writer.parse_pool_writer(patch_of((2, None, []), (1, text, ['P1'])), **args, repair_policy=REPAIR,
                                      initial_response=audit_initial(), allow_withholding=True)
    assert result['withholding']['extensions'] == [{'ordinal': 1, 'outcome': outcome}]
    assert [i['ordinal'] for i in result['withholding']['items']] == [2]


def test_an_audit_item_lists_at_most_three_passage_sentences():
    from stock_mates.research import report_pool_direct_writer as writer
    body = ' '.join(f'Region {n} had {n}00 branch locations.' for n in range(1, 7))
    args = audit_args(body, FIGURE_PASSAGE)
    items = writer.numeric_repair_items(audit_initial(), **args, repair_policy=REPAIR)['items']
    assert len(items[1]['uncarried']) == writer.EXTENSION_CUES == 3


def test_an_extension_failing_claim_grounding_reverts(monkeypatch):
    """#1185: the claim-grounding check (G1) still gates every audit extension; it is no longer a repair item."""
    from stock_mates.research import report_pool_direct_writer as writer
    args = audit_args(NETWORK, FIGURE_PASSAGE)
    initial = audit_initial()
    def parse():
        result = writer.parse_pool_writer(patch_of((2, None, []), (1, ADDED, ['P1'])), **args, repair_policy=REPAIR,
                                          initial_response=initial, allow_withholding=True)
        return result['withholding']['extensions']
    assert parse() == [{'ordinal': 1, 'outcome': 'extended'}]
    monkeypatch.setattr(writer, 'grounding_violations', lambda text, rows: [{'rule': 'G1', 'reason': 'stub'}])
    assert parse() == [{'ordinal': 1, 'outcome': 'reverted'}]
