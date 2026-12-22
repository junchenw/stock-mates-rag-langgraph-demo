"""The report reliability rules behind one switch (owner D2): planner v8 trims a structure repair's length overruns
(R1; v7, the near-miss trim it replaced, still replays) and writer section-tag rule v2 re-tags a claim filed under a
question ID's stem (R2). Both are recorded in the receipt and replayed from it; off, every run is exactly v6 and v1. Reply shapes follow the stored failing replies
(a repair over a title or question limit, by a few characters or by the first reply's unchanged overrun; claims filed under a question ID minus its prefix),
with no company text."""
import copy
import json

import pytest

from stock_mates.research import report_planner as rp
from stock_mates.research.report_pool_direct_writer import SECTION_TAG_POLICY_V2, retag_sections
from tests.test_report_planner import _Replies, _structure, _structured, _wire


def _over(title=None, question=None):
    """A structure reply whose second section's title or first question runs over its limit by the given text."""
    value = json.loads(_wire())
    if title is not None:
        value['sections'][1]['title'] = title
    if question is not None:
        value['sections'][1]['questions'][0]['question'] = question
    return json.dumps(value)


TITLE_50 = 'How the company sells to customers in each region x'  # 51 characters: 3 over 48
assert len(TITLE_50) == 51
QUESTION_114 = ('How did the company describe demand for its main product lines and the pricing it set across '
                'its regions now overall')  # 4 over 112
assert len(QUESTION_114) == 116


def _structure_at(policy, replies, **kwargs):
    from tests.test_report_section_plan import AS_OF
    context, package = _structured()
    return rp.plan('structure', {'context': context, 'package': package, 'as_of': AS_OF, 'period_month': 'June',
                                 'period_noun': 'quarter', 'configuration': __import__(
                                     'tests.test_report_planner', fromlist=['_configured'])._configured(),
                                 'reply': replies, 'policy': policy, **kwargs})


def _structure_v7(replies, **kwargs):
    return _structure_at(rp.STRUCTURE_POLICY_V7, replies, **kwargs)


def _structure_v8(replies, **kwargs):
    return _structure_at(rp.STRUCTURE_POLICY_V8, replies, **kwargs)


# ---------------------------------------------------------------- R1: planner v7 (bounded, replays) and v8 (#1602)

def test_v6_still_fails_a_repair_one_word_over_its_limit():
    with pytest.raises(rp.StructurePlanFailed) as failure:
        _structure(_Replies(_over(title=TITLE_50), _over(title=TITLE_50)))
    assert failure.value.detail['repair'] == 'identical'


@pytest.mark.parametrize('field,text,path', [
    ('title', TITLE_50, 'sections[1].title'),
    ('question', QUESTION_114, 'sections[1].questions[0].question')])
def test_v7_cuts_a_near_miss_at_its_last_word_boundary_and_records_the_path(field, text, path):
    record = _structure_v7(_Replies(_over(**{field: text}), _over(**{field: text})))
    section = record['plan']['sections'][1]
    kept = section['title'] if field == 'title' else section['questions'][0]['question']
    limit = 48 if field == 'title' else 112
    assert len(kept) <= limit and text.startswith(kept) and text[len(kept)] == ' ' and not kept.endswith(' ')
    assert section['main_question'] == section['questions'][0]['question']
    assert record['policy'] == rp.STRUCTURE_POLICY_V7 and record['repair'] == 'trimmed'
    assert record['trimmed'] == [path] and len(record['rejected']) == 2
    from stock_mates.research.canonical import canonical_json_digest_v1
    assert record['plan_digest'] == canonical_json_digest_v1(rp.STRUCTURE_POLICY_V7, {
        k: v for k, v in record.items() if k != 'plan_digest'})


def test_v7_trims_nothing_when_the_first_reply_or_the_repair_passes():
    record = _structure_v7(_Replies(_wire()))
    assert record['repair'] == 'not_needed' and record['trimmed'] == [] and record['policy'] == rp.STRUCTURE_POLICY_V7
    record = _structure_v7(_Replies(_over(title=TITLE_50), _wire()))
    assert record['repair'] == 'repaired' and record['trimmed'] == []
    # The first reply is never trimmed: it gets the ordinary repair call.
    replies = _Replies(_over(title=TITLE_50), _wire())
    _structure_v7(replies)
    assert len(replies.calls) == 2


