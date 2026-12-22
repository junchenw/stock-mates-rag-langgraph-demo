"""Plain-language explanations and next steps for the engine's typed refusal codes (#1323).

Every code in ``report_runs.REPORT_CODES`` and every startup refusal resolves here; a test
fails when a new code has no entry. The code itself is always shown next to the text.
"""
from __future__ import annotations

_DOCTOR = 'Run `stockmates doctor` for the exact setting to fix.'
_RETRY = 'Try again; if it repeats, run `stockmates doctor`.'
_NEW = 'Start a new report with `stockmates report <TICKER>`.'
_SUPPORT = 'Stock Mates supports US-listed companies that file 10-K and 10-Q reports with the SEC.'

# Exact codes first; families (prefix rules) below catch the rest of a family.
EXACT = {
    'report_company_identity_unavailable': ('No SEC registrant matches this ticker.', _SUPPORT),
    'report_company_identity_mismatch': ('The ticker now maps to a different SEC registrant than the stored one.',
                                         'Check the ticker; if the company changed registrants, this is not supported yet.'),
    'scoped_issuer_identity_unavailable': ('The company identity could not be verified from SEC data.', _SUPPORT),
    'report_sec_unavailable': ('The SEC could not be reached to check for new filings.',
                               'Check your connection and STOCK_MATES_SEC_USER_AGENT, then try again.'),
    'report_freshness_uncertain': ('Stock Mates could not confirm it has the latest filings.', _RETRY),
    'report_acquisition_failed': ('Downloading the filings failed.', _RETRY),
    'report_preparation_failed': ('Preparing the filing evidence failed.', _RETRY),
    'report_preparation_incomplete': ('Filing evidence preparation did not finish.', _RETRY),
    'report_preparation_busy': ('This company\'s evidence is being prepared by another run.',
                                'Wait for it to finish, then try again.'),
    'annual_anchor_unavailable': ('No usable annual report (10-K) was found for this company.', _SUPPORT),
    'annual_sections_unavailable': ('The annual report\'s sections could not be read.', _SUPPORT),
    'report_annual_filing_not_listed': ('The SEC filing list does not include an annual report (10-K).', _SUPPORT),
    'report_filing_inventory_capacity': ('The company\'s filing list is larger than Stock Mates can process.',
                                         _SUPPORT),
    'pool_exceeds_writer_capacity': ('The evidence is larger than the selected model can take.',
                                     'Choose a model with a larger context in STOCK_MATES_LLM_MODEL.'),
    'report_dense_retrieval_unavailable': ('The search over the filings could not run, so no report was written.',
                                           'Check that the embedding model is reachable (`stockmates doctor`), then '
                                           'start a new report.'),
    'report_capacity_full': ('Two reports are already running.', 'Wait for one to finish, then try again.'),
    'report_run_company_active': ('A report for this company is already running.',
                                  'Wait for it, or check it with `stockmates reports <TICKER>`.'),
    'report_backend_stopping': ('Stock Mates is shutting down.', _RETRY),
    'report_run_not_found': ('No report run has that ID.', 'List runs with `stockmates reports <TICKER>`.'),
    'report_client_request_id_invalid': ('The request ID is not valid.',
                                         'Use 1–128 letters, digits, dots, dashes, underscores or tildes.'),
    'report_request_conflict': ('That request ID was already used for a different company.',
                                'Use a new --request-id, or omit it.'),
    'report_run_in_progress': ('That run is still in progress.', 'Wait for it to finish.'),
    'report_run_indeterminate': ('That run stopped at a point where it cannot be continued safely.', _NEW),
    'report_run_interrupted': ('That run was interrupted.', 'Continue it with `stockmates continue <run-id>`.'),
    'report_run_failed': ('That run failed and cannot be continued.', _NEW),
    'report_continue_unsupported': ('That run was made by a retired report driver and cannot be continued.', _NEW),
    'report_continue_evidence_changed': ('The company\'s filings changed since that run started.', _NEW),
    'report_continue_evidence_unrecorded': ('That run did not record the evidence it used.', _NEW),
    'report_continue_configuration_changed': ('The model configuration changed since that run started.',
                                              'Restore the settings it ran with, or start a new report.'),
    'report_continue_binding_changed': ('The model configuration changed since that run started.',
                                        'Restore the settings it ran with, or start a new report.'),
    'report_generation_unavailable': ('Report generation is unavailable for the configured local evidence.',
                                      _DOCTOR),
    'report_generation_configuration_required': ('Report generation is not configured.', _DOCTOR),
    'report_backend_already_running': ('Workbench (or another stockmates) is running on the same report folder.',
                                       'Stop it, or use it. `stockmates open` works meanwhile.'),
    'workbench_not_installed': ('The Workbench is not installed; this is a CLI-only install.',
                                'Add it with `uv sync --locked --extra workbench`, build its page with '
                                '`npm --prefix web ci && npm --prefix web run build`, then run `stockmates web`.'),
    'workbench_not_included': ('The Workbench is not included in this copy of Stock Mates.',
                               'Use the `stockmates` commands; see `stockmates --help`.'),
    'model_not_selected': ('The chat or embedding model is not set.', _DOCTOR),
    'report_preparation_configuration_invalid': ('Report preparation needs the data folder and SEC contact.',
                                                 _DOCTOR),
    'planner_receipt_destination_invalid': ('The report folder is not usable.', _DOCTOR),
    'planner_client_binding_invalid': ('A provider key for the selected models is missing.', _DOCTOR),
    'report_llm_backend_invalid': ('The selected chat model is not usable.', _DOCTOR),
    'report_llm_backend_effort_invalid': ('A STOCK_MATES_REPORT_*_EFFORT setting is not allowed for this model.',
                                          _DOCTOR),
    'report_section_contract_invalid': ('STOCK_MATES_REPORT_SECTION_CONTRACT has a retired value.', _DOCTOR),
    'report_folder_unconfigured': ('No report folder is configured, so there are no saved reports to open.',
                                   _DOCTOR),
    'report_format_retired': ('That saved report uses a retired format and can no longer be opened.', _NEW),
    'pdf_export_unavailable': ('PDF export is not installed in this copy.',
                               'Add it with `uv sync --locked --extra pdf`, or save Markdown with `--format markdown`.'),
    'pdf_glyph_unavailable': ('The report has a character the PDF fonts cannot show, so no PDF was made.',
                              'Save it as Markdown instead: `--format markdown --out <file>`.'),
    'export_needs_out': ('A PDF is saved to a file, never printed to the terminal.',
                         'Add `--out <file>.pdf`.'),
    'export_out_format_invalid': ('`--out` saves only PDF or Markdown.',
                                  'Use `--format pdf` or `--format markdown` with `--out`.'),
    'export_target_exists': ('That file already exists; export never overwrites a file.',
                             'Choose a new file name for `--out`.'),
    'export_format_invalid': ('A report exports as PDF or Markdown only.', 'Choose PDF or Markdown.'),
    'export_write_failed': ('The file could not be written, so nothing was saved.',
                            'Check that the folder exists and can be written to, then try again.'),
    'pdf_layout_failed': ('The report could not be laid out as a PDF.',
                          'Save it as Markdown instead: `--format markdown --out <file>`.'),
    'report_policy_unrenderable': ('That saved report was made with an earlier version that cannot show it.', _NEW),
    'conversation_not_found': ('No saved report has that reference.', 'List them with `stockmates reports`.'),
    'report_reference_ambiguous': ('Saved reports for this ticker belong to more than one SEC registrant.',
                                   'Open one by its report ID from `stockmates reports`.'),
    'conversation_integrity_failed': ('The saved report failed its integrity check.',
                                      'Do not rely on it; generate a new report.'),
    'watchlist_symbol_ineligible': ('Only companies with a verified identity can join the watchlist.',
                                    'Generate a report for it first: `stockmates report <TICKER>`.'),
    'watchlist_symbol_invalid': ('That is not a valid ticker.', 'Use letters, digits, dots or dashes.'),
    'init_checkout_required': ('init needs the Stock Mates checkout (its .env.example) and a git checkout to '
                               'place .env in.', 'Run it from inside the cloned repository: uv run stockmates init'),
    'company_symbol_invalid': ('That is not a valid ticker.', 'Use letters, digits, dots or dashes.'),
    'report_only_retired_formats': ('This ticker has only saved reports in a retired format.', _NEW),
    # #1401: codes only the Workbench API returns, so neither the CLI nor the browser says "unexpected error".
    'report_run_ownership_unconfirmed': ('Another process may still own that run.',
                                         'Wait for it to stop, then try again.'),
    'receipt_replay_database_forbidden': ('This Workbench only replays saved reports; it cannot generate them.',
                                          _NEW),
    'report_not_found': ('No saved report has that reference.', 'List them with `stockmates reports`.'),
    # #1404: the server answered; its check vector did not match the pinned one (a busy or restarted server can do this).
    'dense_local_pooling_mismatch': ('The local embedding server answered, but its check did not match the saved one for the selected model.',
                                     'Try once more. If it repeats, run `stockmates doctor`; if that passes, restart llama-server and check it serves the selected model.'),
    'report_integrity_failed': ('The saved report failed its integrity check.',
                                'Do not rely on it; generate a new report.'),
    'evidence_not_found': ('That source is not part of this report.', 'Open the report again.'),
    'answer_configuration_required': ('The selected chat model cannot answer questions.', _DOCTOR),
    'answer_restriction_clarification': ('That question asks for something the report cannot answer, such as '
                                         'advice or a forecast.', 'Ask about what the filings say.'),
    'answer_request_too_large': ('This report is too large to answer questions about on the selected model.',
                                 'Choose a model with a larger context in STOCK_MATES_LLM_MODEL.'),
    'answer_question_invalid': ('The question is empty or too long.', 'Ask one question of at most 1,024 bytes.'),
    'answer_unavailable': ('The model did not produce an answer.', _RETRY),
    'answer_check_failed': ('The answer failed a citation or safety check, so it is not shown.', _RETRY),
    'report_search_query_invalid': ('The search words are not valid.', 'Use at most 1,024 bytes of words.'),
    'report_search_query_empty': ('The search has no words to look for.', 'Enter at least one word.'),
    'report_search_limit_invalid': ('The search asked for too many results.', 'Ask for 1 to 50 results.'),
    'ticker_not_found': ('That ticker is not in the SEC company ticker list.',
                         'Check the symbol; class shares often use a dash, such as BRK-B.'),
    'watchlist_storage_failed': ('The watchlist could not be updated.', _RETRY),
    'company_storage_failed': ('The company could not be removed from the list.', _RETRY),
    'watchlist_membership_required': ('This company is not on the watchlist.', 'Add it to the watchlist first.'),
    'watchlist_report_unavailable': ('The latest report is unavailable.', _NEW),
    'watchlist_report_changed': ('The latest report changed while you were reviewing it.',
                                 'Refresh the watchlist and try again.'),
    'watchlist_report_change_retired': ('Field-by-field report comparison is retired.', 'Open the latest report.'),
    'validation_error': ('The request was not valid.', _RETRY),
    'internal_error': ('Stock Mates stopped with an unexpected error.', _DOCTOR),
    'resource_not_found': ('That page or file does not exist.', 'Check the address.'),
    'resource_unavailable': ('The Workbench page is not built.', 'Build it with `npm --prefix web run build`.'),
    'method_not_allowed': ('The Workbench does not accept that request.', _RETRY),
    'request_failed': ('The request could not be completed.', _RETRY),
    'workbench_host_not_allowed': ('The Workbench refused a request to an address it does not serve.',
                                   'Add the host to STOCK_MATES_WORKBENCH_ALLOWED_HOSTS to use it.'),
    'workbench_origin_not_allowed': ('The Workbench refused a change sent from another site.',
                                     'Use the Workbench from its own address.'),
}

