"""Offline, synthetic tests for the SEC freshness preflight resolver."""
import socket

import pytest
from pydantic import ValidationError

from stock_mates.research.sec_freshness_preflight import (
    LocalReadinessV1,
    OfficialMetadataV1,
    PreflightRequestV1,
    resolve_sec_freshness,
)

CIK = '0001234567'
CUTOFF = '2026-07-15T12:00:00.000000Z'
ANNUAL = '0001234567-26-000010'
QUARTER = '0001234567-26-000042'
OLD = '0001234567-25-000005'
SHA = 'a' * 64



def official(entries, *, status='available', older_pages=False, oldest='2025-01-01', cik=CIK):
    return dict(status=status, reason='older_pages_unchecked' if status == 'partial' else None,
                provider='sec_edgar', source='SEC submissions recent filings', cik=cik,
                as_of='2026-07-15T11:00:00.000000Z', older_pages=older_pages,
                oldest_listed_filing_date=oldest, entries=entries)


def entry(accession, form, accepted, filed, *, report='2025-12-31', primary='doc.htm'):
    return dict(form=form, accession=accession, filing_date=filed, acceptance_time=accepted,
                report_date=report, primary_document=primary)


def annual_entry():
    return entry(ANNUAL, '10-K', '2026-02-01T10:00:00.000000Z', '2026-02-01', primary='k.htm')


def quarter_entry(**kw):
    base = dict(report='2026-06-30', primary='q2.htm')
    base.update(kw)
    return entry(QUARTER, '10-Q', '2026-07-10T14:00:00.000000Z', '2026-07-10', **base)


def artifact(verified=True):
    return dict(sha256=SHA, byte_count=10, media_type='text/html', verified=verified)


def local_filing(accession, form, accepted, primary, *, index=True, primary_ok=True,
                 processed=True, cik=CIK):
    return dict(cik=cik, accession=accession, form=form, acceptance_time=accepted,
                primary_document=primary,
                index_artifact=artifact(index) if index is not None else None,
                primary_artifact=artifact(primary_ok) if primary_ok is not None else None,
                admitted=processed, extracted=processed, v3_member=processed)


def ready_annual():
    return local_filing(ANNUAL, '10-K', '2026-02-01T10:00:00.000000Z', 'k.htm')


def local(filings=(), *, index_status='compatible', observations=True, hits=None):
    return LocalReadinessV1.model_validate(dict(
        filings=list(filings), index_status=index_status,
        financial_observations_present=observations, retrieval_hit_count=hits))


def run(entries, filings=(), *, forms=None, meta=None, **local_kw):
    request = PreflightRequestV1.model_validate(
        dict(cik=CIK, cutoff=CUTOFF, source_policy_id='sec-edgar.public-data',
             **({'forms': forms} if forms else {})))
    metadata = OfficialMetadataV1.model_validate(meta or official(entries))
    return resolve_sec_freshness(request, metadata, local(filings, **local_kw))


def kinds(result):
    return [(r.kind, r.accession) for r in result.requirements]


def states(result):
    return {f.accession: f.state for f in result.filings}


def test_empty_local_state_is_the_normal_first_case():
    result = run([annual_entry(), quarter_entry()], index_status='absent', observations=False)
    assert states(result) == {ANNUAL: 'missing_raw', QUARTER: 'missing_raw'}
    assert result.freshness == 'stale' and result.blocking
    assert result.latest_local_eligible is None and result.latest_official_eligible == QUARTER
    assert ('acquire_raw', QUARTER) in kinds(result) and ('acquire_raw', ANNUAL) in kinds(result)
    assert ('prepare_index', None) in kinds(result)
    assert ('prepare_financial_observations', None) in kinds(result)


def test_missing_index_and_primary_returns_exact_requirement():
    result = run([annual_entry(), quarter_entry()], [ready_annual()])
    acquire = [r for r in result.requirements if r.kind == 'acquire_raw']
    assert len(acquire) == 1
    assert (acquire[0].accession, acquire[0].need, acquire[0].primary_document) == (
        QUARTER, ('index', 'primary'), 'q2.htm')
    assert result.freshness == 'stale' and result.latest_local_eligible == ANNUAL
    assert result.request.cutoff == CUTOFF and result.request.cik == CIK
    prov = next(f for f in result.filings if f.accession == QUARTER).provenance
    assert (prov.acceptance_time, prov.primary_document, prov.report_date) == (
        '2026-07-10T14:00:00.000000Z', 'q2.htm', '2026-06-30')


