"""Owner-frozen v7 addendum tables (reused by the numeric v8 tests), and receipt errors."""
import subprocess
import sys

import pytest

from stock_mates.research.report_pool_direct_writer import parse_pool_writer
from tests.test_report_planner_led_writer import output, package



MONETARY = [
    '2026 was spent on capex.',
    '2026 was paid for the acquisition.',
    'The company spent a total of 2026.',
    'The company received 2026 in grants.',
    'Backlog totaled 2026.',
    'Expenses of 2026 were recorded.',
    'Revenue increased by 2026.',
]
MONETARY += [text.replace('2026', '120') for text in MONETARY]
TEMPORAL = [
    'Fiscal 2026 results were favorable.',
    'In fiscal 2026 operations expanded.',
    'The fiscal year ended June 30, 2026.',
    'Compensation increased in fiscal 2026.',
    'Revenue increased during the second quarter of 2026.',
    'year ended December 31, 2026',
    'Our fiscal 2026 results were favorable.',
    'The company reported fiscal 2026 results.',
    'We discuss the year ended December 31, 2026.',
]
# The new owner rule is deliberately conservative for bare year-shaped numbers
# in monetary sentences. These supersede prior v7 pass expectations only;
# the original frozen record and all v1-v6 tests/readers remain unchanged.
BARE_YEAR_OVERRIDES = {
    'Compensation increased in 2026.': False,
    'The company paid 2026 employees.': False,
}


def fresh_reopen(directory, digest):
    code = '''import ssl,socket,sqlite3,sys
def denied(*a,**k):raise RuntimeError('source or network denied')
socket.socket=socket.getaddrinfo=sqlite3.connect=sqlite3.dbapi2.connect=denied
from stock_mates.research.report_planner_led_receipt import load_planner_receipt
print(load_planner_receipt(sys.argv[1]).receipt_digest)
'''
    path = next(directory.glob('*.json'))
    before = path.read_bytes()
    result = subprocess.run([sys.executable, '-B', '-c', code, str(path)],
                            capture_output=True, text=True, check=True)
    assert result.stdout.strip() == digest
    assert path.read_bytes() == before


@pytest.mark.parametrize('malformed', [None, {}, {'record': []}, {'schema_version':'unknown'}])
def test_malformed_receipt_has_integrity_error(malformed):
    from stock_mates.research.report_planner_led_receipt import verify_planner_receipt
    with pytest.raises(ValueError, match='^planner_receipt_integrity_failed$'):
        verify_planner_receipt(malformed)