# Families: (prefix, text, next step), checked in order.
FAMILIES = (
    ('report_planner_', 'The planning model call did not produce a usable plan.', _RETRY),
    ('report_writer_', 'The writing model call did not produce a usable report.', _RETRY),
    ('report_research_plan', 'The planning model returned an invalid plan.', _RETRY),
    ('report_structure_plan', 'The section planning step returned an invalid plan.', _RETRY),
    ('report_context_', 'The company context is larger than the report can hold.', _RETRY),
    ('report_receipt_', 'The report could not be saved.', _DOCTOR),
    ('writer_', 'The written report failed a validation check and was not saved.', _RETRY),
    ('topic_candidate_', 'The evidence selection failed an integrity check.', _RETRY),
    ('scoped_source_', 'The company\'s filing evidence is missing or inconsistent.', _RETRY),
    ('source_identity_', 'The filing evidence belongs to a different company than requested.', _RETRY),
    ('report_continue_', 'That run cannot be continued.', _NEW),
    ('report_checkpoint_', 'That run\'s saved progress cannot be continued.', _NEW),
    ('report_retained_result', 'That run\'s saved progress failed its integrity check.', _NEW),
    ('report_run_', 'That run\'s records are not usable.', _NEW),
    ('report_admission_', 'The report request could not be recorded.', _DOCTOR),
    ('report_embedding_', 'The embedding model differs from the one the evidence was built with.',
     'Restore STOCK_MATES_EMBEDDING_MODEL, or let preparation rebuild the evidence.'),
    ('dense_local_', 'The local embedding server is not usable.',
     'Start llama-server with the selected model (see docs/development/configuration.md, Local embeddings), then run `stockmates doctor`.'),
    ('embedding_', 'The embedding model is not usable.', _DOCTOR),
    ('answer_', 'The answer failed a check, so it is not shown.', _RETRY),
)


