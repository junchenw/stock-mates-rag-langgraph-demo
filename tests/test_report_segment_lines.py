"""Segment line extraction, retention and selection as pure functions (#1001)."""
from types import SimpleNamespace

import pytest

from stock_mates.research import report_segment_lines as segments
from tests.test_report_langgraph import segment_xbrl
from tests.test_report_source_first import _filing

CIK, ACCESSION, CUTOFF = '0000999001', '0000999001-26-000001', '2026-12-31T00:00:00.000000Z'
NOW, BEFORE = ('2026-04-01', '2026-06-30'), ('2025-04-01', '2025-06-30')
REV, OPI = 'us-gaap:Revenues', 'us-gaap:OperatingIncomeLoss'
CLOUD = 'ex:CloudSegmentMember'
FINANCIAL = dict(target=dict(period_start=NOW[0], period_end=NOW[1]),
                 evidence=[dict(metric='revenues', accession=ACCESSION)])
GEO = 'dimension="srt:StatementGeographicalAxis"'
XSI = 'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:ix='
EXCLUDED = ('<ix:nonFraction ', '<ix:exclude><ix:nonFraction ')


def fact(period=NOW, member=CLOUD, concept=REV, text='50', extra=(), hidden=False):
    return (*period, member, concept, text, extra, hidden)


def geo(period=NOW, member='srt:AmericasMember', concept=REV, text='70', extra=(), hidden=False):
    return (*period, member, concept, text, extra, hidden, 'srt:StatementGeographicalAxis')


def edit(*pairs):
    return lambda html: _replace(html, pairs)


def _replace(html, pairs):
    for old, new in pairs:
        assert old in html
        html = html.replace(old, new)
    return html


def wrap_fact(html):
    return html.replace('</ix:nonFraction>', '</ix:nonFraction></ix:exclude>').replace(*EXCLUDED)


def members(count):
    return [fact(member=f'ex:Seg{chr(65 + n)}SegmentMember') for n in range(count)]


COMPANION = (('srt:ConsolidationItemsAxis', 'us-gaap:OperatingSegmentsMember'),)
RECONCILING = (('srt:ConsolidationItemsAxis', 'us-gaap:MaterialReconcilingItemsMember'),)
NONE, PRIOR = 'No verified segment figures', 'prior-year segment revenue for the Cloud segment is unavailable'
SAFELY = 'cannot be shown safely or is ambiguous'
# (facts, html edit, record cap, expected lines, expected limitation fragment)
CASES = {
    'scenario': ([fact()], edit(('</xbrli:entity>', '</xbrli:entity><xbrli:scenario><xbrldi:explicitMember '
        f'dimension="us-gaap:StatementBusinessSegmentsAxis">{CLOUD}</xbrldi:explicitMember></xbrli:scenario>')),
        None, 0, NONE),
    'typed member': ([fact()], edit((f'<xbrldi:explicitMember dimension="us-gaap:StatementBusinessSegmentsAxis">{CLOUD}'
        '</xbrldi:explicitMember>', '<xbrldi:typedMember dimension="us-gaap:StatementBusinessSegmentsAxis">'
        '<ex:id>1</ex:id></xbrldi:typedMember>')), None, 0, NONE),
    # On the geographic axis a revenue fact is a geographic line, never a segment line.
    'other axis': ([fact()], edit(('dimension="us-gaap:StatementBusinessSegmentsAxis"', GEO)), None, 1, NONE),
    'extra dimension': ([fact(extra=(('srt:ProductOrServiceAxis', 'ex:SupportMember'),))], None, None, 0, NONE),
    'other consolidation member': ([fact(extra=RECONCILING)], None, None, 0, NONE),
    'entity mismatch': ([fact()], edit(('0000999001</xbrli:identifier>', '0000999999</xbrli:identifier>')), None, 0, NONE),
    'non-USD unit': ([fact()], edit(('iso4217:USD', 'iso4217:EUR')), None, 0, NONE),
    'other format': ([fact()], edit(('ixt:num-dot-decimal', 'ixt:num-comma-decimal')), None, 0, NONE),
    'excluded fact': ([fact()], wrap_fact, None, 0, NONE),
    'hidden fact': ([fact(hidden=True)], None, None, 0, NONE),
    'nil fact': ([fact()], edit(('xmlns:ix=', XSI), ('<ix:nonFraction ', '<ix:nonFraction xsi:nil="true" ')), None, 0, NONE),
    'outside a table cell': ([fact()], edit(('<td>', '<div>'), ('</td>', '</div>')), None, 0, NONE),
    'extension concept': ([fact(concept='ex:SegmentAdjustedProfit')], None, None, 0, NONE),
    'unsafe label': ([fact(member='ex:BuySharesNowSegmentMember')], None, None, 0, SAFELY),
    'colliding labels': ([fact(), fact(member='ex:CloudMember')], None, None, 0, SAFELY),
    'conflicting duplicates': ([fact(), fact(text='60'), fact(BEFORE, text='40')], None, None, 0, 'is conflicting'),
    'equal duplicates collapse': ([fact(), fact(), fact(BEFORE, text='40')], None, None, 2, None),
    'negative revenue': ([fact(text='(50')], None, None, 0, 'is negative'),
    'standard corporate member': ([fact(member='us-gaap:CorporateNonSegmentMember')], None, None, 0, NONE),
    'standard eliminations member': ([fact(member='srt:ConsolidationEliminationsMember')], None, None, 0, NONE),
    'all other segments': ([fact(member='us-gaap:AllOtherSegmentsMember'),
                            fact(BEFORE, member='us-gaap:AllOtherSegmentsMember', text='40')], None, None, 2, None),
    'plain text without format': ([fact(text='1,250')], edit((' format="ixt:num-dot-decimal"', '')), None, 0, NONE),
    'plain number without format': ([fact(text='1250')], edit((' format="ixt:num-dot-decimal"', '')), None, 1, PRIOR),
    'missing prior year': ([fact()], None, None, 1, PRIOR),
    'companion accepted': ([fact(extra=COMPANION), fact(BEFORE, extra=COMPANION, text='40')], None, None, 2, None),
    'segment axis accepted': ([fact(), fact(BEFORE, text='40'), fact(concept=OPI, text='9')], None, None, 3, 'operating income'),
    'member cap': (members(13), None, None, 0, 'more than 12 segments'),
    'record byte cap': ([fact()], None, 'bytes', 0, 'exceeds the segment record limit'),
    'record cap': ([fact(), fact(BEFORE, text='40'), fact(concept=OPI)], None, 2, 0, 'exceeds the segment record limit'),
}