@pytest.mark.parametrize('policy', ['v7', 'v8'])
@pytest.mark.parametrize('second', [
    _over(title='Howthecompanysellstocustomersineachregionandmoreso'),  # one word: no boundary
    json.dumps({**json.loads(_over(title=TITLE_50)), 'extra': 1}),  # another reason beside the overrun
])
def test_v7_and_v8_fail_closed_on_any_other_shape(policy, second):
    with pytest.raises(rp.StructurePlanFailed) as failure:
        _structure_at({'v7': rp.STRUCTURE_POLICY_V7, 'v8': rp.STRUCTURE_POLICY_V8}[policy],
                      _Replies(_over(title=TITLE_50), second))
    assert failure.value.detail['repair'] == 'still_invalid'


@pytest.mark.parametrize('second', [
    _over(title='How the company sells to customers in each region abcdefgh'),  # 10 over
    _over(title='Results for the quarter ended in June and its three main lines'),  # 14 over
])
def test_v7_still_refuses_an_overrun_past_its_8_character_bound(second):
    """v7 stays the bounded near-miss trim, so every v7 record replays under the rule that built it."""
    with pytest.raises(rp.StructurePlanFailed) as failure:
        _structure_v7(_Replies(_over(title=TITLE_50), second))
    assert failure.value.detail['repair'] == 'still_invalid'


def _long_question(over):
    """A synthetic question ``over`` characters past the 112 limit, with word boundaries throughout."""
    words = ('How did the company describe the funding of its main business lines and the sources it relies on '
             'for liquidity across each of its segments and regions over the period')
    assert len(words) >= 112 + over
    return words[:112 + over].rstrip()


def _overs(*overs):
    """The fixture reply with section i's first question ``overs[i]`` characters over its limit (0: unchanged)."""
    value = json.loads(_wire())
    for section, over in zip(value['sections'], overs, strict=True):
        if over:
            section['questions'][0]['question'] = _long_question(over)
            assert len(section['questions'][0]['question']) == 112 + over
    return json.dumps(value)


def test_v7_refuses_and_v8_trims_a_repair_that_returns_one_overrun_unchanged_9_over():
    """#1602, the DEV-21 refresh shape: the first reply runs three questions over (8, 8, 9); the repair fixes two and
    returns the third unchanged. The overrun a repair leaves is the first reply's, not a near miss."""
    with pytest.raises(rp.StructurePlanFailed) as failure:
        _structure_v7(_Replies(_overs(8, 8, 9), _overs(0, 0, 9)))
    assert failure.value.detail['repair'] == 'still_invalid'
    record = _structure_v8(_Replies(_overs(8, 8, 9), _overs(0, 0, 9)))
    assert record['policy'] == rp.STRUCTURE_POLICY_V8
    assert record['repair'] == 'trimmed' and record['trimmed'] == ['sections[2].questions[0].question']
    assert [r['reasons'] for r in record['rejected']] == [
        [f'sections[{i}].questions[0].question:string_too_long' for i in range(3)],
        ['sections[2].questions[0].question:string_too_long']]
    kept = next(s for s in record['plan']['sections'] if s['id'] == 'risks')['questions'][0]['question']
    assert len(kept) <= 112 and _long_question(9).startswith(kept) and _long_question(9)[len(kept)] == ' '


@pytest.mark.parametrize('field,text', [
    ('title', 'How the company sells to its customers by region everywhere'),  # 11 over, 11 of 59 cut: within the floor
    ('question', _long_question(17)),  # the largest first-reply overrun in the stored journals
    ('question', _long_question(30)),  # 32 of 142 characters cut: within the floor
])
def test_v8_trims_an_overrun_of_any_size_at_its_last_word_boundary(field, text):
    record = _structure_v8(_Replies(_over(**{field: text}), _over(**{field: text})))
    section = record['plan']['sections'][1]
    kept = section['title'] if field == 'title' else section['questions'][0]['question']
    assert len(kept) <= (48 if field == 'title' else 112) and text.startswith(kept) and text[len(kept)] == ' '
    assert record['repair'] == 'trimmed' and len(record['trimmed']) == 1


