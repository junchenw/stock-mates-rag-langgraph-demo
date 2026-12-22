"""Shared claim checks (#1289, #1349): the citation-side numeric, date, grounding, containment and safety checks the
writer calls in report mode and Q&A calls in answer mode. One module, so a check is never copied into a weaker
variant.

Both modes run the same trade screen (report-writer-safety.v4), date check and G1 grounding check. Numbers: report
mode uses numeric v11 (v10 #1432 without N5; v9 #1397, owner decision D5), verbatim containment of each number with
its unit, which keeps v8's temporal and filing exemptions; answer mode requires every number to appear in its cited text. v8
(the amount ban) stays only for the structure-plan text check and the cited-component audit.

Each check reads only the claim text and the text it cites; none of them proves correctness.
"""
import re
import unicodedata

from stock_mates.analysis.report_quality import CANONICAL_ENGLISH_DISCLAIMER
from stock_mates.research.prompts import WRITER_SAFETY_POLICY, answer_has_safety_issues
from stock_mates.research.report_claim_dates import date_findings, date_violations
from stock_mates.research.report_claim_grounding import grounding_findings, grounding_violations

__all__ = ['admit_question', 'answer_claim_findings', 'claim_safety_issues', 'date_findings', 'date_violations',
           'digits_outside_evidence', 'grounding_violations', 'numeric_findings_v11', 'numeric_violations_v8',
           'numeric_violations_v11']

# Answer mode's containment rule (from the report library, #1147): every number in a claim appears in its cited text.
_NUMBER = re.compile(r"(?<!\w)[+-]?\d+(?:[.,]\d+)*(?:%|\b)")
_MARKER = re.compile(r'\[[PF][1-9][0-9]*\]')


def digits_outside_evidence(text, evidence):
    """Numbers in ``text`` that its cited ``evidence`` does not contain (empty when every number is supported)."""
    return set(_NUMBER.findall(text)) - set(_NUMBER.findall(evidence))


def claim_safety_issues(text):
    """The writer's item screen (report-writer-safety.v4) on one claim, as report mode applies it: the canonical
    disclaimer is appended, so only trade, recommendation and secret-like findings remain."""
    return answer_has_safety_issues(text + '\n\n' + CANONICAL_ENGLISH_DISCLAIMER, writer_safety_policy=WRITER_SAFETY_POLICY)


def answer_claim_findings(text, rows):
    """Answer mode's per-claim checks over its cited ``rows`` (body and context; a figure line has no heading path):
    the numbers the cited text does not contain (commas dropped), the full dates it does not state, and the G1
    period-grounding findings. Any finding drops the claim."""
    rows = [{'heading_path': [], **row} for row in rows]
    evidence = '\n'.join(part for row in rows for part in (row['body'], row['context']) if part)
    return {'numbers': {t.replace(',', '') for t in digits_outside_evidence(_MARKER.sub(' ', text), evidence)},
            'dates': {f['date'] for f in date_findings(text, rows)},
            'grounding': grounding_findings(text, rows)}


_TEMPORAL_SPAN_V7 = re.compile(
    r'\b(?:(?:fiscal\s+)?year\s+ended\s+)?'
    r'(?:January|February|March|April|May|June|July|August|September|October|November|December)'
    r'\s+\d{1,2},?\s+(?:19|20)\d{2}\b'
    r'|\b(?:fiscal\s+(?:year\s+)?|(?:first|second|third|fourth)\s+quarter\s+of\s+)(?:19|20)\d{2}\b',
    re.I,
)


def numeric_violations_v8(text, evidence=''):
    """Prospective sentence guard, with temporal spans distinct from counts; only percent quantities carry
    bounded temporal/attributive year labels.

    Reuse the frozen lexical vocabulary and N1/N2 guard. Only genuine temporal
    or filing references escape N3; typed counts still need cited tokens.
    This remains a bounded lexical check, not entailment or universal detection.
    """
    return _numeric_violations(text,evidence)


def _numeric_violations(text, evidence):
    from stock_mates.research import report_planner_led_writer as historical
    residual,contained,monetary=_v8_spans(text)
    violations=historical.numeric_violations_v3(' '.join(residual),evidence)
    number=re.compile(r'(?<!\w)[+\-]?\d[\d,]*(?:\.\d+)?')
    def tokens(value):
        return {m.group().replace(',','').lower() for m in number.finditer(unicodedata.normalize('NFKC',value))}
    if not tokens(' '.join(contained))<=tokens(evidence) and not any(v['rule']=='N3' for v in violations):
        violations.append(dict(rule='N3',reason='numeric_token_not_in_cited_evidence_containment_only'))
    if monetary and not any(v['rule']=='N2' for v in violations):
        violations.append(dict(rule='N2',reason='sentence_monetary_concept_without_temporal_or_attributive_governor'))
    return violations