def test_verified_index_is_reused_and_only_primary_is_needed():
    q = local_filing(QUARTER, '10-Q', '2026-07-10T14:00:00.000000Z', 'q2.htm', primary_ok=None)
    result = run([annual_entry(), quarter_entry()], [ready_annual(), q])
    acquire = [r for r in result.requirements if r.kind == 'acquire_raw']
    assert [(r.accession, r.need) for r in acquire] == [(QUARTER, ('primary',))]


def test_tampered_artifact_is_not_reused():
    q = local_filing(QUARTER, '10-Q', '2026-07-10T14:00:00.000000Z', 'q2.htm', index=False)
    result = run([annual_entry(), quarter_entry()], [ready_annual(), q])
    acquire = [r for r in result.requirements if r.kind == 'acquire_raw']
    assert [r.need for r in acquire] == [('index',)]


def test_verified_but_unprocessed_requires_zero_downloads():
    q = local_filing(QUARTER, '10-Q', '2026-07-10T14:00:00.000000Z', 'q2.htm', processed=False)
    result = run([annual_entry(), quarter_entry()], [ready_annual(), q])
    assert states(result)[QUARTER] == 'retained_unprocessed'
    assert not [r for r in result.requirements if r.kind == 'acquire_raw']
    process = [r for r in result.requirements if r.kind == 'process']
    assert [(r.accession, r.steps) for r in process] == [
        (QUARTER, ('admission', 'extraction', 'v3_membership'))]
    assert result.blocking


def test_ready_with_incompatible_index_requires_only_index():
    q = local_filing(QUARTER, '10-Q', '2026-07-10T14:00:00.000000Z', 'q2.htm')
    for status in ('incompatible', 'absent'):
        result = run([annual_entry(), quarter_entry()], [ready_annual(), q], index_status=status)
        assert kinds(result) == [('prepare_index', None)]
        assert result.requirements[0].index_status == status
    assert result.freshness == 'current'


def test_ready_without_observations_requires_only_observations():
    q = local_filing(QUARTER, '10-Q', '2026-07-10T14:00:00.000000Z', 'q2.htm')
    result = run([annual_entry(), quarter_entry()], [ready_annual(), q], observations=False)
    assert kinds(result) == [('prepare_financial_observations', None)]


def test_everything_ready_has_no_requirements():
    q = local_filing(QUARTER, '10-Q', '2026-07-10T14:00:00.000000Z', 'q2.htm')
    result = run([annual_entry(), quarter_entry()], [ready_annual(), q])
    assert result.requirements == () and not result.blocking and result.freshness == 'current'
    assert result.latest_local_eligible == result.latest_official_eligible == QUARTER


def test_8k_is_not_a_default_form_and_is_selectable():
    eight = entry('0001234567-26-000050', '8-K', '2026-07-01T09:00:00.000000Z', '2026-07-01',
                  report=None, primary='ex.htm')
    default = run([annual_entry(), eight], [ready_annual()])
    assert states(default)['0001234567-26-000050'] == 'unsupported_form'
    assert not [r for r in default.requirements if r.kind == 'acquire_raw']
    assert default.latest_official_eligible == ANNUAL
    result = run([annual_entry(), eight], [ready_annual()], forms=['10-K', '8-K'])
    assert [(r.accession, r.need) for r in result.requirements if r.kind == 'acquire_raw'] == [
        ('0001234567-26-000050', ('index', 'primary'))]


@pytest.mark.parametrize('control', ['after_cutoff', 'unsupported_form', 'wrong_issuer',
                                     'identity_conflict', 'retrieval_empty'])