# #1401: the browser's next step for each entry above. It names buttons, never a command, and never money.
_B_RETRY = 'Try once more. If it happens again, check the Stock Mates setup on the computer that runs it.'
_B_SETUP = 'Change this setting on the computer that runs Stock Mates, then start the report again.'
_B_NEW = 'Start a new report from the company page.'
_B_WAIT = 'Wait for it to finish, then start the report again.'
_B_KEPT = 'The previous evidence is unchanged. Start the report again later.'
_B_REPORTS = 'Go back to the company page and open its latest report, or generate a new one.'
_B_HOST = 'Check the computer that runs Stock Mates, then reload this page.'
BROWSER = {
    'report_company_identity_unavailable': _SUPPORT,
    'report_company_identity_mismatch': 'Check the ticker. A change of SEC registrant is not supported yet.',
    'scoped_issuer_identity_unavailable': _SUPPORT,
    'report_sec_unavailable': 'Check the internet connection of the computer that runs Stock Mates, then start '
                              'the report again.',
    'report_freshness_uncertain': _B_KEPT,
    'report_acquisition_failed': _B_KEPT,
    'report_preparation_failed': _B_KEPT,
    'report_preparation_incomplete': _B_KEPT,
    'report_preparation_busy': _B_WAIT,
    'annual_anchor_unavailable': _SUPPORT,
    'annual_sections_unavailable': _SUPPORT,
    'report_annual_filing_not_listed': _SUPPORT,
    'report_filing_inventory_capacity': _SUPPORT,
    'pool_exceeds_writer_capacity': 'Choose a chat model with a larger context on the computer that runs Stock '
                                    'Mates, then start the report again.',
    'report_dense_retrieval_unavailable': 'Check that the embedding model is reachable on the computer that runs '
                                          'Stock Mates, then start the report again.',
    'report_capacity_full': 'Wait for one to finish, then start the report again.',
    'report_run_company_active': 'Its progress is shown on this page. Wait for it to finish.',
    'report_backend_stopping': 'Start the Workbench again, then start the report again.',
    'report_run_not_found': 'Go back to the company page to see its recent runs.',
    'report_client_request_id_invalid': 'Reload the page, then start the report again.',
    'report_request_conflict': 'Reload the page, then start the report again.',
    'report_run_in_progress': 'Wait for it to finish.',
    'report_run_indeterminate': _B_NEW,
    'report_run_interrupted': 'Press Continue if it is shown; otherwise start a new report.',
    'report_run_failed': _B_NEW,
    'report_continue_unsupported': _B_NEW,
    'report_continue_evidence_changed': _B_NEW,
    'report_continue_evidence_unrecorded': _B_NEW,
    'report_continue_configuration_changed': 'Restore the settings it ran with, or start a new report.',
    'report_continue_binding_changed': 'Restore the settings it ran with, or start a new report.',
    'report_generation_unavailable': _B_SETUP,
    'report_generation_configuration_required': _B_SETUP,
    'report_backend_already_running': 'Stop the other Stock Mates on that computer, or use it.',
    'workbench_not_installed': 'Install the Workbench on the computer that runs Stock Mates.',
    'workbench_not_included': 'Use the stockmates commands in the terminal.',
    'model_not_selected': _B_SETUP,
    'report_preparation_configuration_invalid': _B_SETUP,
    'planner_receipt_destination_invalid': _B_SETUP,
    'planner_client_binding_invalid': _B_SETUP,
    'report_llm_backend_invalid': _B_SETUP,
    'report_llm_backend_effort_invalid': _B_SETUP,
    'report_section_contract_invalid': _B_SETUP,
    'report_folder_unconfigured': _B_SETUP,
    'report_format_retired': _B_NEW,
    'pdf_export_unavailable': 'Ask whoever set up Stock Mates to add PDF export, or download Markdown.',
    'pdf_glyph_unavailable': 'Download the Markdown version instead.',
    'export_needs_out': 'Use the Export button.',
    'export_out_format_invalid': 'Use the Export button.',
    'export_target_exists': 'Use the Export button.',
    'export_format_invalid': 'Use the Export button and choose PDF or Markdown.',
    'export_write_failed': 'Use the Export button.',
    'pdf_layout_failed': 'Download the Markdown version instead.',
    'conversation_not_found': _B_REPORTS,
    'report_reference_ambiguous': _B_REPORTS,
    'conversation_integrity_failed': 'Do not rely on it. Generate a new report from the company page.',
    'watchlist_symbol_ineligible': 'Generate a report for it first.',
    'watchlist_symbol_invalid': 'Use letters, digits, dots or dashes.',
    'init_checkout_required': 'Set up Stock Mates on the computer that runs it.',
    'company_symbol_invalid': 'Use letters, digits, dots or dashes.',
    'report_only_retired_formats': _B_NEW,
    'report_policy_unrenderable': _B_NEW,
    'report_run_ownership_unconfirmed': 'Wait for it to stop, then try again.',
    'receipt_replay_database_forbidden': 'Start the Workbench in its normal mode to generate reports.',
    'dense_local_pooling_mismatch': 'Try once more. If it happens again, restart the local embedding server on the computer that runs Stock Mates, then start the report again.',
    'report_not_found': _B_REPORTS,
    'report_integrity_failed': 'Do not rely on it. Generate a new report from the company page.',
    'evidence_not_found': 'Close this source and open the report again.',
    'answer_configuration_required': _B_SETUP,
    'answer_restriction_clarification': 'Ask about what the filings say.',
    'answer_request_too_large': 'Choose a chat model with a larger context on the computer that runs Stock Mates, '
                                'or read the report and its sources.',
    'answer_question_invalid': 'Ask one question of at most 1,024 bytes.',
    'answer_unavailable': 'Ask again. If it happens again, read the report and its sources.',
    'answer_check_failed': 'Ask again, or ask a narrower question.',
    'report_search_query_invalid': 'Use at most 1,024 bytes of words.',
    'report_search_query_empty': 'Enter at least one word.',
    'report_search_limit_invalid': 'Search again from the search box.',
    'ticker_not_found': 'Check the symbol; class shares often use a dash, such as BRK-B.',
    'watchlist_storage_failed': 'Try once more. If it happens again, check the computer that runs Stock Mates.',
    'company_storage_failed': 'Try once more. If it happens again, check the computer that runs Stock Mates.',
    'watchlist_membership_required': 'Add it to the watchlist first.',
    'watchlist_report_unavailable': _B_NEW,
    'watchlist_report_changed': 'Reload the watchlist and try again.',
    'watchlist_report_change_retired': 'Open the latest report.',
    'validation_error': 'Reload the page and try again.',
    'internal_error': _B_RETRY,
    'resource_not_found': 'Check the address, or go back to the dashboard.',
    'resource_unavailable': _B_HOST,
    'method_not_allowed': 'Reload the page and try again.',
    'request_failed': 'Reload the page and try again.',
    'workbench_host_not_allowed': 'Open the Workbench at its usual address, or allow this one on the computer that '
                                  'runs Stock Mates.',
    'workbench_origin_not_allowed': 'Open the Workbench at its own address and try again from there.',
}
BROWSER_FAMILIES = (
    ('report_planner_', _B_RETRY),
    ('report_writer_', _B_RETRY),
    ('report_research_plan', _B_RETRY),
    ('report_structure_plan', _B_RETRY),
    ('report_context_', _B_RETRY),
    ('report_receipt_', _B_SETUP),
    ('writer_', _B_RETRY),
    ('topic_candidate_', _B_RETRY),
    ('scoped_source_', _B_RETRY),
    ('source_identity_', _B_RETRY),
    ('report_continue_', _B_NEW),
    ('report_checkpoint_', _B_NEW),
    ('report_retained_result', _B_NEW),
    ('report_run_', _B_NEW),
    ('report_admission_', _B_SETUP),
    ('report_embedding_', 'Restore the embedding model the evidence was built with on the computer that runs '
                          'Stock Mates, then start the report again.'),
    ('dense_local_', 'Start the local embedding server with the selected model on the computer that runs Stock '
                     'Mates, then start the report again.'),
    ('embedding_', _B_SETUP),
    ('answer_', 'Ask again, or ask a narrower question.'),
)


