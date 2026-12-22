"""Structure-plan text budgets count characters exactly as the strict wire schema does (#992, #1292)."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from tests.test_report_pool_direct import direct

# Dashes, curly quotes, zero-width space and joiner, CJK, non-BMP and an escaped quote:
# each is one character in the schema and 2 to 4 canonical bytes in the old check.
MIXED = '—“”‘’​‍界\U0001f600"'


def mixed(length):
    return (MIXED * length)[:length]




def bounded_paths(value):
    section = value['sections'][0]
    paths = [('id',), ('title',), ('rows', 0), ('questions', 0, 'id'), ('questions', 0, 'question')]
    return paths + ([('main_question',)] if 'main_question' in section else [])


def schema_at(schema, path):
    """Resolve the emitted wire schema, independently of the pydantic field declarations."""
    def resolve(node):
        return schema['$defs'][node['$ref'].rsplit('/', 1)[1]] if '$ref' in node else node
    node = resolve(schema)['properties']['sections']['items']
    for step in path:
        node = resolve(node)
        node = node['items'] if isinstance(step, int) else node['properties'][step]
    return resolve(node)


def put(value, path, text):
    value = deepcopy(value)
    node = value['sections'][0]
    for step in path[:-1]:
        node = node[step]
    node[path[-1]] = text
    return value


def boundary_text(field, length):
    if 'pattern' in field and field['pattern'].startswith('^P'):
        return 'P' + '1' * (length - 1)
    return 'a' * length if 'pattern' in field else mixed(length)








def maximum_plan(text):
    from tests.test_report_section_plan import maximum_compact_plan
    value = maximum_compact_plan()
    for section in value['sections']:
        section['title'] = text(48)
        section['main_question'] = text(112)
        for question in section['questions']:
            question['question'] = text(112)
        section['core'] = ['competition', 'performance']
    return value


def test_character_budgets_capacity_and_plan_byte_bound():
    from stock_mates.research import report_planner as rp
    from stock_mates.research.canonical import canonical_json_bytes_v1
    _, package = direct()
    sizes = {}
    for name, char in (('ascii', 'x'), ('cjk', '界'), ('worst', '\x01')):
        value = maximum_plan(lambda n: char * n)
        assert rp._Plan.model_validate(value).model_dump(mode='json') == value  # every field within its budget
        sizes[name] = len(canonical_json_bytes_v1(value))
        if sizes[name] > rp.STRUCTURE_BYTES:  # only the whole-plan bound rejects it
            _plan, reasons = rp.check_plan(value, package=package, need_ids=set(rp.NEED_IDS))
            assert 'plan:plan_too_large' in reasons
    assert sizes['ascii'] <= rp.STRUCTURE_BYTES < sizes['cjk'] and sizes['worst'] > sizes['cjk']


def test_structure_receipt_bound_headroom_covers_character_budget_questions():
    from stock_mates.research import report_planner as rp
    from stock_mates.research.canonical import canonical_json_bytes_v1
    # The bound's 24*112 question term assumes bytes; the plan cap bounds rendered question bytes.
    value = maximum_plan(lambda n: 'x' * n)
    for section in value['sections']:
        section['title'] = 'x'
        for question in section['questions']:
            question['question'] = '界' * 112
        section['main_question'] = section['questions'][0]['question']
    while len(canonical_json_bytes_v1(value)) > rp.STRUCTURE_BYTES:
        for section in value['sections']:
            for question in section['questions']:
                question['question'] = question['question'][:-1]
            section['main_question'] = section['questions'][0]['question']
    rp._Plan.model_validate(value)
    questions = sum(len(canonical_json_bytes_v1(q['question'])) for s in value['sections'] for q in s['questions'])
    assert questions > 24 * 112
    # Four rendered copies; the bound's question term plus the receipt forecast's 8 MiB headroom covers them.
    question_term = 4 * 24 * 112
    assert rp.structure_receipt_bound() > question_term and 4 * questions <= question_term + 4 * (
        rp.STRUCTURE_BYTES - 24 * 112) < (question_term + 8 * 1024 * 1024)


def test_no_second_text_budget_validator_remains():
    from stock_mates.research import report_planner as rp
    for model in (rp.StructureQuestion, rp.StructureSection, rp._PlanSection):
        fields = {f for d in model.__pydantic_decorators__.field_validators.values() for f in d.info.fields}
        assert fields <= {'core', 'needs', 'rows'}, model.__name__


def test_the_structure_schema_and_prompt_are_pinned():
    from stock_mates.research import report_planner as rp
    from stock_mates.research.canonical import canonical_json_bytes_v1
    # #1292: one schema document (its structure block) and one prompt family (the shared core and its stage block).
    assert sha256(canonical_json_bytes_v1(rp.PLAN_JSON_SCHEMA['structure'])).hexdigest() == STRUCTURE_SCHEMA
    assert sha256((rp.CORE + rp.STRUCTURE).encode()).hexdigest() == STRUCTURE_PROMPT
# #1314: rows per section 4 -> 6 (schema maxItems and the prompt's "up to six").
# #1318: economics and competition coverage areas (the map schema and the prompt's area and "addresses" sentences).
STRUCTURE_SCHEMA = '81ab609bd32b01bbdb637cdc2dc744f1255521adc2480e6cfb3e7e65db452dfa'
STRUCTURE_PROMPT = 'bd1c8e2af21d2081e96f38941ae2735177fe9d782fd16ba9c58c3dc0134e322a'
