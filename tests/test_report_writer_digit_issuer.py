"""#1101: an issuer whose trusted name contains a digit gets one fixed writer hint, in every writer request.

The numeric check reads a digit in a name as an amount, so the writer is told to call such an issuer
"the Company". The hint is text only; numeric validation itself is unchanged.
"""
from copy import deepcopy
import json

import pytest

from tests.model_selection import pool_configuration
from tests.test_report_adaptive_sections import run_adaptive
from tests.test_report_planner_led_runtime import AdaptiveClient
from tests.test_report_section_plan import AS_OF
from tests.test_report_writer_completeness import REPAIR, V2, repair_input, writer_args

KINDS = ('draft', 'regeneration', 'patch')


def build(kind, **extra):
    """One writer request as the runtime and the receipt check build it."""
    from stock_mates.research import report_pool_direct_writer as writer
    kind_options = {'draft': {}, 'regeneration': {'repair_code': 'writer_schema_invalid'},
                    'patch': {'repair_code': 'writer_numeric_invalid', 'initial_response': json.dumps(repair_input())}}[kind]
    return writer.pool_writer_request(**writer_args(), configuration=pool_configuration(), repair_policy=REPAIR,
                                      specifics_policy=writer.WRITER_SPECIFICS_POLICY, as_of=AS_OF,
                                      **kind_options, **extra)


@pytest.mark.parametrize('aliases,expected', [
    (('3M CO',), True),
    (('ABC 123 HOLDINGS INC',), True),
    (('３Ｍ CO',), True),               # fullwidth digit
    (('Apple Inc.', 'Apple 5 Co'), True),       # any trusted alias counts
    (('MICROSOFT CORP',), False),
    (('Cube² Inc',), True),                # NFKC turns a superscript into a digit, as numeric v8 reads it
    (('Half½ Inc',), True),
    (('Cube Inc ①',), True),
    (('',), False),
    ((), False)])
def test_digit_issuer_reads_a_decimal_digit_in_any_trusted_name(aliases, expected):
    from stock_mates.research import report_pool_direct_writer as writer
    assert writer.digit_issuer(aliases) is expected


@pytest.mark.parametrize('kind', KINDS)
def test_digit_issuer_hint_is_in_every_writer_request_exactly_once(kind):
    from stock_mates.research import report_pool_direct_writer as writer
    hint = writer.DIGIT_ISSUER_GUIDANCE
    messages, controls, raw = build(kind, trusted_subject_aliases=('3M CO',))
    plain_messages, plain_controls, plain_raw = build(kind)
    assert messages[0].content.count(hint) == 1
    # Fixed text: no name is copied into the prompt, and nothing else about the request changes.
    assert '3M' not in hint and 'digit' in hint and 'the Company' in hint
    assert messages[0].content.replace(hint, '') == plain_messages[0].content
    assert messages[1].content == plain_messages[1].content and controls == plain_controls
    # The checklist stays out of the numeric patch, as before.
    assert messages[0].content.endswith(writer.NUMERIC_CHECKLIST) == (kind != 'patch')
    assert raw == writer.configured_request_bytes(messages, controls, pool_configuration().writer)
    assert len(raw) - len(plain_raw) > len(hint.encode())  # JSON-escaped, so never smaller than its text


@pytest.mark.parametrize('kind', KINDS)
@pytest.mark.parametrize('aliases', [(), ('MICROSOFT CORP',), ('Apple Inc.', 'Apple Computer')])
def test_other_issuers_request_bytes_are_unchanged(kind, aliases):
    from stock_mates.research import report_pool_direct_writer as writer
    request = build(kind, trusted_subject_aliases=aliases)
    assert request[2] == build(kind)[2]
    assert writer.DIGIT_ISSUER_GUIDANCE not in request[0][0].content


def test_hint_size_is_name_independent_and_inside_the_forecast_reserve():
    from stock_mates.research import report_pool_direct_writer as writer
    assert writer.DIGIT_RESERVE_BYTES >= 2 * len(writer.DIGIT_ISSUER_GUIDANCE.encode())
    for kind in KINDS:
        plain = len(build(kind)[2])
        sizes = {len(build(kind, trusted_subject_aliases=(name,))[2]) - plain
                 for name in ('3M CO', 'A' * 400 + '1', '１' * 50)}
        assert len(sizes) == 1 and 0 < sizes.pop() <= writer.DIGIT_RESERVE_BYTES


