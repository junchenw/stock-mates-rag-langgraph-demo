"""Default planner replies for test clients (#1290, #1292): research (one question, no picks) and structure."""
import json

PLAN_SCHEMA_NAME = 'stock_mates_report_plan_v2'
DEFAULT_PLAN_REPLY = json.dumps({'questions': [
    {'text': 'Which customer contracts matter most?', 'terms': ['customer contracts']}], 'text_picks': [],
    'metric_picks': []})


def _plan_schema(controls):
    spec = (controls.response_format or {}).get('json_schema', {})
    return spec.get('schema', {}).get('properties', {}) if spec.get('name') == PLAN_SCHEMA_NAME else {}


def is_plan_call(controls):
    """The research stage's call."""
    return 'questions' in _plan_schema(controls)


def is_structure_call(controls):
    """The structure stage's call."""
    return 'sections' in _plan_schema(controls)


def plan_reply(questions=None, text_picks=(), metric_picks=()):
    """A research reply: ``questions`` are question texts or full question dicts."""
    if questions is None:
        questions = ['Explain products and customer markets']
    return json.dumps({'questions': [q if isinstance(q, dict) else {'text': q, 'terms': ['products']}
                                     for q in questions],
                       'text_picks': list(text_picks), 'metric_picks': list(metric_picks)})


def plan_record(*questions, request=None, company_context=None, configuration=None):
    """A plan record from the real planner over an empty inventory, for tests that need topics."""
    from stock_mates.research import report_planner
    from tests.model_selection import pool_configuration
    from tests.test_report_planner_led import request as default_request
    inventory = {'policy': 'report-filing-inventory.v2', 'filings': []}
    text = plan_reply(list(questions) or None)
    return report_planner.plan('research', {
        'request': request or default_request(), 'company_context': company_context, 'inventory': inventory,
        'view': report_planner.inventory_view(inventory, budget_bytes=1 << 20),
        'configuration': configuration or pool_configuration(), 'reply': lambda _m, _c, _o: text})


def context_for(plan, package, *, company_context=None, printed=()):
    """The research context of a plan record over an empty inventory and a package (#1292)."""
    from stock_mates.research import report_planner
    view = report_planner.inventory_view({'policy': 'report-filing-inventory.v2', 'filings': []}, budget_bytes=1 << 20)
    return report_planner.research_context(plan, view, package, company_context, list(printed), need_ids={})


def as_context(value, package):
    """A research context for the writer: ``value`` itself when it is one, the context of plan record ``value``, or
    for a bare ``{'topics': [...]}`` one question need per topic."""
    if 'needs' in value:
        return value
    if 'code_needs' in value:
        return context_for(value, package)
    return {'company': None, 'needs': [{'id': t['id'], 'kind': 'question', 'text': t.get('objective', 'Topic')}
                                       for t in value['topics']], 'evidence': {}, 'gaps': [], 'printed': []}