def _v8_spans(text):
    """v8's sentence pass: (sentences with every exempt span removed, sentences with only temporal and filing spans
    removed, whether a sentence holds a monetary quantity). v9 reuses the second for its containment (#1397)."""
    from stock_mates.research import report_planner_led_writer as historical
    normalized=unicodedata.normalize('NFKC',''.join(
        '$' if unicodedata.category(c)=='Sc' else c for c in text))
    normalized=re.sub(r'\[[PF]\d+\]','',normalized)
    exemptions=re.compile(_TEMPORAL_SPAN_V7.pattern+'|'+historical._EXEMPT_V4.pattern,re.I)
    monetary=False;residual=[];contained=[]
    for sentence in re.split(r'(?<=[!?])\s+|(?<=\.)\s+(?=[A-Z])',normalized):
        exempt_spans=list(exemptions.finditer(sentence))
        quantities=exempt_spans+[m for m in re.finditer(r'(?<!\w)'+historical._AMOUNT,sentence,re.I)
            if not any(e.start()<=m.start()<e.end() for e in exempt_spans)]
        codes=[m for m in historical._CURRENCY_CODE_TOKEN.finditer(sentence)
            if m.group().lower() not in historical._ORDINARY_CODE_WORDS or m.group().isupper()]
        concept=bool(historical._AMOUNT_NOUN_V5.search(sentence)
            or historical._CURRENCY_NAME.search(sentence) or '$' in sentence or codes)
        # Check the original sentence before stripping exemptions. Reuse the
        # frozen amount vocabulary in every position, including passive verbs.
        monetary_sentence=bool(concept or re.search(r'\b(?:backlog|expenses?|grants?)\b',sentence,re.I)
            or any(historical._MONEY_BEFORE.fullmatch(word) for word in re.findall(r'\b\w+\b',sentence)))
        percent_sentence=False
        # Inspect the unstripped sentence: exempt years can conceal scales
        # and slang currencies from the historical residual check.
        percent_tail=r'\s*(?:%|percent\b|percentage\s+points?\b|basis\s+points?\b)'
        nonexempt=[q for q in quantities if q not in exempt_spans]
        percents=[q for q in nonexempt if re.fullmatch(r'[+\-]?\d[\d,.]*',q.group())
            and re.match(percent_tail,sentence[q.end():],re.I)]
        percent_sentence=bool(percents and len(percents)==len(nonexempt)
            and '$' not in sentence and not historical._CURRENCY_NAME.search(sentence) and not codes
            and not historical._contextual_money(sentence)
            and not re.search(r'\d[\d,.]*\s*(?:MM|mn|bn|[kmbt])\b',sentence,re.I))
        remove=[];temporal_remove=[]
        for quantity in quantities:
            before=sentence[:quantity.start()];after=sentence[quantity.end():]
            typed_count=bool(historical._ATTRIBUTIVE_NOUN_V6.match(after)
                or historical._nonmonetary_quantity(after)
                or re.match(r'\s+(?:businesses|missions|acquisitions|processors|cattle)\b',after,re.I))
            following=re.match(r'\s+([a-z]+)\b',after,re.I)
            if following and (historical._AMOUNT_NOUN_V5.fullmatch(following.group(1))
                    or historical._CURRENCY_NAME.fullmatch(following.group(1))):typed_count=False
            fiscal_date=bool(_TEMPORAL_SPAN_V7.fullmatch(quantity.group()))
            explicit_temporal=bool(fiscal_date
                or re.fullmatch(r'FY\s*\d{4}(?:\s*Q[1-4])?|Q[1-4]|(?:19|20)\d{2}-\d{2}-\d{2}',quantity.group(),re.I))
            temporal=quantity in exempt_spans and (explicit_temporal or not typed_count) and bool(
                fiscal_date or historical._TEMPORAL_V6.search(re.sub(r'\bthe\s*$','',before,flags=re.I))
                or explicit_temporal and re.fullmatch(r'\s*(?:the\s+)?',before,re.I))
            if not fiscal_date and re.search(r'\bby\s*$',before,re.I) and not re.search(r'(?:-|FY|Q[1-4])',quantity.group(),re.I):
                temporal=False
            currency_after=bool(re.match(r'\s*(?:'+historical._CURRENCY_NAME.pattern
                +r'|'+historical._CODE+r')\b|\s*\$',after,re.I))
            prefix_currency=any(re.fullmatch(r'[\s:,()-]*'+historical._QUALIFIER_V5,before[c.end():],re.I)
                for c in [*historical._CURRENCY_NAME.finditer(before),*re.finditer(r'\$',before),
                          *[c for c in codes if c.end()<=quantity.start()]])
            transaction_for=bool(re.search(r'\b(?:purchased|bought|sold)\s+for\s*$',before,re.I))
            exempt=(temporal and not transaction_for or typed_count) and not prefix_currency and not currency_after
            amount_verb=bool(historical._MONEY_BEFORE.search(before))
            year_label=False
            if (percent_sentence and re.fullmatch(r'(?:19|20)\d{2}',quantity.group())
                    and not (prefix_currency or currency_after or transaction_for or amount_verb)):
                temporal_label=temporal and bool(re.match(
                    r'\s*(?:[.,;:!?)]|$|(?:and|compared|versus|vs\.?|from|up|down|while|as|when)\b)',after,re.I))
                attributive_label=bool(re.search(r'\bof\s+(?:the\s+)?$',before,re.I)
                    and re.match(r'\s+(?:(?:total|net|annual|consolidated)\s+)?(?:'
                        +historical._AMOUNT_NOUN_V5.pattern+r'|backlog|expenses?|grants?)\b',after,re.I))
                year_label=bool(temporal_label or attributive_label)
                if year_label:exempt=True
            if (concept or transaction_for or amount_verb) and not exempt:monetary=True
            if monetary_sentence and (not exempt or not year_label and re.fullmatch(r'(?:19|20)\d{2}',quantity.group())):
                monetary=True
            if exempt or quantity in exempt_spans:remove.append((quantity.start(),quantity.end()))
            # Count exemptions only affect monetary classification. Filing
            # labels retain their explicit syntax; bare year-shaped counts do not.
            filing=bool(re.match(r'(?:Form\s+)?(?:10-[KQ]|8-K)|Item\s|\d{10}-\d{2}-\d{6}',quantity.group(),re.I))
            if (temporal and exempt) or filing and not concept:
                temporal_remove.append((quantity.start(),quantity.end()))
        original=sentence
        for start,end in sorted(remove,reverse=True):sentence=sentence[:start]+' '+sentence[end:]
        for start,end in sorted(temporal_remove,reverse=True):original=original[:start]+' '+original[end:]
        residual.append(sentence);contained.append(original)
    return residual,contained,monetary