@pytest.mark.parametrize('aliases', [('3M CO',), ('MICROSOFT CORP',), '3M CO', ('3M CO', 3), [None]])
def test_aliases_without_the_current_specifics_policy_or_of_the_wrong_type_fail_closed(aliases):
    from stock_mates.research import report_pool_direct_writer as writer
    # The hint is never silently dropped: aliases need the current policy, whatever the name.
    with pytest.raises(ValueError, match='writer_specifics_policy_invalid'):
        writer.pool_writer_request(**writer_args(), configuration=pool_configuration(), trusted_subject_aliases=aliases)
    if aliases == ('3M CO',):
        with pytest.raises(ValueError, match='writer_specifics_policy_invalid'):
            writer.pool_writer_request(**writer_args(), configuration=pool_configuration(),
                                       trusted_subject_aliases=aliases, specifics_policy=None, as_of=None)


class Recording(AdaptiveClient):
    """The adaptive test client, keeping each stage's system prompt."""
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.systems = []

    def complete(self, messages, *, controls):
        self.systems.append((controls.response_format['json_schema']['name'], messages[0].content))
        return super().complete(messages, controls=controls)


def run_with_name(tmp_path, monkeypatch, company_name):
    """A run whose first draft needs the numeric repair, so that every writer stage dispatches."""
    from tests import test_whole_filing_coverage as coverage
    original = coverage._issuer_identity
    if company_name is not None:
        monkeypatch.setattr(coverage, '_issuer_identity',
                            lambda **kw: original(**kw).model_copy(update={'company_name': company_name}))
    patch = {'items': [{'kind': 'claim', 'ordinal': 2, 'text': None, 'citation_ids': []}]}
    client = Recording(writer_outputs=[repair_input(), patch])
    receipt, client, directory = run_adaptive(tmp_path, variant=V2, client=client)
    return receipt, client


def test_a_digit_name_run_sends_the_hint_to_the_draft_and_the_repair_and_replays(tmp_path, monkeypatch):
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.report_planner_led_receipt import RetiredReceiptError, seal_record, verify_planner_receipt
    receipt, client = run_with_name(tmp_path, monkeypatch, '3M CO')
    hint = writer.DIGIT_ISSUER_GUIDANCE
    by_stage = {}
    for stage, system in client.systems:
        by_stage.setdefault(stage, []).append(system.count(hint))
    assert by_stage['report_section_writer_v1'] == [1] and by_stage['report_numeric_repair_v1'] == [1]
    assert by_stage['stock_mates_report_plan_v2'] == [0, 0]  # neither planner stage's prompt carries the hint
    assert receipt.record['trusted_subject_aliases'] == ['3M CO']
    assert receipt.record['writer_specifics_policy'] == writer.WRITER_SPECIFICS_POLICY
    assert verify_planner_receipt(receipt) == receipt
    # The verification above rebuilds every writer request, hint included, from the recorded aliases; a changed
    # alias also fails it (its brief and company context are bound to the name first).
    record = deepcopy(receipt.record)
    record['trusted_subject_aliases'] = ['Apple Inc.']
    with pytest.raises(ValueError, match='planner_receipt_integrity_failed'):
        verify_planner_receipt(receipt.model_copy(update={'record': record, 'receipt_digest': seal_record(record)}))
    # The earlier writer-instructions version is retired, never replayed.
    record = deepcopy(receipt.record)
    record['writer_specifics_policy'] = 'report-writer-specifics.v10'
    with pytest.raises(RetiredReceiptError, match='planner_receipt_retired'):
        verify_planner_receipt(receipt.model_copy(update={'record': record, 'receipt_digest': seal_record(record)}))


def test_another_issuers_run_never_carries_the_hint(tmp_path, monkeypatch):
    from stock_mates.research import report_pool_direct_writer as writer
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt
    receipt, client = run_with_name(tmp_path, monkeypatch, None)
    assert len(client.systems) >= 3
    assert not any(writer.DIGIT_ISSUER_GUIDANCE in system for _, system in client.systems)
    assert not writer.digit_issuer(receipt.record['trusted_subject_aliases'])
    assert verify_planner_receipt(receipt) == receipt