# `stockmates retrieve` and `ask` only (#1500): never served to the browser, so outside the BROWSER/EXACT parity.
_PREPARE = 'Run `stockmates report <TICKER>` once to prepare its filings, then search again.'
CLI_ONLY = {
    'retrieve_company_not_prepared': ('This company has no prepared filing evidence to search.', _PREPARE),
    'retrieve_embedding_model_mismatch': ('The company\'s search index was built with another embedding model than '
                                          'the selected one.',
                                          'Select the model it was built with in STOCK_MATES_EMBEDDING_MODEL, or run '
                                          '`stockmates report <TICKER>` to build an index for the selected model.'),
    'retrieve_dense_unavailable': ('The search over the filings could not run its meaning (dense) half, so nothing '
                                   'is shown; it never falls back to keywords alone.',
                                   'Check that the embedding model is reachable (`stockmates doctor`), then try again.'),
    'retrieve_evidence_changed': ('The company\'s prepared filings changed while the search was starting.', _RETRY),
    'retrieve_top_invalid': ('--top must be between 1 and 10.', 'The fused ranking keeps the top 10 passages.'),
    'question_invalid': ('The question is empty.', 'Ask one research question.'),
    'question_too_long': ('The question is longer than 512 bytes.', 'Ask a shorter question.'),
}