# numeric-claim-policy.v9 (#1397, owner decision D5): report mode's number rule is verbatim containment. Every number
# in an item, outside the temporal and filing spans v8 exempts, must occur in the item's own cited text with the same
# unit (%, percentage points, basis points), and an amount with the same currency, scale and sign. A number with an
# up or down word fails only when every cited occurrence carries the opposite one. A bare amount fails when its cited
# text declares a table scale ("in millions"). Containment is a tripwire, not correctness: a verbatim number on the
# wrong metric, period or segment passes, and the faithfulness sample (#1396) measures that. R1 (#1397, filing
# self-check): a number every cited occurrence of which is a currency amount must keep its currency, and a per-share or
# per-unit amount is never scaled by a table declaration. Pre-Ready review: a currency-less cell in a monetary sentence is
# held to the table's scale too, a number-word amount must occur in the cited text, every currency keeps its own family
# (prefixed dollars and "<nation> dollars" included; "pounds" is a weight unless written as a symbol or "sterling"), a
# per-share exemption needs a per-share cited occurrence. A year beside an amount keeps v8's temporal exemption (a
# stricter year rule refused 34 claims in 32 stand-in drafts, mostly relative years; follow-up in #1131).
# numeric-claim-policy.v10 (#1432, owner decision "1432 A then B"): v9 with one parsing fix that
# loosens no matching rule. A currency amount in a tab-split parenthesised cell ("$<tab>( 0.47 )") reads as the
# negative currency amount it prints (v9 read a positive bare number); a spaced parenthesis without a currency sign
# keeps v9's reading. "per share" written before an amount (a cited tab-split row's label, or earlier in the claim's clause for a
# claim's currency amount) marks it per-share as "per share" after it does, unless the text before the phrase names a
# share or unit count ("shares used to compute ... per share" is a count) or the phrase follows "except". Not in v10: table-local scale (the filing
# self-check found prose amounts stated in millions with no declaration in the chunk's headings, so a declaration
# still covers the whole cited text), and a scale-table cell written as "$X million" (decision 4A).
# numeric-claim-policy.v11 (owner decision "N2/D1 B-only"), the only version: v10 without N5. Its zero-spend precision study
# (owner direction "enforce only proven checks") found 0 real errors in all 155 N5 hits on 692 development first
# drafts: a "$X million" written from an "in millions" table, year ranges read as a minus sign, bill and standard
# numbers read as amounts. What v11 lets through: an amount whose currency, scale or sign differs from its cited
# occurrence, a dropped currency, and a bare amount from a scale-declared table, none of which occurred in those
# drafts; the faithfulness sample (#1396) still measures them. An amount whose number the cited text never states
# still fails N3, a scale-declared table included. v10's per-share and sign readings stay: a token v10 refused under
# N5 is not direction-checked (N6), as measured.
_V9_SYMBOLS = {'€': ' EUR ', '£': ' GBP ', '¥': ' JPY ', '₹': ' INR ', '₩': ' KRW ', '₽': ' RUB ', '₺': ' TRY ',
               '₪': ' ILS ', '₱': ' PHP ', '₦': ' NGN ', '₫': ' VND ', '฿': ' THB ', '₴': ' UAH '}