def test_controls_never_broaden_acquisition(control):
    base = [annual_entry()]
    filings = [ready_annual()]
    forms = None
    hits = None
    if control == 'after_cutoff':
        base.append(entry('0001234567-26-000060', '10-Q', '2026-07-16T00:00:00.000000Z', '2026-07-16'))
    elif control == 'unsupported_form':
        base.append(entry('0001234567-26-000061', '10-Q', '2026-07-10T00:00:00.000000Z', '2026-07-10'))
        forms = ['10-K']
    elif control == 'wrong_issuer':
        filings.append(local_filing('0009999999-26-000001', '10-Q', '2026-07-10T00:00:00.000000Z',
                                    'x.htm', index=None, primary_ok=None, cik='0009999999'))
    elif control == 'identity_conflict':
        base.append(quarter_entry())
        filings.append(local_filing(QUARTER, '10-K', '2026-07-10T14:00:00.000000Z', 'q2.htm',
                                    index=None, primary_ok=None))
    else:
        hits = 0
    result = run(base, filings, forms=forms, hits=hits)
    assert not [r for r in result.requirements if r.kind == 'acquire_raw']
    expected = {'after_cutoff': 'after_cutoff', 'unsupported_form': 'unsupported_form',
                'wrong_issuer': 'wrong_issuer', 'identity_conflict': 'identity_conflict'}
    if control in expected:
        assert expected[control] in {f.state for f in result.filings}
        if control == 'identity_conflict':
            assert result.freshness == 'uncertain'
    else:
        assert 'retrieval_empty_not_acquisition' in result.limitations
        assert result.requirements == ()


def test_wrong_issuer_metadata_is_ignored_and_uncertain():
    result = run([annual_entry(), quarter_entry()], [ready_annual()],
                 meta=official([annual_entry(), quarter_entry()], cik='0009999999'))
    assert result.freshness == 'uncertain'
    assert not [r for r in result.requirements if r.kind == 'acquire_raw']


@pytest.mark.parametrize('case', ['unavailable', 'partial_without_anchor', 'no_acceptance',
                                  'no_primary'])
def test_incomplete_metadata_keeps_uncertainty_without_acquisition(case):
    entries = [annual_entry(), quarter_entry()]
    meta = None
    if case == 'unavailable':
        meta = dict(status='unavailable', reason='provider_unavailable', provider=None, source=None,
                    cik=None, as_of=None, older_pages=False, oldest_listed_filing_date=None, entries=[])
    elif case == 'partial_without_anchor':
        meta = official([quarter_entry()], status='partial', older_pages=True, oldest='2026-05-01')
    elif case == 'no_acceptance':
        entries = [annual_entry(), quarter_entry(report='2026-06-30')]
        entries[1]['acceptance_time'] = None
    else:
        entries = [annual_entry(), quarter_entry(primary=None)]
    result = run(entries, [ready_annual()], meta=meta)
    assert result.freshness == 'uncertain'
    acquired = [r.accession for r in result.requirements if r.kind == 'acquire_raw']
    # A complete listed entry may still be acquired; uncertainty only stops further inference.
    assert acquired == ([QUARTER] if case == 'partial_without_anchor' else [])
    if case in ('no_acceptance', 'no_primary'):
        assert states(result)[QUARTER] == 'metadata_incomplete'


def test_partial_metadata_covering_the_anchor_window_is_not_uncertain():
    q = local_filing(QUARTER, '10-Q', '2026-07-10T14:00:00.000000Z', 'q2.htm')
    meta = official([annual_entry(), quarter_entry()], status='partial', older_pages=True,
                    oldest='2025-06-01')
    result = run([], [ready_annual(), q], meta=meta)
    assert result.freshness == 'current' and result.coverage.window_covered


def test_no_annual_anchor_is_uncertain_and_never_acquires():
    result = run([quarter_entry()], [])
    assert result.freshness == 'uncertain' and 'no_annual_anchor' in result.limitations
    assert result.requirements == ()


def test_filings_before_the_annual_anchor_are_out_of_window():
    old = entry(OLD, '10-Q', '2025-11-01T10:00:00.000000Z', '2025-11-01')
    result = run([old, annual_entry()], [ready_annual()])
    assert OLD not in states(result)


def test_fiscal_quarter_is_not_inferred_from_report_date():
    fields = set(type(next(iter(run([annual_entry()], [ready_annual()]).filings))).model_fields)
    assert not {'fiscal_quarter', 'fiscal_period', 'fiscal_year'} & fields