def test_v8_keeps_a_cut_question_s_question_mark():
    """A question that ended in "?" is cut one character short of its limit, at a word boundary, and keeps its "?"."""
    question = _long_question(9)[:-1].rstrip() + '?'
    assert len(question) > 112
    record = _structure_v8(_Replies(_over(question=question), _over(question=question)))
    kept = record['plan']['sections'][1]['questions'][0]['question']
    assert len(kept) <= 112 and kept.endswith('?') and not kept.endswith(' ?')
    assert question.startswith(kept[:-1]) and question[len(kept) - 1] == ' '
    assert record['repair'] == 'trimmed' and record['trimmed'] == ['sections[1].questions[0].question']
    # A question without one gets none, and v7 never adds one.
    plain = _structure_v8(_Replies(_over(question=QUESTION_114), _over(question=QUESTION_114)))
    assert not plain['plan']['sections'][1]['questions'][0]['question'].endswith('?')
    near = _long_question(4)[:-1].rstrip() + '?'
    assert 112 < len(near) <= 120
    old = _structure_v7(_Replies(_over(question=near), _over(question=near)))
    assert not old['plan']['sections'][1]['questions'][0]['question'].endswith('?')


def test_v8_puts_back_one_question_mark_when_the_cut_ends_on_an_earlier_one():
    """The word cut lands just after an earlier "?": the kept question ends in one "?", never "??"."""
    first = 'How did the company describe demand for its main product lines across each of its regions?'
    question = first + ' ' + 'y' * 25 + '?'
    assert len(first) == 90 and len(question) == 117
    cut = rp.trim_overruns(_over(question=question), rp.STRUCTURE_POLICY_V8)
    assert json.loads(cut[0])['sections'][1]['questions'][0]['question'] == first


@pytest.mark.parametrize('title', [
    'How the company sells to customers in each region abcdefgh',  # 10 over: 16 of 58 characters (28%) would go
    'Results for the quarter ended in June and its three main lines',  # 14 over: 17 of 62 (27%)
])
def test_v8_refuses_a_title_cut_that_removes_more_than_a_quarter(title):
    """The floor holds for section titles too (owner, 20 Dec): the report fails as before instead of keeping a stub."""
    with pytest.raises(rp.StructurePlanFailed) as failure:
        _structure_v8(_Replies(_over(title=title), _over(title=title)))
    assert failure.value.detail['repair'] == 'identical'
    assert rp.trim_overruns(_over(title=title), rp.STRUCTURE_POLICY_V8) is None


def test_v8_title_floor_is_a_strict_quarter():
    """Exactly a quarter removed still trims; one character more does not."""
    exact = 'Sales by each region and each line and the trend wxyzabcdefghijk'  # 64 characters, cut to 48: 16 = 25%
    assert len(exact) == 64 and exact.rfind(' ') == 48
    assert rp.trim_overruns(_over(title=exact), rp.STRUCTURE_POLICY_V8) is not None
    over = exact + 'l'  # 65 characters, 17 cut: 26%
    assert rp.trim_overruns(_over(title=over), rp.STRUCTURE_POLICY_V8) is None
    # v7 is unchanged: it never applies the floor (its bound refuses these first).
    assert rp.trim_overruns(_over(title=TITLE_50), rp.STRUCTURE_POLICY_V7) is not None


def test_v8_refuses_a_question_mark_cut_past_a_quarter():
    question = _long_question(40)[:-1].rstrip() + '?'
    assert rp.trim_overruns(_over(question=question), rp.STRUCTURE_POLICY_V8) is None


def test_v8_refuses_a_cut_that_removes_more_than_a_quarter_of_a_question():
    """The floor: 42 of 152 characters (28%) would go, so the report fails as before instead of keeping a stub."""
    question = _long_question(40)
    assert len(question) == 152
    with pytest.raises(rp.StructurePlanFailed) as failure:
        _structure_v8(_Replies(_over(question=question), _over(question=question)))
    assert failure.value.detail['repair'] == 'identical'
    assert rp.trim_overruns(_over(question=question), rp.STRUCTURE_POLICY_V8) is None
    assert rp.trim_overruns(_over(question=_long_question(30)), rp.STRUCTURE_POLICY_V8) is not None
    assert rp.TRIM_SHARE_V8 == 0.25