_V9_PREFIXED = re.compile(r'\b(CA?|AU?|HK|NT|S|NZ|R|MX)\$')
_V9_PREFIX_CODES = {'C': 'CAD', 'CA': 'CAD', 'A': 'AUD', 'AU': 'AUD', 'HK': 'HKD', 'NT': 'TWD', 'S': 'SGD', 'NZ': 'NZD',
                    'R': 'BRL', 'MX': 'MXN'}
_V9_NATIONS = {'canadian': 'cad', 'australian': 'aud', 'hong kong': 'hkd', 'new zealand': 'nzd', 'singapore': 'sgd',
               'taiwan': 'twd', 'taiwanese': 'twd', 'u.s.': 'usd', 'us': 'usd'}
_V9_FAMILY = {'$': 'usd', 'us$': 'usd', 'usd': 'usd', 'dollar': 'usd', 'dollars': 'usd', 'eur': 'eur', 'euro': 'eur',
              'euros': 'eur', 'gbp': 'gbp', 'sterling': 'gbp', 'jpy': 'jpy', 'yen': 'jpy'}
_V9_SCALES = {'thousand': 'thousand', 'thousands': 'thousand', 'k': 'thousand', 'million': 'million',
              'millions': 'million', 'mn': 'million', 'mm': 'million', 'm': 'million', 'billion': 'billion',
              'billions': 'billion', 'bn': 'billion', 'b': 'billion', 'trillion': 'trillion', 'trillions': 'trillion'}
# After a bare number a single letter is no scale ("Item 1B", "Rule 12b-5", "3M"), as in _v9_quantities.
_V9_SCALE_AFTER = re.compile(r'\s*\)?\s*(?:' + '|'.join(w for w in _V9_SCALES if len(w) > 1) + r')\b', re.I)
_V9_WORDS = ('zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen '
             'seventeen eighteen nineteen twenty').split()
_V9_CODE = (r'(?:US\$|USD|EUR|GBP|JPY|INR|KRW|CAD|AUD|CHF|CNY|HKD|SGD|SEK|NOK|DKK|MXN|BRL|RUB|TRY|ILS|PHP|NGN|VND|THB|'
             r'UAH|TWD|NZD|ZAR|XC\d+)')
_V9_WORD_VALUES = {w: i for i, w in enumerate(('zero one two three four five six seven eight nine ten eleven twelve '
                                               'thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty').split())}
_V9_WORD_VALUES.update(thirty=30, forty=40, fifty=50, sixty=60, seventy=70, eighty=80, ninety=90, hundred=100)
_V9_NUMBER_WORD = r'(?:' + '|'.join(_V9_WORD_VALUES) + r')'
_V9_WORD_AMOUNT = re.compile(r'\b(' + _V9_NUMBER_WORD + r'(?:(?:[-\s]+|\s+and\s+)' + _V9_NUMBER_WORD + r')*)'
                             r'\s+(thousand|million|billion|trillion)\b', re.I)


def _v9_word_value(phrase):
    """The integer a number-word phrase spells ("twenty-five" 25, "three hundred" 300), or None."""
    total = current = 0
    for word in re.split(r'[-\s]+', phrase.lower()):
        if word == 'and':
            continue
        value = _V9_WORD_VALUES.get(word)
        if value is None:
            return None
        if value == 100:
            current = max(current, 1) * 100
        else:
            current += value
    return total + current
# Words that may follow a bare amount (a noun after it makes it a count, not a table cell).
_V9_FOLLOWERS = frozenset(('in of for during compared versus vs at from to and or as was were is are by on with up down '
                           'higher lower last this while but over against before after ended').split())
