"""Start a native background report and wait for it in-process (#1028).

POST now admits a run and returns 202; these helpers keep tests about saved reports
focused on the report: start, wait on the run's own worker, and return the conversation
or raise the same 409 WorkbenchError the synchronous POST used to raise.
"""
from uuid import uuid4

from pydantic import BaseModel, ConfigDict

REPORTS = '/api/v1/companies/{symbol}/research/reports'


class ResearchConversationCreateView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: str


def start_report(app, symbol, request_id=None):
    from stock_mates.workbench.modules.qa.models import ReportStartRequest
    from tests.test_workbench_api import _endpoint
    return _endpoint(app, REPORTS, 'POST')(symbol, ReportStartRequest(request_id=request_id or uuid4().hex))


def generate_report(app, symbol, request_id=None, timeout=120):
    """The saved conversation of a started run, like the former synchronous POST."""
    return await_report(app, start_report(app, symbol, request_id), timeout)


def await_report(app, view, timeout=None):
    """In-process consumers (evaluation captures, tests): wait for a started run's saved report.

    Returns the conversation like the former synchronous POST, or raises the same 409
    refusal; a worker's BaseException (a campaign halt) propagates unchanged.
    """
    from stock_mates.workbench.errors import WorkbenchError
    from stock_mates.research.report_runs import report_code
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt
    runs = app.state.report_runs
    run_id = view.run_id if hasattr(view, 'run_id') else view['run_id']
    try:
        receipt = runs.wait(run_id, timeout)
    except (ValueError, LookupError, OSError) as error:
        if isinstance(error, TimeoutError) and runs.view(run_id)['active']:
            raise  # the wait timed out on a live run: never reported as a refusal
        raise WorkbenchError(status_code=409, code=report_code(error),
            message='Report generation is unavailable for the configured local evidence.') from None
    if receipt is not None:
        receipt = verify_planner_receipt(receipt)
        if receipt.record['issuer'] != runs.view(run_id)['symbol']:
            raise ValueError('planner_receipt_subject_invalid')
        return ResearchConversationCreateView(conversation_id=receipt.record['saved_report']['conversation_id'])
    current = runs.view(run_id)
    if current['status'] == 'completed' and current['conversation_id']:
        return ResearchConversationCreateView(conversation_id=current['conversation_id'])
    code = current['failure_code'] or {'running': 'report_run_in_progress',
        'indeterminate': 'report_run_indeterminate'}.get(current['status'], 'report_run_interrupted')
    raise WorkbenchError(status_code=409, code=report_code(code),
        message='Report generation is unavailable for the configured local evidence.')


def release_all_operational_guards():
    """Test teardown: release every guard this process took."""
    from stock_mates.research import report_admission
    for key in list(report_admission._GUARDS):
        report_admission.release_operational_guard(key, force=True)


def request_bytes(messages, controls):
    """The canonical serialized planner request, for envelope-size assertions."""
    import json
    return json.dumps(
        {"messages": [item.model_dump(mode="json") for item in messages],
         "controls": controls.model_dump(mode="json")},
        sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")