@pytest.mark.parametrize('policy', ['v7', 'v8'])
def test_v7_and_v8_validate_the_trimmed_reply_whole_again(policy):
    """A cut that still fails a later check (a digit left in the kept words) fails closed."""
    title = 'Sales in 3 regions and how each of them grew in the x'
    assert 48 < len(title) <= 56
    with pytest.raises(rp.StructurePlanFailed):
        _structure_at({'v7': rp.STRUCTURE_POLICY_V7, 'v8': rp.STRUCTURE_POLICY_V8}[policy],
                      _Replies(_over(title=title), _over(title=title)))


def test_an_unknown_planner_policy_is_refused():
    with pytest.raises(ValueError, match='^report_planner_policy_invalid$'):
        _structure_at('report-planner.v9', _Replies(_wire()))


# ---------------------------------------------------------------- R2: writer section-tag rule v2

def _plan():
    return {'sections': [
        {'id': 'economics', 'questions': [{'id': 'q-model'}]},
        {'id': 'drivers', 'questions': [{'id': 'growth-q'}, {'id': 'q-pricing'}]},
        {'id': 'risks', 'questions': [{'id': 'q-supply'}, {'id': 'supply-q'}]}]}


def _draft(*sections):
    return json.dumps({'claims': [{'section': s, 'text': 't'} for s in sections], 'limitations': [],
                       'resolutions': []})


def test_v1_leaves_every_draft_unchanged():
    text = _draft('model')
    assert retag_sections(text, _plan(), None) == (text, [])


def test_v2_retags_a_unique_prefix_or_suffix_stem_to_its_section():
    text, retags = retag_sections(_draft('economics', 'model', 'growth', 'pricing'), _plan(), SECTION_TAG_POLICY_V2)
    assert [c['section'] for c in json.loads(text)['claims']] == ['economics', 'economics', 'drivers', 'drivers']
    assert retags == [{'claim': 2, 'from': 'model', 'to': 'economics'},
                      {'claim': 3, 'from': 'growth', 'to': 'drivers'},
                      {'claim': 4, 'from': 'pricing', 'to': 'drivers'}]


@pytest.mark.parametrize('section', ['supply', 'q-model', 'growth-q', 'outlook', 'q-', ''])
def test_v2_leaves_an_ambiguous_stem_a_full_question_id_or_an_unmatched_id_for_the_check(section):
    text = _draft(section)
    assert retag_sections(text, _plan(), SECTION_TAG_POLICY_V2) == (text, [])


def test_v2_returns_a_malformed_reply_unchanged_and_refuses_an_unknown_policy():
    for text in ('not json', '[]', '{"claims": 3}'):
        assert retag_sections(text, _plan(), SECTION_TAG_POLICY_V2) == (text, [])
    with pytest.raises(ValueError, match='^writer_section_tag_policy_invalid$'):
        retag_sections(_draft('model'), _plan(), 'report-writer-section-tags.v3')


# ---------------------------------------------------------------- a whole run under the switch, and its replay

def _stem_plan():
    from tests.test_report_adaptive_sections import adaptive_plan
    value = adaptive_plan(wire=True)
    value['sections'][1]['questions'][0]['id'] = 'q-growth'
    return value


def _stem_output():
    from tests.test_report_section_plan import candidate_output
    value = candidate_output()
    value['claims'][0]['section'] = 'growth'
    value['resolutions'][1]['question_id'] = 'q-growth'
    return value


def _client(plan):
    from tests.test_report_planner_led_runtime import AdaptiveClient
    return AdaptiveClient(plan=plan, writer_outputs=[_stem_output(), _stem_output()])


def test_switch_off_a_stem_draft_fails_as_today(tmp_path):
    from tests.test_report_planner_led_runtime import run_v2
    from stock_mates.research.report_planner_led_runtime import PlannerLedReportUnavailable
    with pytest.raises(PlannerLedReportUnavailable, match='^writer_schema_invalid$'):
        run_v2(tmp_path, _client(_stem_plan()))