_V9_YEAR = re.compile(r'(?<![\d,.])(?:19|20)\d{2}(?![\d,])')
_V9_QUANTITY = re.compile(
    r'(?<![\w.])(?P<minus>[-−–](?=[$\d(]))?(?P<open>\()?'
    r'(?:(?P<pre>\$|' + _V9_CODE + r')(?:\s?[ \t]*(?P<open3>\([ \t]*))?\s?)?(?P<open2>\()?'
    r'(?P<num>\d(?:,?\d)*+(?:\.\d++)?)(?![\d,]*\.\d)'
    r'(?P<close>\))?(?(open3)(?P<close4>[ \t]+\))?)'
    r'(?:(?P<pct>\s*(?:%|percent\b|per\s+cent\b))|(?P<pp>\s*percentage\s+points?\b)|(?P<bps>\s*(?:basis\s+points?|bps)\b))?'
    r'(?P<close2>\))?'
    r'(?:(?P<scale>\s*(?:(?i:thousands?|millions?|billions?|trillions?|bn|mn)|MM)\b)|(?P<letter>\s?[KMB]\b))?'
    r'(?P<close3>\))?'
    r'(?:\s+(?:(?P<nation>Canadian|Australian|Hong\s+Kong|New\s+Zealand|Singapore|Taiwan(?:ese)?|U\.S\.|US)\s+)?'
    r'(?P<post>' + _V9_CODE + r'|dollars?|euros?|sterling|yen)\b)?')
_V9_PER = re.compile(r'\s*(?:per|a|each)\s+(?:diluted\s+|basic\s+|common\s+)*(?:share|unit|ADS)\b', re.I)
_V9_DECLARED = re.compile(r'\bin\s+(?:thousands|millions|billions)\b', re.I)
_V10_PER_BEFORE = re.compile(r'\bper\s+(?:diluted\s+|basic\s+|common\s+)*(?:share|unit|ADS)\b', re.I)
_V10_EXCEPT = re.compile(r'\bexcept\b[^)\n]*', re.I)  # "(in millions, except share and per share data)"
_V10_COUNT = re.compile(r'\b(?:shares|units|ADSs)\b', re.I)
_V9_UP = re.compile(r'\b(?:increas\w*|rose|ris(?:e|es|ing)|grew|grow\w*|higher|up|gain(?:s|ed)?|improv\w*)\b', re.I)
_V9_DOWN = re.compile(r'\b(?:decreas\w*|declin\w*|fell|fall(?:s|ing)?|lower\w*|dropp?\w*|reduc\w*|down)\b', re.I)
_V9_NEGATIVE = re.compile(r'\b(?:loss(?:es)?|decreas\w*|declin\w*|outflows?|used\s+in|deficits?|negative|lower\w*|'
                          r'reduc\w*|expenses?|charges?|impairments?|write-?downs?)\b', re.I)
_V9_CLAUSE = re.compile(r'[;!?]|\.(?=\s|$)|,\s+(?:and|while|but|whereas)\b')


def _v9_text(value):
    value = unicodedata.normalize('NFKC', value)
    value = _V9_PREFIXED.sub(lambda m: ' ' + _V9_PREFIX_CODES[m.group(1)] + ' ', value)
    for symbol, code in _V9_SYMBOLS.items():
        value = value.replace(symbol, code)
    # Any other currency symbol keeps its own family (a code built from its code point), never the dollar's.
    return ''.join(f' XC{ord(c)} ' if unicodedata.category(c) == 'Sc' and c != '$' else c for c in value)


def _v9_quantities(text):
    """Each number in text as (value, unit, currency family or None, explicit negative, start, matched text)."""
    out = []
    for m in _V9_QUANTITY.finditer(text):
        letter = (m['letter'] or '').strip()
        currency = m['pre'] or m['post']
        if letter and not currency:
            letter = ''  # a single letter is a scale only on a currency amount (a currency sign, then 1.2B)
        scale = (m['scale'] or '').strip() or letter
        unit = ('%' if m['pct'] else 'pp' if m['pp'] else 'bps' if m['bps'] else _V9_SCALES.get(scale.lower(), ''))
        nation = re.sub(r'\s+', ' ', m['nation'] or '').lower()
        family = None if not currency else (_V9_NATIONS[nation] if nation and m['post'] and m['post'].lower().startswith('dollar')
                                            else _V9_FAMILY.get(currency.lower(), currency.lower()))
        negative = bool(m['minus'] or ((m['open'] or m['open2']) and (m['close'] or m['close2'] or m['close3']))
                        or (m['open3'] and (m['close'] or m['close4'])))
        end = m.end() if (unit in _V9_SCALES.values() or currency or unit) else m.end('num') + len(m['close'] or '')
        out.append((m['num'].replace(',', ''), unit, family, negative, m.start(), text[m.start():end].strip()))
    return out


def _v10_per_before(text):
    """Whether text before an amount says it is per-share: the phrase, with no share or unit count before it."""
    m = _V10_PER_BEFORE.search(_V10_EXCEPT.sub(' ', text))
    return bool(m) and not _V10_COUNT.search(_V10_EXCEPT.sub(' ', text)[:m.start()])