def explain(code: str) -> tuple[str, str]:
    """(what happened, what to do next) for a typed code; never empty."""
    if code in EXACT:
        return EXACT[code]
    if code in CLI_ONLY:
        return CLI_ONLY[code]
    for prefix, text, action in FAMILIES:
        if code.startswith(prefix):
            return text, action
    return 'Stock Mates stopped with an unexpected error.', _DOCTOR


def known(code: str) -> bool:
    return code in EXACT or code in CLI_ONLY or any(code.startswith(prefix) for prefix, _, _ in FAMILIES)


def describe(code: str) -> str:
    text, action = explain(code)
    return f'{text} ({code})\n  Next: {action}'


def browser_error(code: str, tokens_used: int | None = None) -> dict:
    """The browser's copy for a code (#1401): what happened, what to do, and the tokens a run used."""
    action = BROWSER.get(code)
    if action is None:
        action = next((text for prefix, text in BROWSER_FAMILIES if code.startswith(prefix)), _B_RETRY)
    return {'code': code, 'what_happened': explain(code)[0], 'what_to_do': action, 'tokens_used': tokens_used}


def run_error(view: dict) -> dict | None:
    """A stopped run's browser copy (#1401), on the code ``stockmates`` reports for it; None while it runs, once it
    completed, or while Continue is offered. Tokens only when the used figure is complete: every figure known, no
    held tokens (usage not reported) and not an indeterminate run."""
    status = view['status']
    if status in {'running', 'completed'} or (status == 'interrupted' and view['continue_available']):
        return None
    if status == 'failed':
        code = view['failure_code'] or 'report_generation_unavailable'
    else:
        code = view['continue_reason'] or f'report_run_{status}'
    figures = (view['input_tokens'], view['output_tokens'], view['held_tokens'])
    complete = status != 'indeterminate' and None not in figures and view['held_tokens'] == 0
    tokens = view['input_tokens'] + view['output_tokens'] if complete else None
    return browser_error(code, tokens_used=tokens)