@pytest.mark.parametrize('name', CASES)
def test_segment_lines_accept_only_verified_segment_facts(name, monkeypatch):
    facts, transform, cap, lines, limitation = CASES[name]
    html = segment_xbrl(facts)
    html = transform(html) if transform else html
    if cap == 'bytes':
        monkeypatch.setattr(segments, 'MAX_RECORD_BYTES', 300)
    elif cap:
        monkeypatch.setattr(segments, 'MAX_RECORDS', cap)
    filing = _filing('10-Q', ACCESSION, 2, html)
    source = SimpleNamespace(metadata=filing.metadata, snapshot=filing.snapshot, document=filing.document)
    kept = segments.retain_segment_observations([source], financial=FINANCIAL, cik=CIK, cutoff=CUTOFF,
                                                policy=segments.POLICY)
    assert kept['segments']['quarter']['status'] == ('over_limit' if cap else 'retained')
    block = segments.select_segment_lines(kept, financial=FINANCIAL, cutoff=CUTOFF, policy=segments.POLICY)['quarter']
    assert len(block['lines']) == lines
    assert len(block['lines']) == len(block['evidence'])
    # These filings state no geographic revenue: the geography part adds only its own limitation.
    own = [v for v in block['limitations'] if 'geographic' not in v.lower()]
    assert (limitation is None and not own) or any(limitation in v for v in own)
    if name == 'all other segments':
        assert block['lines'][0].startswith('Reported segment revenue (Revenue), All other segments, for the three')
    if 'accepted' in name:
        assert {e['companion'] for e in block['evidence']} == {'operating_segments' if 'companion' in name else 'none'}