def _v10_per_share(text, at, token):
    """Whether the amount at ``at`` is per-share: "per share" after it (v9), or in its row label before it (v10).

    A row label is the text before the first tab of a tab-split row that holds the amount; prose has none."""
    if _V9_PER.match(text, at + len(token)):
        return True
    row = text[text.rfind('\n', 0, at) + 1:at]
    return '\t' in row and _v10_per_before(row.split('\t', 1)[0])


def _v9_direction(text, at):
    clause = _V9_CLAUSE.split(text[max(0, at - 160):at])[-1]
    words = ' '.join(clause.split()[-6:])
    up, down = bool(_V9_UP.search(words)), bool(_V9_DOWN.search(words))
    return 'up' if up and not down else 'down' if down and not up else None


def numeric_findings_v11(text, evidence=''):
    """v11's findings for one item: [{'rule', 'reason', 'token'}] in text order (empty when it passes).

    N3: no cited occurrence of the number with the same unit (for an amount: in no currency or scale form, and for a
    bare amount in a scale-declared table: in no form but a rate). N6: every cited occurrence of the number carries the
    opposite direction word."""
    _residual, contained, _monetary = _v8_spans(_v9_text(text))
    cited = _v9_text(re.sub(r'\[[PF]\d+\]', ' ', evidence))
    occurrences = [(q, cited) for q in _v9_quantities(cited)]
    words = set(re.findall(r'\b(?:' + '|'.join(_V9_WORDS) + r')\b', cited.lower()))
    declared = bool(_V9_DECLARED.search(cited))
    from stock_mates.research import report_planner_led_writer as historical
    found = []
    normalized = re.sub(r'\[[PF]\d+\]', '', unicodedata.normalize('NFKC', _v9_text(text)))
    for original in re.split(r'(?<=[!?])\s+|(?<=\.)\s+(?=[A-Z])', normalized):
        for m in _V9_WORD_AMOUNT.finditer(original):
            phrase, scale = m.group(1).lower(), m.group(2).lower()
            spelled = r'[-\s]+'.join(re.escape(w) for w in re.split(r'[-\s]+', phrase))
            forms = [rf'(?<![\w-]){spelled}\s+{scale}s?\b']
            if _v9_word_value(phrase) is not None:
                forms.append(rf'(?<![\d.,]){_v9_word_value(phrase)}\s+{scale}s?\b')
            if not any(re.search(f, cited, re.I) for f in forms):
                found.append(dict(rule='N3', reason='numeric_token_not_in_cited_evidence', token=m.group()))
    for sentence in contained:
        for value, unit, family, negative, at, token in _v9_quantities(sentence):
            same_value = [(q, src) for q, src in occurrences if q[0] == value]
            same_unit = [(q, src) for q, src in same_value if q[1] == unit]
            # A cited rate (%, pp, bps) never states an amount from a scale-declared table.
            amount_value = [q for q, _ in same_value if q[1] not in ('%', 'pp', 'bps')]
            per_item = bool(_V9_PER.match(sentence, at + len(token)) or family is not None
                            and _v10_per_before(_V9_CLAUSE.split(sentence[max(0, at - 160):at])[-1]))
            after = sentence[at + len(token):]
            monetary = bool(historical._AMOUNT_NOUN_V5.search(sentence) or historical._CURRENCY_NAME.search(sentence)
                            or '$' in sentence or re.search(r'\b(?:backlog|expenses?|grants?)\b', sentence, re.I))
            following = re.match(r'\s*([A-Za-z]+)', after)
            amount_shaped = (',' in token or '.' in token or len(value) >= 3) and not (
                re.match(r'\s?[-/]', after) or re.search(r'[-/]\s?$', sentence[:at])
                or (following and following.group(1).lower() not in _V9_FOLLOWERS))
            counted = bool(not amount_shaped or historical._ATTRIBUTIVE_NOUN_V6.match(after)
                           or historical._nonmonetary_quantity(after) or _V9_YEAR.fullmatch(token))
            if family is None and unit == '' and declared and monetary and not per_item and not counted:
                if not amount_value:
                    found.append(dict(rule='N3', reason='numeric_token_not_in_cited_evidence', token=token))
                continue
            if family is not None:
                if unit == '' and declared and not per_item:
                    if not amount_value:
                        found.append(dict(rule='N3', reason='numeric_token_not_in_cited_evidence', token=token))
                    continue
                matched = [(q, src) for q, src in same_unit if q[2] == family]
                if not matched:
                    loose = [q for q, _ in same_value if q[2] is not None or q[1] in _V9_SCALES.values()]
                    if not (loose or same_unit):
                        found.append(dict(rule='N3', reason='numeric_token_not_in_cited_evidence', token=token))
                    continue
            else:
                matched = [(q, src) for q, src in same_unit if q[2] is None or unit]
                if matched and all(q[2] is not None for q, _ in matched):
                    continue  # v10's R1 (a dropped currency) is not checked
                if not matched and unit == '' and value.isdigit() and int(value) < len(_V9_WORDS) \
                        and _V9_WORDS[int(value)] in words:
                    continue
                if not matched:
                    # A scaled amount needs its number cited in a currency or scale form (a spaced parenthesis before
                    # the scale word included), or bare in a scale-declared table: a rate, note number, duration or
                    # undeclared bare number is no support.
                    stated = [q for q, src in same_value
                              if q[2] is not None or q[1] in _V9_SCALES.values() or q[1] == '' and (
                                  declared or _V9_SCALE_AFTER.match(src, q[4] + len(q[5])))]
                    if not (unit in _V9_SCALES.values() and stated):
                        found.append(dict(rule='N3', reason='numeric_token_not_in_cited_evidence', token=token))
                    continue
            # v10's scale and sign refusals (N5) are not checked; such a token is not direction-checked either.
            if (per_item and declared and unit == ''
                    and not any(_v10_per_share(src, q[4], q[5]) for q, src in matched)):
                continue
            if negative and not any(q[3] for q, _ in matched):
                continue
            if (not negative and all(q[3] for q, _ in matched)
                    and not _V9_NEGATIVE.search(_V9_CLAUSE.split(sentence[max(0, at - 160):at])[-1])):
                continue
            direction = _v9_direction(sentence, at)
            if direction:
                cited_directions = [_v9_direction(src, q[4]) for q, src in matched]
                if all(d is not None and d != direction for d in cited_directions):
                    found.append(dict(rule='N6', reason='direction_contradicts_cited_evidence', token=token))
    return found