def test_digest_is_deterministic_and_order_independent():
    a = run([annual_entry(), quarter_entry()], [ready_annual()])
    b = run([quarter_entry(), annual_entry()], [ready_annual()])
    assert a.digest == b.digest and len(a.digest) == 64 and a == b
    c = run([annual_entry(), quarter_entry()], [])
    assert c.digest != a.digest


def test_resolver_makes_no_network_or_provider_calls(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError('network used')
    monkeypatch.setattr(socket, 'socket', boom)
    monkeypatch.setattr(socket, 'create_connection', boom)
    assert run([annual_entry(), quarter_entry()], []).blocking


def test_malformed_identity_inputs_are_rejected():
    with pytest.raises(ValidationError):
        PreflightRequestV1.model_validate(dict(cik='0000000000', cutoff=CUTOFF,
                                               source_policy_id='sec-edgar.public-data'))
    with pytest.raises(ValidationError):
        OfficialMetadataV1.model_validate(official([entry('bad', '10-Q', None, '2026-07-10')]))
    with pytest.raises(ValidationError):
        PreflightRequestV1.model_validate(dict(cik=CIK, cutoff='2026-07-15', forms=['10-K'],
                                               source_policy_id='sec-edgar.public-data'))
    with pytest.raises(ValidationError):
        PreflightRequestV1.model_validate(dict(cik=CIK, cutoff=CUTOFF, forms=['S-1'],
                                               source_policy_id='sec-edgar.public-data'))


def test_conflicting_local_copy_does_not_hide_the_newer_official_filing():
    conflict = local_filing(QUARTER, '10-Q', '2026-07-10T14:00:00.000000Z', 'other.htm',
                            index=None, primary_ok=None)
    result = run([annual_entry(), quarter_entry()], [ready_annual(), conflict])
    assert states(result)[QUARTER] == 'identity_conflict'
    assert result.latest_official_eligible == QUARTER and result.latest_local_eligible == ANNUAL
    assert result.freshness == 'uncertain' and 'local_identity_conflict' in result.limitations
    assert not [r for r in result.requirements if r.kind == 'acquire_raw']


def test_local_values_never_fill_gaps_in_official_metadata():
    q = local_filing(QUARTER, '10-Q', '2026-07-10T14:00:00.000000Z', 'q2.htm',
                     index=None, primary_ok=None)
    no_time = quarter_entry()
    no_time['acceptance_time'] = None
    result = run([annual_entry(), no_time], [ready_annual(), q])
    assert states(result)[QUARTER] == 'metadata_incomplete' and result.freshness == 'uncertain'
    assert not [r for r in result.requirements if r.kind == 'acquire_raw']
    result = run([annual_entry(), quarter_entry(primary=None)], [ready_annual(), q])
    assert states(result)[QUARTER] == 'metadata_incomplete'
    assert not [r for r in result.requirements if r.kind == 'acquire_raw']


def test_local_filing_absent_from_trusted_official_metadata_is_uncertain():
    q = local_filing(QUARTER, '10-Q', '2026-07-10T14:00:00.000000Z', 'q2.htm')
    result = run([annual_entry()], [ready_annual(), q])
    assert result.freshness == 'uncertain'
    assert 'local_not_in_official_metadata' in result.limitations


def test_other_source_policies_are_rejected():
    with pytest.raises(ValidationError):
        PreflightRequestV1.model_validate(dict(cik=CIK, cutoff=CUTOFF, source_policy_id='other'))


# #1140: the cap bounds the filings the preflight uses, not the history it discards.
def _old(n, *, filed='2020-03-04', accepted='2020-03-04T10:00:00.000000Z'):
    return entry(f'0001234567-20-{n:06d}', '8-K', accepted, filed, primary='e.htm')


def _raw(entries, **kw):
    return official(entries, **kw)


def test_window_leaves_a_list_within_the_cap_untouched():
    from stock_mates.research.sec_freshness_preflight import window_official_metadata

    def forbidden():
        raise AssertionError('the local filings are only read above the cap')
    raw = _raw([_old(n) for n in range(254)] + [annual_entry(), quarter_entry()])
    assert len(raw['entries']) == 256
    assert window_official_metadata(raw, CUTOFF, forbidden) is raw


def test_window_drops_history_older_than_the_latest_annual_filing_above_the_cap():
    from stock_mates.research.sec_freshness_preflight import window_official_metadata
    raw = _raw([_old(n) for n in range(300)] + [annual_entry(), quarter_entry()], status='partial', older_pages=True)
    with pytest.raises(ValidationError):
        OfficialMetadataV1.model_validate(raw)
    windowed = window_official_metadata(raw, CUTOFF, lambda: ())
    assert [e['accession'] for e in windowed['entries']] == [ANNUAL, QUARTER]
    assert {k: v for k, v in windowed.items() if k != 'entries'} == {k: v for k, v in raw.items() if k != 'entries'}
    assert len(raw['entries']) == 302
    result = run(None, meta=windowed)
    assert result.coverage.metadata_status == 'partial' and result.coverage.older_pages
    assert result.coverage.oldest_listed_filing_date == '2025-01-01' and result.coverage.window_covered


def test_window_applies_the_preflight_entry_rule_at_the_anchor():
    from stock_mates.research.sec_freshness_preflight import window_official_metadata
    same_instant = entry('0001234567-26-000011', '8-K', '2026-02-01T10:00:00.000000Z', '2026-02-01')
    unknown_before = entry('0001234567-26-000012', '8-K', None, '2026-01-31')
    unknown_on = entry('0001234567-26-000013', '8-K', None, '2026-02-01')
    late_annual = entry('0001234567-26-000014', '10-K', '2026-08-01T10:00:00.000000Z', '2026-08-01')
    raw = _raw([_old(n) for n in range(300)] + [annual_entry(), same_instant, unknown_before, unknown_on,
                                                  late_annual])
    kept = [e['accession'] for e in window_official_metadata(raw, CUTOFF, lambda: ())['entries']]
    # A 10-K accepted after the cutoff is not the anchor; the date rule only applies without a time.
    assert set(kept) == {ANNUAL, same_instant['accession'], unknown_on['accession'], late_annual['accession']}


def test_window_keeps_locally_known_old_filings_so_identity_conflicts_still_refuse():
    from stock_mates.research.sec_freshness_preflight import window_official_metadata
    old = _old(7)
    raw = _raw([_old(n) for n in range(300)] + [annual_entry(), quarter_entry()])
    conflicting = local_filing(old['accession'], '8-K', '2020-03-04T11:00:00.000000Z', 'e.htm')
    kept = window_official_metadata(raw, CUTOFF, lambda: [old['accession']])
    assert [e['accession'] for e in kept['entries']] == [old['accession'], ANNUAL, QUARTER]
    result = run(None, [ready_annual(), conflicting], meta=kept)
    assert result.freshness == 'uncertain' and 'local_identity_conflict' in result.limitations
    dropped = window_official_metadata(raw, CUTOFF, lambda: ())
    result = run(None, [ready_annual(), conflicting], meta=dropped)
    assert 'local_identity_conflict' not in result.limitations


def test_window_still_over_the_cap_or_without_an_annual_filing_raises_capacity():
    from stock_mates.data.exceptions import FilingInventoryError
    from stock_mates.research.sec_freshness_preflight import window_official_metadata
    recent = [entry(f'0001234567-26-{n:06d}', '8-K', '2026-03-04T10:00:00.000000Z', '2026-03-04') for n in range(100, 400)]
    for entries in ([annual_entry()] + recent, [_old(n) for n in range(300)]):
        with pytest.raises(FilingInventoryError, match='^inventory_capacity$'):
            window_official_metadata(_raw(entries), CUTOFF, lambda: ())


def test_window_of_a_malformed_over_cap_list_fails_closed():
    from stock_mates.data.exceptions import FilingInventoryError
    from stock_mates.research.sec_freshness_preflight import window_official_metadata
    bad = [{'accession': f'0001234567-20-{n:06d}'} for n in range(300)]
    with pytest.raises(FilingInventoryError, match='^response_invalid$'):
        window_official_metadata(_raw(bad), CUTOFF, lambda: ())