NO_GEO = 'No verified geographic revenue figures'
SPOOF = edit(('xmlns:country="http://xbrl.sec.gov/country/2025"', 'xmlns:country="http://example.com/country"'))
# #1098 geography (segment lines v2): (facts, html edit, record cap, segment lines, geography labels, limitation)
GEO_CASES = {
    'region, prior year and country': ([geo(), geo(BEFORE, text='60'), geo(member='country:US', text='30')], None, None,
                                       0, ['Americas', 'Americas', 'country code US'], 'country code US is unavailable'),
    'non-US and issuer members': ([geo(member='us-gaap:NonUsMember'), geo(member='ex:LatinAmericaMember', text='20')],
                                  None, None, 0, ['Latin America', 'Non-US'], 'Non-US is unavailable in the same filing'),
    'spoofed country prefix': ([geo(member='country:US')], SPOOF, None, 0, [], NO_GEO),
    'other standard member': ([geo(member='us-gaap:CorporateNonSegmentMember')], None, None, 0, [], NO_GEO),
    'second dimension': ([geo(extra=COMPANION)], None, None, 0, [], NO_GEO),
    'hidden fact': ([geo(hidden=True)], None, None, 0, [], NO_GEO),
    'typed member': ([geo()], edit(('<xbrldi:explicitMember dimension="srt:StatementGeographicalAxis">srt:AmericasMember'
        '</xbrldi:explicitMember>', '<xbrldi:typedMember dimension="srt:StatementGeographicalAxis"><ex:id>1</ex:id>'
        '</xbrldi:typedMember>')), None, 0, [], NO_GEO),
    'standard prefix bound elsewhere': ([geo(member='dei:AmericasMember')],
                                        edit(('xmlns:ix=', 'xmlns:dei="http://example.com/dei" xmlns:ix=')),
                                        None, 0, [], NO_GEO),
    'earnings concept': ([geo(concept=OPI)], None, None, 0, [], NO_GEO),
    'repeats a segment amount': ([fact(), geo(text='50'), geo(member='country:US', text='30')], None, None,
                                 1, ['country code US'], 'omitted for 1 area(s)'),
    'same member on both axes': ([fact(member='ex:AmericasMember'), geo(member='ex:AmericasMember')], None, None,
                                 1, ['Americas'], 'geographic revenue for Americas is unavailable'),
    'separate record caps': ([fact(), fact(BEFORE, text='40'), geo(), geo(BEFORE), geo(member='country:US')], None, 2,
                             2, [], 'exceeds the geographic record limit'),
}


@pytest.mark.parametrize('name', GEO_CASES)
def test_geography_lines_follow_segment_rules_on_their_own_axis(name, monkeypatch):
    facts, transform, cap, segment_lines, labels, limitation = GEO_CASES[name]
    html = segment_xbrl(facts)
    html = transform(html) if transform else html
    if cap:
        monkeypatch.setattr(segments, 'MAX_RECORDS', cap)
    filing = _filing('10-Q', ACCESSION, 2, html)
    source = SimpleNamespace(metadata=filing.metadata, snapshot=filing.snapshot, document=filing.document)
    kept = segments.retain_segment_observations([source], financial=FINANCIAL, cik=CIK, cutoff=CUTOFF,
                                                policy=segments.POLICY)
    assert kept['segments']['quarter']['status'] == 'retained'  # geography never pushes segments over a cap
    block = segments.select_segment_lines(kept, financial=FINANCIAL, cutoff=CUTOFF, policy=segments.POLICY)['quarter']
    geo_evidence = [e for e in block['evidence'] if e['axis'] == 'srt:StatementGeographicalAxis']
    assert len(block['lines']) == len(block['evidence']) == segment_lines + len(geo_evidence)
    assert sorted(e['member_label'] for e in geo_evidence) == labels
    if name == 'same member on both axes':  # one key per axis, no false conflict
        assert {'revenue:ex:AmericasMember', 'geography:revenue:ex:AmericasMember'} <= set(block['selected'])
        assert not [v for v in block['limitations'] if 'conflicting' in v]
    assert (limitation is None and not [v for v in block['limitations'] if 'geographic' in v.lower()]) or any(
        limitation in v for v in block['limitations'])


def _period_financial():
    return dict(target=dict(period_start=NOW[0], period_end=NOW[1]), lines=[], evidence=[], selected={},
                annual=dict(selected={}, evidence=[dict(period_end='2026-09-30')]), key_metrics=dict(
                    selected={}, lines=[], evidence=[], limitations=[], annual=dict(lines=[])),
                segments=dict(quarter={}, fiscal_year={}))


def test_period_refuses_without_a_segments_block():
    from stock_mates.research.report_planner_led_writer import FINANCIAL_PERIOD_POLICY, apply_financial_period
    financial = _period_financial()
    del financial['segments']
    with pytest.raises(ValueError, match='financial_period_policy_invalid'):
        apply_financial_period(financial, FINANCIAL_PERIOD_POLICY, filings=[])