def numeric_violations_v11(text, evidence=''):
    """numeric_check-shaped v11 violations: one per rule that fires, in rule order."""
    rules = {f['rule']: f['reason'] for f in reversed(numeric_findings_v11(text, evidence))}
    return [dict(rule=rule, reason=rules[rule]) for rule in ('N3', 'N6') if rule in rules]


# #1608 (N7, writer-claim-withholding.v6): a bare "$" amount, with no scale word or per-share or per-unit phrase after it
# and no per-share phrase before it in its own sentence, whose digits appear in the body of a cited row that has a notes scale caption
# (``notes_caption``) and no ``scale``. Such a passage's amounts may be in thousands or millions that its own text never
# states, so the sentence is withheld; it is never converted, and a row's own scale (S11 or N1) always wins.
_N7_AMOUNT = re.compile(r'\$\s?(\d[\d,]*(?:\.\d+)?)(?!\d)')
_N7_SCALE_AFTER = re.compile(r'\s*\)?\s*(?:(?:thousand|million|billion|trillion)s?\b|(?:k|m|mn|bn|b)\b)', re.I)
_N7_PER_AFTER = re.compile(r'\s*(?:per|a|each|/)\s*(?:diluted\s+|basic\s+|common\s+)*(?:share|unit|ADS)\b', re.I)
_N7_NUMBER = re.compile(r'(?<![\d.,])\d[\d,]*(?:\.\d+)?(?![\d])')
NOTES_SCALE_REASON = 'bare_amount_under_notes_scale_caption'


def _n7_digits(value):
    return value.replace(',', '').rstrip('.')


def notes_scale_findings(text, rows):
    """N7's findings for one claim against its cited rows: [{'rule', 'reason', 'token'}] in text order."""
    governed = [r['body'] for r in rows if r.get('notes_caption') and not r.get('scale')]
    if not governed:
        return []
    copied = {_n7_digits(m.group()) for body in governed for m in _N7_NUMBER.finditer(body)}
    found = []
    for m in _N7_AMOUNT.finditer(text):
        tail = text[m.end():m.end() + 40]
        before = re.split(r'(?<=[.!?])\s+', text[max(0, m.start() - 160):m.start()])[-1]  # its own sentence only
        if (_N7_SCALE_AFTER.match(tail) or _N7_PER_AFTER.match(tail) or _v10_per_before(before)
                or _n7_digits(m.group(1)) not in copied):
            continue
        found.append(dict(rule='N7', reason=NOTES_SCALE_REASON, token=m.group()))
    return found


def notes_scale_violations(text, rows):
    return [dict(rule='N7', reason=NOTES_SCALE_REASON)] if notes_scale_findings(text, rows) else []


def _cutoff_end(value):
    """The last instant of an ISO date, in the canonical UTC form evidence cutoffs use."""
    from datetime import date, datetime, time, timezone
    from stock_mates.research.canonical import format_canonical_utc_timestamp_v1
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Use an ISO evidence cutoff date YYYY-MM-DD.")
    return format_canonical_utc_timestamp_v1(datetime.combine(date.fromisoformat(value), time.max, timezone.utc))