def test_switch_on_a_near_miss_plan_and_a_stem_draft_seal_record_both_rules_and_replay(tmp_path):
    from tests.test_report_planner_led_runtime import run_v2
    from stock_mates.research.report_planner_led_receipt import (
        load_planner_receipt, policy_differences, verify_planner_receipt)
    plan = _stem_plan()
    plan['sections'][2]['title'] = TITLE_50
    receipt, client, directory = run_v2(tmp_path, _client(plan), reliability_rules=True)
    record = receipt.record
    structure = record['plan']['structure']
    assert structure['policy'] == rp.STRUCTURE_POLICY_V8 and structure['repair'] == 'trimmed'
    assert structure['trimmed'] == ['sections[2].title'] and record['plan']['policy'] == rp.POLICY
    assert record['writer_section_tag_policy'] == SECTION_TAG_POLICY_V2
    first, = record['writer_attempts']
    assert first['section_retags'] == [{'claim': 1, 'from': 'growth', 'to': 'drivers'}]
    assert first['validation'] == 'accepted'
    assert verify_planner_receipt(receipt) == receipt
    assert load_planner_receipt(next(directory.glob('*.json'))).record == record
    assert policy_differences(record) == ()


def test_switch_on_a_clean_run_records_v8_and_v2_and_replays(tmp_path):
    from tests.test_report_planner_led_runtime import AdaptiveClient, run_v2
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt
    receipt, _client2, _directory = run_v2(tmp_path, AdaptiveClient(), reliability_rules=True)
    record = receipt.record
    assert record['plan']['structure']['policy'] == rp.STRUCTURE_POLICY_V8
    assert record['plan']['structure']['trimmed'] == [] and record['writer_section_tag_policy'] == SECTION_TAG_POLICY_V2
    assert all('section_retags' not in a for a in record['writer_attempts'])
    assert verify_planner_receipt(receipt) == receipt


@pytest.mark.parametrize('tamper', ['drop_tag_policy', 'unknown_tag_policy', 'drop_retags', 'structure_v6',
                                    'structure_v7', 'structure_unknown', 'trimmed'])
def test_a_tampered_reliability_record_fails_replay(tmp_path, tamper):
    from tests.test_report_planner_led_runtime import run_v2
    from stock_mates.research.report_planner_led_receipt import seal_receipt, verify_planner_receipt
    plan = _stem_plan()
    plan['sections'][2]['title'] = TITLE_50
    receipt, _client2, _directory = run_v2(tmp_path, _client(plan), reliability_rules=True)
    record = copy.deepcopy(receipt.record)
    if tamper == 'drop_tag_policy':
        del record['writer_section_tag_policy']
    elif tamper == 'unknown_tag_policy':
        record['writer_section_tag_policy'] = 'report-writer-section-tags.v3'
    elif tamper == 'drop_retags':
        del record['writer_attempts'][0]['section_retags']
    elif tamper == 'structure_v6':
        record['plan']['structure']['policy'] = rp.POLICY
    elif tamper == 'structure_v7':
        record['plan']['structure']['policy'] = rp.STRUCTURE_POLICY_V7
    elif tamper == 'structure_unknown':
        record['plan']['structure']['policy'] = 'report-planner.v9'
    else:
        record['plan']['structure']['trimmed'] = []
    # Resealed, so the refusal is the replay, not the seal.
    with pytest.raises(ValueError, match='^planner_receipt_integrity_failed$'):
        verify_planner_receipt(seal_receipt(record))


def test_the_runner_refuses_a_non_boolean_switch(tmp_path):
    from tests.test_report_planner_led_runtime import run_v2
    with pytest.raises(ValueError, match='^report_reliability_rules_invalid$'):
        run_v2(tmp_path, reliability_rules='yes')


def test_the_setting_is_on_by_default(monkeypatch):
    from stock_mates.config import Settings
    monkeypatch.delenv('STOCK_MATES_REPORT_RELIABILITY_RULES', raising=False)
    assert Settings(_env_file=None).report_reliability_rules is True
    monkeypatch.setenv('STOCK_MATES_REPORT_RELIABILITY_RULES', 'false')
    assert Settings(_env_file=None).report_reliability_rules is False
