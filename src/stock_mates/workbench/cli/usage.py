"""The token line of a running report, worded as the Workbench stepper words it (#1356, #1383).

Port of ``tokenLine`` in web/src/features/qa/components/ReportRunProgress.tsx: language-model tokens used so far.
"Up to" appears only where the used figure could undercount (a failed or indeterminate run), adding the recorded
bounds of attempts whose usage is unknown. Nothing is shown when any figure is unknown. No money is shown.
"""
from __future__ import annotations


def format_tokens(count):
    return f'{count:,}'


def token_count(view):
    """The live line's suffix: "N tokens" used so far, or None when any figure is unknown."""
    inputs, outputs, held = view.get('input_tokens'), view.get('output_tokens'), view.get('held_tokens')
    if inputs is None or outputs is None or held is None:
        return None
    return f'{format_tokens(inputs + outputs)} tokens'


def token_line(view):
    inputs, outputs, held = view.get('input_tokens'), view.get('output_tokens'), view.get('held_tokens')
    if inputs is None or outputs is None or held is None:
        return None
    used, status = inputs + outputs, view['status']
    if status == 'indeterminate':
        return f'No more than {format_tokens(used + held)} tokens could have been used.'
    if status == 'failed':
        if held == 0:
            return f'Used {format_tokens(used)} tokens before it stopped.'
        return f'Used {format_tokens(used)} tokens, and up to {format_tokens(held)} more not reported, before it stopped.'
    return f'Tokens so far: {format_tokens(used)} ({format_tokens(inputs)} in, {format_tokens(outputs)} out)'
