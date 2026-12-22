"""Report evidence for search and Q&A (#1289): the receipt's open checks once per receipt file per process (#1390).

Only the small evidence view is kept, keyed by the receipt file's bytes digest and its source store, the same rule the
receipt module applies to its open checks. A changed file has a new key and is checked again. Each caller gets its
own copy. A report made under an earlier policy answers too; one whose evidence today's view cannot read refuses.
"""
import copy
from collections import OrderedDict
from threading import Lock

_VIEWS = OrderedDict()
_LIMIT = 16
_LOCK = Lock()


def report_evidence(reader, conversation_id):
    """The evidence view of the conversation's verified report, or None when no receipt is attributable."""
    from stock_mates.research.report_evidence_view import evidence_view
    key = reader.file_key(conversation_id) if hasattr(reader, 'file_key') else None
    with _LOCK:
        cached = _VIEWS.get(key) if key is not None else None
        if cached is not None:
            _VIEWS.move_to_end(key)
    if cached is None:
        receipt = reader(conversation_id)
        if receipt is None:
            return None
        try:
            cached = evidence_view(receipt)
        except (ValueError, LookupError, TypeError, AttributeError):
            raise ValueError('report_policy_unrenderable' if receipt.older_policy
                             else 'planner_receipt_integrity_failed') from None
        # Keep the view only when the file still has the bytes looked up before it was verified.
        if key is not None and reader.file_key(conversation_id) == key:
            with _LOCK:
                _VIEWS[key] = cached
                while len(_VIEWS) > _LIMIT:
                    _VIEWS.popitem(last=False)
    return copy.deepcopy(cached)


def answer(reader, client, conversation_id, question, pairs):
    """One stateless answer about the conversation's report: admission, the writer's answer mode, its checks. Returns
    (status, body); nothing is stored. A reply failing a whole-answer check shows no answer; claims failing the figure,
    date or marker check are dropped, and an answer with none left is a 200 'unverified' with no claim text."""
    from stock_mates.research.report_claim_checks import admit_question
    from stock_mates.research.report_evidence_view import admission_report
    from stock_mates.research.report_pool_direct_writer import AnswerRejected, answer_request, parse_answer, write_call
    view = report_evidence(reader, conversation_id)
    if view is None:
        return 404, {'code': 'report_not_found'}
    admission = admit_question(question, [admission_report(view)])
    if admission['outcome'] != 'ready':
        return 422, {'code': 'answer_restriction_clarification', 'reason': admission['reason']}
    model = getattr(client, 'model', None)
    try:
        messages, controls, _raw = answer_request(view, question, pairs, model=model)
    except AnswerRejected as error:
        if error.reason == 'answer_model_unavailable':
            return 409, {'code': 'answer_configuration_required'}
        return (413 if error.reason == 'answer_request_too_large' else 422), {'code': error.reason}
    try:
        response = write_call(client, messages, controls)
    except Exception:
        return 502, {'code': 'answer_unavailable'}
    if (getattr(response, 'refusal', None) or getattr(response, 'finish_reason', None) != 'stop'
            or getattr(response, 'model', None) != model):
        return 502, {'code': 'answer_unavailable'}
    try:
        return 200, {**parse_answer(response.text, view, question=question, pairs=pairs), 'usage': answer_usage(response)}
    except AnswerRejected as error:
        return 502, {'code': 'answer_check_failed', 'reason': error.reason}


def answer_usage(response):
    """The answer call's language-model tokens (#1383), input including any cached prompt tokens; None when the
    provider did not report both counts. No money is shown."""
    usage = getattr(response, 'usage_metadata', None) or {}
    inputs, outputs = usage.get('prompt_tokens'), usage.get('completion_tokens')
    if type(inputs) is not int or type(outputs) is not int or min(inputs, outputs) < 0:
        return None
    return {'input_tokens': inputs, 'output_tokens': outputs}