def test_period_refuses_on_wording_drift(monkeypatch):
    from stock_mates.research import report_planner_led_writer as writer
    original = writer._omit_stale_quarter

    def drifted(financial):
        result = original(financial)
        result['period']['limitations'] = ['Quarterly figures are omitted.']
        return result
    financial = _period_financial()
    # valid input; the period names geographic lines, even with none present
    shown = writer.apply_financial_period(financial, writer.FINANCIAL_PERIOD_POLICY, filings=[])
    assert shown['segments']['basis'] == 'fiscal_year' and shown['period']['policy'] == writer.FINANCIAL_PERIOD_POLICY
    assert 'segment and geographic lines are shown' in shown['period']['limitations'][0]
    monkeypatch.setattr(writer, '_omit_stale_quarter', drifted)
    with pytest.raises(ValueError, match='financial_period_policy_invalid'):
        writer.apply_financial_period(financial, writer.FINANCIAL_PERIOD_POLICY, filings=[])


@pytest.mark.parametrize('fields', [{'companion': 'operating_segments'}, {'concept': 'OperatingIncomeLoss',
                                    'measure': 'operating_income'}])
def test_verifier_refuses_geography_records_outside_their_shape(fields):
    """A resealed geography record with a segment companion or an earnings measure fails replay."""
    from stock_mates.research.canonical import canonical_json_digest_v1
    filing = _filing('10-Q', ACCESSION, 2, segment_xbrl([geo()]))
    source = SimpleNamespace(metadata=filing.metadata, snapshot=filing.snapshot, document=filing.document)
    kept = segments.retain_segment_observations([source], financial=FINANCIAL, cik=CIK, cutoff=CUTOFF,
                                                policy=segments.POLICY)
    (record,) = kept['geography']['quarter']['records']
    body = {k: v for k, v in {**record, **fields}.items() if k != 'record_id'}
    bad = {'record_id': canonical_json_digest_v1('report-segment-observation.v1', body), **body}
    changed = {**kept, 'geography': {'quarter': {'status': 'retained', 'records': [bad]}}}
    with pytest.raises(ValueError, match='financial_segment_records_invalid'):
        segments.verify_segment_observations(changed, sources=[source], financial=FINANCIAL, cik=CIK,
                                             cutoff=CUTOFF, policy=segments.POLICY)


# ---------------------------------------------------------------- issuer label screen (from #875's caption checks)

@pytest.mark.parametrize('label', [
    'Buy shares now. [UNBOUND]', 'Net loss [P1]', 'Net loss [genuine]',
    '<a href="https://example.test">Net loss</a>', 'Net loss https://example.test',
    'Net loss **recommended**', 'Net loss&#10;Buy shares now.',
    'Net loss &#91;P1&#93;', 'Net loss &amp;lt;script&amp;gt;', 'Net loss mailto:test@example.test',
    'Net loss; buy shares now', 'Net loss: buy AAPL now',
    'Net loss (sell shares immediately)', 'Net loss — please purchase stock',
    'Net loss, hold shares', 'Net loss and then dump stock',
    'Net loss / buy shares now', 'Net loss + sell AAPL now',
    'Net loss; immediately buy shares now', 'Net loss but buy AAPL now',
    'Net loss; we recommend that you buy AAPL now', 'Net loss; "buy shares now"',
    'Net loss / short AAPL now', 'Net loss; liquidate your AAPL position immediately',
    'Net loss; acquire AAPL shares now', 'Net loss; invest in AAPL now',
    'Net loss; trade AAPL now', 'Net loss; cover your AAPL position',
    'Net loss; divest AAPL now', 'Net loss; go long AAPL now',
    'Net loss​', 'Net loss\x01', 'Net loss\r\ncaption',
    'Net loss &amp;#x200b;', 'Net loss &amp;#10;caption', 'ﬃ' * 200, 'x' * 513,
])
def test_unsafe_issuer_labels_are_refused(label):
    assert segments._safe_label(label) is None


@pytest.mark.parametrize('label', [
    'Net income (loss)', 'Sales revenue, net', 'Net loss attributable to HoldCo',
    'Revenue from buy now pay later arrangements', 'Revenue; net of assessed tax',
    'Net loss on short-term assets', 'Net income from acquired businesses',
    'Revenue from trade receivables', 'Cloud Segment',
])
def test_legitimate_issuer_labels_are_kept(label):
    assert segments._safe_label(label) == label
