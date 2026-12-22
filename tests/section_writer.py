"""Section-writer test helpers (#1349): the product sends and parses only the section writer (report_section_writer_v1),
so tests of the writer's claim checks reply in its shape over a one-row plan (rows P1, need T1)."""
import json

V2 = 'report-section-writer.adaptive.v2'
STATUS = 'report-status-freshness.v1'
NUMERIC = 'numeric-claim-policy.v11'


def plan():
    """Three sections over P1 and T1, with the adaptive v2 core ids."""
    return {'sections': [dict(id=name, title=title, main_question='How does the business operate?', priority='high',
                              needs=['T1'], rows=['P1'], expected_depth='brief', core=list(core),
                              questions=[dict(id=name + '-q', question='How does the business operate?')])
                         for (name, title), core in zip(
                             [('economics', 'Business economics'), ('drivers', 'Company drivers'),
                              ('risks', 'Material risks')], [('summary', 'economics'), ('drivers',), ('risks',)])]}


def output(text='Customer concentration was 38%. [P1]', *, limitations=()):
    """One section claim citing P1 for need T1, every plan question resolved as a gap."""
    return json.dumps({'claims': [{'section': 'economics', 'kind': 'fact', 'temporal': 'current_status', 'text': text,
                                   'citation_ids': ['P1'], 'topic_ids': ['T1']}],
                       'limitations': list(limitations),
                       'resolutions': [{'section_id': s['id'], 'question_id': s['questions'][0]['id'], 'status': 'gap'}
                                       for s in plan()['sections']]})


def variant():
    """The writer variant and its plan, for a call that already names the status and numeric policies."""
    return {'writer_variant': V2, 'report_plan': plan()}


def section(**overrides):
    """The section keywords of a writer request or parse."""
    return {'writer_variant': V2, 'report_plan': plan(), 'status_policy': STATUS, 'numeric_policy': NUMERIC,
            **overrides}


def parse(text, **arguments):
    """``parse_pool_writer`` over the section shape."""
    from stock_mates.research.report_pool_direct_writer import parse_pool_writer
    return parse_pool_writer(text, **section(**{k: v for k, v in arguments.items() if k in (
        'writer_variant', 'report_plan', 'status_policy', 'numeric_policy')}),
        **{k: v for k, v in arguments.items() if k not in (
            'writer_variant', 'report_plan', 'status_policy', 'numeric_policy')})