# Question admission (moved from the report library, #1289).
_CUTOFF = re.compile(r"\b(?:source cutoff:\s*|(?:sources|evidence|filings)\s+(?:on or before|reported by)\s+)(\d{4}-\d{2}-\d{2})(?![\w:+-])", re.I)
_TEMPORAL = r"(?=\d|[A-Za-z]+\s+\d|today\b|tomorrow\b|yesterday\b|last\b|next\b)"
_MARKER = re.compile(
    r"\b(?:source cutoff|(?:"
    r"(?:sources|evidence|filings|information)\s+(?:(?:published|available|reported|disclosed|dated)\s+)?|"
    r"(?:reported|disclosed|published)\s+)"
    r"(?:on or before|no later than|as[- ]of|before|by|through)\s*:?\s*" + _TEMPORAL + r")\b",
    re.I,
)
_SOURCE = re.compile(r"\b(?:only|exclusively|restricted to|limited to)\s+(?:use\s+)?(.+?)\s+(?:sources?|filings?|evidence)\b", re.I)
_NEUTRAL_MARKER = r"(?:only|exclusively|restricted to|limited to)"
_NEUTRAL_SELECTED = re.compile(
    rf"(?:use {_NEUTRAL_MARKER}|{_NEUTRAL_MARKER}(?: use)?) the selected (reports?)", re.I,
)


def admit_question(question: str, reports: list) -> dict:
    """Whole-report restrictions only (the Library's rule, #1289): a question naming an evidence cutoff or a source set
    the selected reports do not satisfy as a whole clarifies. ``reports``: {evidence_cutoff, forms, source_ids} each."""
    question = " ".join(question.split())
    receipt = {"schema_version": "report-library-restriction.v1", "outcome": "ready", "cutoff": None, "source_ids": [], "forms": []}
    def clarify():
        return {**receipt, "outcome": "clarification", "reason": "Use a global ISO evidence cutoff and select reports satisfying the entire restriction."}
    markers, matches = list(_MARKER.finditer(question)), list(_CUTOFF.finditer(question))
    if markers:
        if len(markers) != 1 or len(matches) != 1 or matches[0].start() != markers[0].start():
            return clarify()
        match = matches[0]
        prefix = re.split(r"[;.!?\n]", question[:match.start()])[-1].strip(" ,:")
        if not re.fullmatch(r"(?:(?:please\s+)?(?:use|using|with|from)(?:\s+only)?|only)?", prefix, re.I):
            return clarify()
        if re.split(r"[;.!?\n]", question[match.end():])[0].strip(" ,:"):
            return clarify()
        try:
            receipt["cutoff"] = _cutoff_end(match[1])
        except ValueError:
            return clarify()
        if any(r["evidence_cutoff"] > receipt["cutoff"] for r in reports):
            return clarify()
    original = _admit_sources(question, reports, receipt.copy())
    if original["outcome"] == "ready":
        # Saved turns bind this complete receipt, not just its schema/outcome.
        return original
    clauses = re.split(r"([.;])", question)
    changed = False
    # Only complete clauses ending with a period/semicolon can be neutral.
    for index in range(0, len(clauses) - 1, 2):
        neutral = _NEUTRAL_SELECTED.fullmatch(clauses[index].strip())
        if neutral and (neutral[1].casefold() == "reports" or len(reports) == 1):
            clauses[index] = " "
            changed = True
    if changed:
        corrected = _admit_sources("".join(clauses), reports, receipt.copy())
        if corrected["outcome"] == "ready":
            return corrected
    return original


def _admit_sources(question: str, reports: list, receipt: dict) -> dict:
    """Apply the existing whole-selection source grammar to the supplied text."""
    def clarify():
        return {**receipt, "outcome": "clarification", "reason": "Use a global ISO evidence cutoff and select reports satisfying the entire restriction."}
    for match in _SOURCE.finditer(question):
        requested = match[1].strip().casefold()
        forms = re.findall(r"\b10-[kq]\b", requested)
        if forms and re.fullmatch(r"10-[kq](?:\s*(?:and|or|,)\s*10-[kq])*", requested):
            receipt["forms"] = sorted(set(f.upper() for f in forms))
            if any(not r["forms"] or not set(r["forms"]) <= set(receipt["forms"]) for r in reports):
                return clarify()
        elif requested in {sid for r in reports for sid in r["source_ids"]}:
            receipt["source_ids"] = [requested]
            if any(not r["source_ids"] or set(r["source_ids"]) != {requested} for r in reports):
                return clarify()
        else:
            return clarify()
    # Remaining explicit source selectors are not guessed by a model.
    if re.search(r"\b(?:sources?|filings?|evidence)\s+(?:only|from|restricted|limited)\b", question, re.I):
        return clarify()
    return receipt
