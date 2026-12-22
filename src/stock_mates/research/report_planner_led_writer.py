"""Strict narrative writer and deterministic, explicit-period financial lines."""
from datetime import date
import json
import re
import unicodedata

from pydantic import ValidationError

from stock_mates.analysis.report_quality import CANONICAL_ENGLISH_DISCLAIMER
from stock_mates.financials.periods import own_period_rows
from stock_mates.research.canonical import canonical_json_bytes_v1
from stock_mates.research.prompts import answer_has_safety_issues
from stock_mates.research.report_planner_led import expand_candidates
from stock_mates.research.report_source_first_financial import (
    verify_scoped_observations, financial_evidence, financial_citation_id,
)


_EXEMPT = re.compile(r'\bFY\d{4}\b|\bQ[1-4]\b|\b(?:19|20)\d{2}\b|\b(?:10-[KQ]|8-K)(?:/A)?\b'
                     r'|\bItem\s+\d+(?:\.\d+|[A-Z])?\b', re.I)
_NUMBER_WORD = (r'(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|'
                r'thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|'
                r'twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred)')
# Pinned recognition vocabulary, not a live registry or universal language
# detector. Code recognition requires a nearby amount, with bounded intervening
# qualifiers, rather than treating an issuer name elsewhere as a currency.
# Unicode Sc covers
# symbols known to this Python Unicode database, including compatibility forms.
_CURRENCY_CODES = (
    'AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BOV BRL BSD BTN BWP BYN BZD '
    'CAD CDF CHE CHF CHW CLF CLP CNY COP COU CRC CUC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP '
    'GBP GEL GHS GIP GMD GNF GTQ GYD HKD HNL HRK HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS '
    'KHR KMF KPW KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK '
    'MXN MXV MYR MZN NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR '
    'SBD SCR SDG SEK SGD SHP SLE SLL SOS SRD SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS '
    'UAH UGX USD USN UYI UYU UYW UZS VED VES VND VUV WST XAF XAG XAU XBA XBB XBC XBD XCD XDR XOF '
    'XPD XPF XPT XSU XUA YER ZAR ZMW ZWL ZWG BTC ETH USDC USDT'
).split()
_CODE = r'(?:'+'|'.join(_CURRENCY_CODES)+r')'
_AMOUNT = r'(?:[+\-]?\d[\d,.]*|\b'+_NUMBER_WORD+r'\b)'
_CURRENCY_CODE_TOKEN = re.compile(r'(?<![a-z])'+_CODE+r'(?![a-z])',re.I)
_ORDINARY_CODE_WORDS = frozenset({'all','try','top','cup','pen','mad','gel','bob'})
_CURRENCY_CONTEXT = re.compile(r'\b(?:currenc(?:y|ies)|financ(?:e|ed|ing)|fund(?:s|ing)|'
    r'costs?|prices?|priced|paid|payments?|payable|proceeds|consideration|borrowing|loans?|'
    r'debt|cash|money|monetary|amounts?|total(?:ed|led)?|worth|valu(?:e|ed|ation))\b',re.I)
_CURRENCY_NAME = re.compile(
    r'\b(?:dollars?|euros?|yen|yuan|renminbi|sterling|pounds?|francs?|kronor|kron[ae]r?|krónur|'
    r'korun[ay]?|z[lł]ot(?:y|ys|ych)|rubles?|roubles?|hryvnias?|rupees?|rupiah|taka|baht|ringgit|'
    r'pesos?|reais|bol[ií]vars?|bol[ií]vares|bolivianos?|soles|guaran[ií](?:s|es)?|quetzals?|quetzales|'
    r'col[oó]n(?:es)?|balboas?|lempiras?|c[oó]rdobas?|florins?|guilders?|denars?|dinars?|dirhams?|'
    r'riyals?|rials?|shekels?|shillings?|kwacha|kwanzas?|cedis?|naira|ariary|birr|pula|dalasi|'
    r'dobras?|leones?|lilangeni|emalangeni|loti|maloti|ouguiya|gourdes?|vatu|talas?|pa[’\']?anga|'
    r'tugriks?|tögrög|tenge|soms?|somoni|manats?|lari|leks?|drams?|nakfa|rufiyaa|riel|kyat|'
    r'afghanis?|patacas?|kina|cents?|centavos?|pence|pennies|satang|fils)\b',re.I)
_CONTEXT_AMOUNT = re.compile(r'(?<!\w)'+_AMOUNT+r'(?!\w)',re.I)
_CODE_GLUE = r'[\s:(),-]*(?:(?:about|approximately|roughly|nearly|around|at least|at most|up to|in|of)\s+)?'
_CODE_AFTER = re.compile(r'^'+_CODE_GLUE+_AMOUNT,re.I)
_CODE_BEFORE = re.compile(_AMOUNT+_CODE_GLUE+r'$',re.I)
_RS_AMOUNT = re.compile(r'(?<![a-z])rs\.?\s*'+_AMOUNT,re.I)
_NONMONETARY_UNIT = re.compile(r'(?:%|percent\b|(?:users?|employees?|workers?|engineers?|people|persons?|'
    r'customers?|processors?|plants?|stores?|sites?|contracts?|documents?|pianos?|transactions?|'
    r'miners?|nodes?|animals?|children|points?|units?|regions?|feeds?|facilities|vehicles?|hours?|minutes?|seconds?|'
    r'days?|weeks?|months?|years?|meters?|metres?|kilometers?|kilometres?|cm|km|feet|foot|'
    r'inches|yards?|miles?|cubic\s+(?:feet|meters?|metres?))\b)',re.I)
_QUANTITY_MODIFIERS = (r'(?:(?!(?:a|per|each|for|on|in|of|after|before|cash|money|quid|'
    r'grand|bitcoin|bucks?)\b)[a-z][\w-]*\s+){0,2}')
_MONEY_BEFORE = re.compile(r'\b(?:paid|paying|payments?|spent|spends?|spending|costs?|priced?|worth|'
    r'financ(?:ing|e|ed)|funding|cash|capex|proceeds|consideration|borrow(?:ed|ing)|loans?|debt|'
    r'charged|bought|purchased|sold|raised)\s*'
    r'(?:(?:was|were|is|are|of|at|for|about|approximately|roughly|nearly|around|totaled|totalled|'
    r'reached|up to|amounted to)\s+){0,3}$',re.I)
_MONEY_AFTER = re.compile(r'^(?:in\s+cash|paid|spent|owed|payable)\b',re.I)
_CLAUSE_END = re.compile(r'[;!?]|\.(?=\s|$)')


def _nonmonetary_quantity(tail):
    """Typed quantity immediately after an amount, including ambiguous scales."""
    tail=tail.lstrip()
    if re.match(r'mm\b',tail) or re.match(r'MM\s+(?:long|wide|thick|high)\b',tail):
        return True
    tail=re.sub(r'^(?:lakhs?|crores?|MM|grand|bitcoins?|bucks?)\s+','',tail,flags=re.I)
    return bool(re.match(_QUANTITY_MODIFIERS+_NONMONETARY_UNIT.pattern,tail,re.I))


def _contextual_money(text):
    # Explicit restrictions above remain independent of these local rules.
    if _RS_AMOUNT.search(text):
        return True
    for code in _CURRENCY_CODE_TOKEN.finditer(text):
        before=text[max(0,code.start()-48):code.start()]
        after=text[code.end():code.end()+64]
        following=_CODE_AFTER.search(after)
        if not following and not _CODE_BEFORE.search(before):
            continue
        if code.group().casefold() in _ORDINARY_CODE_WORDS:
            if following and _nonmonetary_quantity(after[following.end():]):
                continue
            if not code.group().isupper() and not _CURRENCY_CONTEXT.search(before+after):
                continue
        return True
    for amount in _CONTEXT_AMOUNT.finditer(text):
        before=_CLAUSE_END.split(text[max(0,amount.start()-96):amount.start()])[-1]
        after=_CLAUSE_END.split(text[amount.end():amount.end()+96])[0].lstrip()
        if _nonmonetary_quantity(after):
            continue
        if re.match(r'bitcoins?\b',after,re.I):
            return True
        if re.match(r'(?:won|real(?![-\s]+time\b)|sol|rand)(?![-\w])',after,re.I):
            return True
        if _MONEY_BEFORE.search(before) or _MONEY_AFTER.search(after):
            return True
        if re.match(r'(?:bucks?|quid|grand)\b',after,re.I):
            if re.match(r'bucks?\b',after,re.I) and (
                    re.search(r'\b(?:herd|deer|antelope|rabbits?|goats?)\b',before,re.I)
                    or re.match(r'bucks?\s+(?:grazed|graze|grazing)\b',after,re.I)):
                continue
            return True
    return False


def numeric_violations_v3(text, evidence=''):
    """N1/N3 retain v2 semantics; N2 requires an amount, not currency words.

    This is a bounded lexical guard. N3 establishes containment only.
    """
    # Some Sc characters normalize to letters (for example RIAL SIGN).
    # Preserve currency recognition before compatibility normalization.
    text=unicodedata.normalize('NFKC',''.join('$' if unicodedata.category(c)=='Sc' else c for c in text))
    text=_EXEMPT.sub('',re.sub(r'\[[PF]\d+\]','',text))
    number=re.compile(r'(?<!\w)[+\-]?\d[\d,]*(?:\.\d+)?')
    quantities=list(re.finditer(number.pattern+r'|\b'+_NUMBER_WORD+r'\b',text,re.I))
    nouns=re.compile(r'\b(?:fees?|prices?|costs?|consideration|payments?|revenues?|income|loss(?:es)?|'
        r'cash|debt|financing|proceeds|valuations?|dividends?|salar(?:y|ies)|compensation)\b',re.I)
    n1=False; n2=False
    for amount in quantities:
        before=_CLAUSE_END.split(text[:amount.start()])[-1]
        after=_CLAUSE_END.split(text[amount.end():])[0]
        window=' '.join(re.findall(r"[\w'-]+",before)[-4:]+re.findall(r"[\w'-]+",after)[:4])
        predicate=' '.join(re.findall(r"[\w'-]+",before)[-12:])
        if re.search(r'\b(?:revenues?|net[ -]income)\b',window,re.I):n1=True
        if nouns.search(window) or (nouns.search(predicate) and re.search(
                r'\b(?:was|were|is|are|of|totaled|totalled|reached|payable|costs?)\s*$',predicate,re.I)):
            n2=True
    # Pair names and symbols with a nearby amount, using the same bounded
    # qualifier grammar as codes. A count elsewhere does not make a currency
    # reference an amount. Codes retain their ordinary-word ambiguity guards.
    currencies=sorted([*_CURRENCY_NAME.finditer(text),*re.finditer(r'\$',text)],key=lambda m:m.start())
    for currency in currencies:
        before=text[max(0,currency.start()-48):currency.start()]
        after=text[currency.end():currency.end()+64]
        if _CODE_AFTER.search(after) or _CODE_BEFORE.search(before):n2=True
    # The historical helper also rejects bare USD/$ as N2. Preserve its
    # financial-metric branch here; v3's amount rule handles currency.
    if re.search(r'\b(?:revenues?|net income)\b\s*(?:was|of|:|totaled)\s*[+-]?\d',text,re.I):n1=True
    money_text=re.sub(r'\b(?:sold|raised)\b','transferred',text,flags=re.I)
    if (re.search(r'\b(?:thousands?|millions?|billions?|trillions?|lakhs?|crores?)\b',text,re.I)
            or re.search(r'\d[\d,.]*\s*(?:MM|mn|bn|[kmbt])\b',text,re.I)
            or re.search(r'\(\s*[+\-]?\d[\d,.]*\s*\)',text)
            or _contextual_money(money_text)):
        n2=True
    def tokens(value):
        return {m.group().replace(',','').lower() for m in number.finditer(unicodedata.normalize('NFKC',value))}
    return [dict(rule=rule,reason=reason) for rule,reason,failed in (
        ('N1','model_financial_value',n1),('N2','model_monetary_amount',n2),
        ('N3','numeric_token_not_in_cited_evidence_containment_only',not tokens(text)<=tokens(evidence))) if failed]


# Prospective span-aware exemptions. Historical v1/v2/v3 recognizers above
# retain their stored meanings, including v3's unconditional year stripping.
_EXEMPT_V4 = re.compile(
    r"\b(?:Form\s+)?(?:10-[KQ]|8-K)(?:/A)?\b|\bItem\s+\d+(?:\.\d+|[A-Z])?\b"
    r"|\b\d{10}-\d{2}-\d{6}\b|\b(?:19|20)\d{2}-\d{2}-\d{2}\b"
    r"|\bFY\s*\d{4}(?:\s*Q[1-4])?\b|\bQ[1-4]\b|\b(?:19|20)\d{2}\b", re.I)


# V5 classifies quantities in their original clause before removing exemptions.
# V1--V4 remain immutable readers for receipts carrying those policies.
_AMOUNT_NOUN_V5 = re.compile(r"\b(?:fees?|prices?|costs?|consideration|payments?|revenues?|income|loss(?:es)?|cash|debt|financing|proceeds|valuations?|dividends?|salar(?:y|ies)|compensation|amounts?)\b", re.I)
_QUALIFIER_V5 = r"(?:(?:exactly|precisely|about|approximately|roughly|nearly|around|only|just|at least|at most|up to|more than|less than|approximately equal to)\s+)*"


# Prospective sentence grammar. Historical recognizers above are unchanged.
_ATTRIBUTIVE_NOUN_V6=re.compile(r"^\s+(?:operations?|results?|reports?|filings?|disclosures?|activities|activity|performance|plans?|programs?|projects?|budgets?|outlook|guidance|business|quarters?|years?|employees?|workers?|shares?|users?|units?|customers?|vehicles?|launches|[a-z]+(?:tion|tions|ment|ments|ness))\b",re.I)
_TEMPORAL_V6=re.compile(r"\b(?:in|during|on|for|as\s+of|through|ended|ending|dated|since|from|until|by|before|after)\s*$",re.I)


# writer-claim-withholding.v6 (#1608), the only version: v5 (#1463: v4 (#1163) plus the meaning checks M1 and M4
# (report_claim_semantics) on every writer claim and limitation of a writer package with figure facts) plus N7
# (report_claim_checks.notes_scale_violations) on every writer claim, against that claim's cited rows; an N7-only item
# is outside the cap and the repair patch (notes_scale_only); a first draft whose only withheld items are N7-only is
# accepted with them withheld under a repair policy, with no repair call (#1614). The cap scales with item count (#984); a rejected claim is
# shortened to its keepable sentences when it has any (sentence_partial, #1100), recorded as partial and counted toward
# the same cap; and a kept sentence directly after a dropped one may not
# open with "the": "The approval was made on <date>" orphaned from its dropped antecedent is a fragment.
WITHHOLDING_POLICY='writer-claim-withholding.v6'
CITATION_ITEM_REASON='claim_citation_markers_invalid'
# The numeric guard's own sentence boundary (_numeric_violations, now in report_claim_checks), applied to the raw claim text.
_SENTENCE_SPLIT=re.compile(r'(?<=[!?])\s+|(?<=\.)\s+(?=[A-Z])')
# A split right after an initial or a common abbreviation may cut one sentence in two: withhold whole.
_ABBREVIATION_END=re.compile(r'(?:\b[A-Z]\.|\b(?:Inc|Corp|Co|Ltd|No|Nos|vs|approx|Mr|Mrs|Ms|Dr|St|Jr|Sr|e\.g|i\.e)\.)$')
# A sentence that leans on its predecessor is kept only with it; otherwise the claim is withheld whole.
_DEPENDENT_LEAD=re.compile(r'^\W*(?:this|these|that|those|it|its|they|their|them|such|which|however|but|excluding|'
    r'offsetting|also|in\s+addition|additionally|as\s+a\s+result|meanwhile|similarly|by\s+contrast|'
    r'in\s+contrast|otherwise|consequently|therefore|thus)\b',re.I)
# A definite reference ("The approval", "The condition") leans on its predecessor too.
_DEFINITE_LEAD=re.compile(r'^\W*the\b',re.I)


def notes_scale_only(item):
    """#1608: a withheld item whose only violations are N7. It never joins the model's repair patch or the cap: it is
    always withheld, deterministically, since the patch cannot see the hidden caption that decides its scale. A first
    draft (under a repair policy) whose only withheld items are N7-only is accepted without repair (#1614)."""
    return all(v['rule']=='N7' for v in item['violations'])


def withholding_cap(policy, items):
    if policy!=WITHHOLDING_POLICY:raise ValueError('writer_withholding_policy_invalid')
    return max(3,-(-items//8))


def sentence_partial(text, citation_ids, evidence, numeric_check, writer_safety_policy=None,
                     policy=WITHHOLDING_POLICY):
    """(kept text, dropped text) for a numeric-rejected claim, or None to withhold it whole.

    Kept sentences pass the numeric check alone; a sentence opening with a dependent word must pass and
    follow a kept predecessor, else the claim is withheld whole. A kept sentence opening with "the" right
    after a dropped one also withholds the claim whole. Together (with the claim's markers
    carried to the end) the kept sentences pass the numeric and safety checks again.
    """
    if policy!=WITHHOLDING_POLICY:
        raise ValueError('writer_withholding_policy_invalid')
    parts=[p for p in _SENTENCE_SPLIT.split(text.strip()) if p.strip()]
    if len(parts)<2 or any(_ABBREVIATION_END.search(re.sub(r'(?:\s*\[[PF]\d+\])+$','',p.rstrip())) for p in parts[:-1]):
        return None
    keep=[]
    for index,part in enumerate(parts):
        passes=not numeric_check(part,evidence)
        if _DEPENDENT_LEAD.match(part) and not (passes and index and keep[index-1]):
            # A dependent sentence stays only beside the kept sentence it leans on. Dropping it (it
            # fails) could cut a caveat from its predecessor; keeping it alone would orphan it.
            return None
        if passes and index and not keep[index-1] and _DEFINITE_LEAD.match(part):
            return None  # kept alone it would be a fragment of the dropped sentence
        keep.append(passes)
    if not any(keep) or all(keep):
        return None
    kept=' '.join(p for p,k in zip(parts,keep) if k)
    missing=[a for a in citation_ids if f'[{a}]' not in kept]
    if missing:
        kept=kept.rstrip()+' '+''.join(f'[{a}]' for a in missing)
    if (numeric_check(kept,evidence) or set(re.findall(r'\[([^\[\]]+)\]',kept))!=set(citation_ids)
            or answer_has_safety_issues(kept+'\n\n'+CANONICAL_ENGLISH_DISCLAIMER,writer_safety_policy=writer_safety_policy)):
        return None
    return kept,' '.join(p for p,k in zip(parts,keep) if not k)


def _parse_withholding_writer(text, *, context, package, visible_limit, allow_withholding=False,
                              numeric_check, limitation_citations=False, output_model,
                              collect_rejections=False, citation_items=None, withholding_policy=WITHHOLDING_POLICY,
                              writer_safety_policy=None, date_policy=None, figure_facts=None, notes_scale_first_pass=False):
    """Validate all non-numeric properties before repair-only exclusions.

    citation_items is None outside a numeric repair. 'collect' (inspection) or a
    set of (kind, ordinal) positions (withheld by the patch) turns a per-item
    citation defect there into a withheld item that never reaches the numeric check.
    writer_safety_policy (native adaptive v2 only) selects the recorded item safety rule.
    date_policy (under repair) adds report-claim-dates.v2's D1 check to every claim: per claim, the
    check is numeric plus D1 against that claim's cited rows, for both its violations and its
    sentence-level keeps. Limitations keep the plain numeric check.
    figure_facts (a writer package's, #1463) adds M1 to every claim's check, against the claim's own citations, and
    M4 to every limitation, against the claims retained before it.
    notes_scale_first_pass (#1614, a first pass under a repair policy) accepts a draft whose only withheld items are
    N7-only, with each shortened to its keepable sentences as the repair path's re-parse would; any other withheld
    item still refuses with writer_numeric_invalid, as before.
    """
    try:
        if len(text.encode())>visible_limit:raise ValueError
        def unique(pairs):
            result={}
            for key,value in pairs:
                if key in result:raise ValueError
                result[key]=value
            return result
        generated=output_model.model_validate(json.loads(text,object_pairs_hook=unique))
        if any(not value.strip() or len(value)>2000 for value in generated.limitations):raise ValueError
    except (ValueError,TypeError,ValidationError):
        raise ValueError('writer_schema_invalid') from None
    from stock_mates.research.report_pool_direct_writer import cited_rows
    from stock_mates.research.report_claim_checks import notes_scale_violations
    passages=cited_rows(package)
    from stock_mates.research.report_planner import context_need_ids
    topics=context_need_ids(context)
    if citation_items=='collect' and not collect_rejections:raise ValueError('writer_repair_code_invalid')
    if date_policy is not None:
        from stock_mates.research.report_claim_checks import date_violations
        from stock_mates.research.report_claim_dates import POLICY as DATES_POLICY
        if date_policy!=DATES_POLICY:raise ValueError('writer_repair_code_invalid')
    cap=withholding_cap(withholding_policy,len(generated.claims)+len(generated.limitations))
    def tolerated(kind,ordinal):
        return citation_items=='collect' or citation_items is not None and (kind,ordinal) in citation_items
    defective=set()
    for ordinal,claim in enumerate(generated.claims,1):
        if (len(set(claim.citation_ids))!=len(claim.citation_ids)
                or not set(claim.citation_ids)<=set(passages)
                or set(re.findall(r'\[([^\[\]]+)\]',claim.text))!=set(claim.citation_ids)):
            if not tolerated('claim',ordinal):raise ValueError('writer_citation_invalid')
            defective.add(('claim',ordinal))
        if len(set(claim.topic_ids))!=len(claim.topic_ids) or not set(claim.topic_ids)<=topics:
            raise ValueError('writer_topic_invalid')
    for ordinal,value in enumerate(generated.limitations,1):
        if limitation_citations and not set(re.findall(r'\[([^\[\]]+)\]',value))<=set(passages):
            if not tolerated('limitation',ordinal):raise ValueError('writer_citation_invalid')
            defective.add(('limitation',ordinal))
    if any(answer_has_safety_issues(t+'\n\n'+CANONICAL_ENGLISH_DISCLAIMER,writer_safety_policy=writer_safety_policy)
           for t in [*(c.text for c in generated.claims),*generated.limitations]):
        raise ValueError('writer_safety_invalid')
    claims=[];limitations=[];withheld=[]
    citation=[dict(rule='citation',reason=CITATION_ITEM_REASON)]
    for ordinal,claim in enumerate(generated.claims,1):
        if ('claim',ordinal) in defective:
            withheld.append(dict(ordinal=ordinal,section=claim.section,text=claim.text,violations=[dict(v) for v in citation]))
            continue
        evidence='\n'.join(passages[i]['body']+'\n'+passages[i]['context'] for i in claim.citation_ids)
        rows=[passages[i] for i in claim.citation_ids]
        # N7 (#1608): a bare amount copied from a caption-governed notes row with no scale is withheld, never converted.
        check=lambda text,evidence,rows=rows:[*numeric_check(text,evidence),*notes_scale_violations(text,rows)]
        if date_policy is not None:
            check=lambda text,evidence,base=check,rows=rows:[*base(text,evidence),*date_violations(text,rows)]
        if figure_facts is not None:
            from stock_mates.research.report_claim_semantics import claim_findings, violations as meaning
            check=lambda text,evidence,base=check,ids=tuple(claim.citation_ids):[
                *base(text,evidence),*meaning(claim_findings(text,figure_facts,ids))]
        violations=check(claim.text,evidence)
        partial=(sentence_partial(claim.text,claim.citation_ids,evidence,check,writer_safety_policy,withholding_policy)
                 if violations and (allow_withholding or notes_scale_first_pass) and not collect_rejections else None)
        if partial:
            claims.append({**claim.model_dump(mode='json'),'text':partial[0]})
            withheld.append(dict(ordinal=ordinal,section=claim.section,text=partial[1],violations=violations,partial=True))
        elif violations:
            withheld.append(dict(ordinal=ordinal,section=claim.section,text=claim.text,violations=violations))
        else:claims.append(claim.model_dump(mode='json'))
    for ordinal,value in enumerate(generated.limitations,1):
        if ('limitation',ordinal) in defective:
            withheld.append(dict(ordinal=ordinal,section='limitations',text=value,violations=[dict(v) for v in citation]))
            continue
        cited=re.findall(r"\[([PF]\d+)\]",value) if limitation_citations else []
        evidence="\n".join(passages[i]["body"]+"\n"+passages[i]["context"] for i in cited)
        violations=numeric_check(value,evidence)
        if figure_facts is not None:
            from stock_mates.research.report_claim_semantics import limitation_findings, violations as meaning
            violations=[*violations,*meaning(limitation_findings(value,figure_facts,[c['text'] for c in claims]))]
        if violations:withheld.append(dict(ordinal=ordinal,section='limitations',text=value,violations=violations))
        else:limitations.append(value)
    counted=sum(not notes_scale_only(w) for w in withheld)
    if withheld and not collect_rejections and (
            not (allow_withholding or notes_scale_first_pass and not counted) or counted>cap):
        raise ValueError('writer_numeric_invalid')
    result = dict(claims=claims,limitations=limitations,
                  withholding={'policy':withholding_policy,'items':withheld})
    if date_policy is not None:result['withholding']['dates']=date_policy
    result['resolutions'] = [r.model_dump(mode='json') for r in generated.resolutions]
    return result


def target_financials(records, *, issuer, cik, cutoff, target, revenue_policy=None):
    """The quarter lines under canonical concept labels (#875); filing captions are not shown (#1107)."""
    if target is None:
        # #1129: no verified quarter. Callers allow this only under financial period v5, which states the gap.
        verify_scoped_observations(tuple(records),issuer=issuer,cik=cik,cutoff=cutoff)
        result={'target':None,'selected':{'revenues':None,'net_income':None},'later_observation_ids':[],
                'lines':[],'evidence':[],'limitations':[]}
        return result
    try:
        if set(target)!={'period_start','period_end'}:
            raise ValueError
        start,end=(date.fromisoformat(target[k]) for k in ('period_start','period_end'))
        if start>end or (end-start).days not in range(69,111) or end>date.fromisoformat(cutoff[:10]):
            raise ValueError
    except (ValueError,TypeError,KeyError):
        raise ValueError('financial_target_invalid') from None
    rows=verify_scoped_observations(tuple(records),issuer=issuer,cik=cik,cutoff=cutoff)
    from stock_mates.research.report_source_first_financial import (
        TOTAL_REVENUE_POLICY,revenue_priority,qualify_revenue_line,canonical_financial_statement,
    )
    if revenue_policy not in {None,TOTAL_REVENUE_POLICY}:
        raise ValueError('financial_revenue_policy_invalid')
    own=own_period_rows(rows)
    selected={metric:max((r for r in own if r.metric==metric
        and r.schema_version=='quarterly_fundamental_observation.v1'
        and r.period_start==start and r.period_end==end
        and (metric != 'revenues' or revenue_policy != TOTAL_REVENUE_POLICY
             or revenue_priority(r,revenue_policy)>0)),
        key=lambda r:((revenue_priority(r,revenue_policy)if revenue_policy else 0),r.filed_date,r.observation_id),
        default=None) for metric in ('revenues','net_income')}
    result = {'target':target,'selected':{m:r.observation_id if r is not None else None for m,r in selected.items()},
        'later_observation_ids':[r.observation_id for r in rows if r.period_end>end],
        'lines':[canonical_financial_statement(r) for r in selected.values() if r is not None],
        'evidence':[{'citation_id':financial_citation_id(r),**financial_evidence(r)}
                    for r in selected.values() if r is not None],
        'limitations':[f'financial_target_unavailable:{m}:{start.isoformat()}:{end.isoformat()}'
                       for m,r in selected.items() if r is None]}
    if revenue_policy is not None:
        result['lines']=[qualify_revenue_line(row,line,revenue_policy)
            for row,line in zip((r for r in selected.values()if r is not None),result['lines'],strict=True)]
    return result


ANNUAL_FINANCIAL_POLICY = 'report-financial-annual-lines.v1'
ANNUAL_SECTION_POLICIES = frozenset({'report-section-writer.adaptive.v2'})


def select_annual_financials(records, *, issuer, cik, cutoff, policy, revenue_policy=None):
    """Latest full-year results and their same-filing predecessor; independent of the quarter target."""
    from datetime import timedelta
    from decimal import Decimal
    from stock_mates.research.report_source_first_financial import (
        TOTAL_REVENUE_POLICY, revenue_priority, annual_comparison_evidence, annual_financial_evidence,
    )
    from stock_mates.research.report_source_first_financial import CANONICAL_LABELS
    from stock_mates.research.report_financial_comparatives import _MONTHS
    if policy != ANNUAL_FINANCIAL_POLICY:
        raise ValueError('financial_annual_policy_invalid')
    revenue_policy = revenue_policy or TOTAL_REVENUE_POLICY
    rows = [row for row in verify_scoped_observations(tuple(records), issuer=issuer,cik=cik,cutoff=cutoff)
            if row.schema_version == 'annual_fundamental_observation.v1'
            and row.period_end <= date.fromisoformat(cutoff[:10])]
    latest = max((row.period_end for row in rows), default=None)
    result = dict(selected={},lines=[],evidence=[],comparisons={'lines':[],'evidence':[]},limitations=[])
    for metric in ('revenues','net_income'):
        candidates = [row for row in rows if row.period_end == latest and row.metric == metric
                      and (metric != 'revenues' or revenue_priority(row,revenue_policy)>0)]
        rank = lambda row: (revenue_priority(row,revenue_policy) if metric == 'revenues' else 0,
                            row.filed_date,row.form_type == '10-K/A',row.accession_number)
        best = max((rank(row) for row in candidates), default=None)
        candidates = [row for row in candidates if rank(row) == best]
        current = (min(candidates,key=lambda row:row.observation_id) if candidates
                   and len({(row.period_start,Decimal(json.loads(row.observation_json)['value'])) for row in candidates}) == 1 else None)
        prior = None
        if current is not None:
            candidates = [row for row in rows if row.metric == metric
                and (row.taxonomy,row.tag,row.unit,row.accession_number) ==
                    (current.taxonomy,current.tag,current.unit,current.accession_number)
                and current.period_start == row.period_end + timedelta(days=1)
                and 364 <= (current.period_end-row.period_end).days <= 371]
            if candidates and len({(r.period_start,r.period_end,Decimal(json.loads(r.observation_json)['value'])) for r in candidates}) == 1:
                prior = min(candidates,key=lambda row:row.observation_id)
        result['selected'][metric] = {'current':current.observation_id if current else None,
                                      'prior':prior.observation_id if prior else None}
        for which,row in [('current',current),('prior',prior)]:
            if row is None:
                result['limitations'].append(f'Verified {which} fiscal-year {metric.replace("_"," ")} is unavailable or conflicting.')
                continue
            item = {**annual_financial_evidence(row),'citation_id':financial_citation_id(row)}
            end = _MONTHS[row.period_end.month-1] + ' ' + str(row.period_end.day) + ', ' + str(row.period_end.year)
            result['lines'].append(f"Reported {CANONICAL_LABELS[row.tag]} for the fiscal year ended {end}: "
                                   f"{item['value']} {item['unit']}. [{item['citation_id']}]")
            result['evidence'].append(item)
        if current is not None and prior is not None:
            comparison = annual_comparison_evidence(current,prior)
            if comparison is None:
                result['limitations'].append(f'Fiscal-year {metric.replace("_"," ")} percentage change is not meaningful with non-positive inputs.')
            else:
                result['comparisons']['evidence'].append(comparison)
                result['comparisons']['lines'].append(
                    f"Calculated {CANONICAL_LABELS[current.tag]} year-over-year change for the fiscal year ended "
                    f"{current.period_end.isoformat()} versus {prior.period_end.isoformat()}: "
                    f"{comparison['value']}%. [{comparison['citation_id']}]")
    return result


def annual_receipt_bound(records):
    # At most four amounts and two calculations, including their two retained inputs,
    # duplicated in report, native claims, citations and view. This is a forecast, not a cap increase.
    return 32 * len(canonical_json_bytes_v1(list(records))) + 64 * 1024


# report-financial-period.v5 (#1129), the only version since #1185. When the annual report is newer than the quarter
# target, the stale quarter block is omitted (#1091) and the 10-K's fiscal-year key metrics replace the quarter's
# (#1096); the segment block shows the quarter's segment lines or, with the quarter omitted, the 10-K's fiscal-year
# segment and geographic lines (#1001, #1098). The report's own 10-Q/10-K filings newer than the figures shown are
# named beside the period those figures are from; the omission line names the latest quarter WITH verified figures;
# and no quarter target is a report from filing text with that gap stated (never a refusal).
FINANCIAL_PERIOD_POLICY = 'report-financial-period.v5'
FINANCIAL_PERIOD_POLICIES = frozenset({FINANCIAL_PERIOD_POLICY})
_NAMED_FILINGS = 4  # each line names at most this many filings, so it stays bounded


def period_filings(sources):
    """The report's own original 10-K and 10-Q filings and their period ends."""
    return [{'form': s.metadata.form, 'report_date': str(s.metadata.report_date)[:10]}
            for s in sources if s.metadata.form in {'10-K', '10-Q'} and s.metadata.report_date is not None]


_SAME_PERIOD_DAYS = 7  # a 52/53-week period end and its filing's calendar report date name one period


def _without_figures(filings, form, after):
    """Period ends of the report's filings of ``form`` that end more than a week after ``after``."""
    from datetime import date
    shown = date.fromisoformat(after)
    return sorted({f['report_date'] for f in filings if f['form'] == form
                   and (date.fromisoformat(f['report_date']) - shown).days > _SAME_PERIOD_DAYS})


def _period_gap_line(form, ends, shown):
    kind = 'quarterly' if form == '10-Q' else 'fiscal-year'
    period = 'period' if form == '10-Q' else 'fiscal year'
    named = ends[:_NAMED_FILINGS]
    dates = (named[0] if len(named) == 1 else ', '.join(named[:-1]) + ' and ' + named[-1])
    if len(ends) > len(named):
        dates += f' and {len(ends) - len(named)} later filing(s)'
    subject = (f'the Form {form} for the {period} ended' if len(ends) == 1
               else f'the Form {form} filings for the {period}s ended')
    tail = (f'the {kind} figures shown are for the {period} ended {shown}.' if shown is not None
            else f'no {kind} figures are shown.')
    return f'No verified {kind} figures are available for {subject} {dates}; {tail}'


def _apply_financial_period_v5(financial, filings):
    if not isinstance(filings, list) or any(
            not isinstance(f, dict) or set(f) != {'form', 'report_date'} for f in filings):
        raise ValueError('financial_period_policy_invalid')
    annual = financial['annual']
    current = {v['current'] for v in annual['selected'].values() if v.get('current') is not None}
    annual_end = max((e['period_end'] for e in annual['evidence'] if e.get('observation_id') in current),
                     default=None) if current else max((e['period_end'] for e in annual['evidence']), default=None)
    lines = []
    if financial['target'] is None:
        if financial['lines'] or financial['evidence']:
            raise ValueError('financial_period_policy_invalid')
        empty = dict(lines=[], evidence=[], limitations=[])
        result = {**financial}
        for key in ('key_metrics', 'comparatives'):
            if key in result:
                result[key] = {**empty, 'selected': {m: None for m in result[key]['selected']}}
        if 'segments' in result:
            result['segments'] = {**empty, 'selected': {}, 'basis': 'none'}
        lines.append('No verified quarterly figures are available; quarterly figures, key metrics and segment '
                     'lines are omitted.')
        period = dict(policy=FINANCIAL_PERIOD_POLICY, quarter_omitted=True)
    else:
        result = _with_geography(financial)
        period = dict(result['period'])
        stale = 'is newer than the latest reported quarter (ended '
        if period['quarter_omitted']:
            if len(period['limitations']) != 1 or period['limitations'][0].count(stale) != 1:
                raise ValueError('financial_period_policy_invalid')  # the omission wording drifted; never mislabel
            lines.append(period['limitations'][0].replace(
                stale, 'is newer than the latest quarter with verified figures (ended '))
        elif period['limitations']:
            raise ValueError('financial_period_policy_invalid')
        target_end = financial['target']['period_end']
        newer = _without_figures(filings, '10-Q', target_end)
        if newer:
            lines.append(_period_gap_line('10-Q', newer, None if period['quarter_omitted'] else target_end))
    if annual_end is not None:
        newer = _without_figures(filings, '10-K', annual_end)
        if newer:
            lines.append(_period_gap_line('10-K', newer, annual_end))
    return {**result, 'period': {**period, 'limitations': lines}}


def apply_financial_period(financial, policy, filings=None):
    """Omit quarter lines, comparatives and key metrics older than the annual lines; show the fiscal-year key
    metrics and segment lines instead; name the report's own newer filings. ``filings`` are the report's own
    periodic filings (:func:`period_filings`)."""
    if policy not in FINANCIAL_PERIOD_POLICIES or 'annual' not in financial or filings is None:
        raise ValueError('financial_period_policy_invalid')
    return _apply_financial_period_v5(financial, filings)


def _with_geography(financial):
    """The segment block, with the omission line naming geographic lines too (#1098)."""
    result = _with_segments(financial)
    period = dict(result['period'])
    if period['quarter_omitted']:
        shown = (', quarterly key metrics and quarterly segment lines are omitted; key metrics and segment '
                 'lines are shown for the fiscal year.')
        if len(period['limitations']) != 1 or not period['limitations'][0].endswith(shown):
            raise ValueError('financial_period_policy_invalid')  # the segment wording drifted; never mislabel
        period['limitations'] = [period['limitations'][0].removesuffix(shown)
            + ', quarterly key metrics and quarterly segment and geographic lines are omitted; key metrics, '
              'segment and geographic lines are shown for the fiscal year.']
    return {**result, 'period': period}


def _with_segments(financial):
    """The quarter's segment lines, or with the quarter omitted the 10-K's fiscal-year ones (#1001)."""
    segments = financial.get('segments')
    if not isinstance(segments, dict) or 'quarter' not in segments:
        raise ValueError('financial_period_policy_invalid')
    rest = {k: v for k, v in financial.items() if k != 'segments'}
    result = _with_fiscal_year_key_metrics(rest)
    period = dict(result['period'])
    if not period['quarter_omitted']:
        return {**result, 'segments': {**segments['quarter'], 'basis': 'quarter'}, 'period': period}
    shown = ' and quarterly key metrics are omitted; key metrics are shown for the fiscal year.'
    if 'fiscal_year' not in segments or len(period['limitations']) != 1 or not period['limitations'][0].endswith(shown):
        raise ValueError('financial_period_policy_invalid')  # the key-metric wording drifted; never mislabel
    period['limitations'] = [period['limitations'][0].removesuffix(shown)
        + ', quarterly key metrics and quarterly segment lines are omitted; key metrics and segment lines '
          'are shown for the fiscal year.']
    return {**result, 'segments': {**segments['fiscal_year'], 'basis': 'fiscal_year'}, 'period': period}


def _with_fiscal_year_key_metrics(financial):
    """An omitted quarter's key metrics give way to the 10-K's fiscal-year key metrics (#1096)."""
    if 'key_metrics' not in financial:
        raise ValueError('financial_period_policy_invalid')
    metrics = dict(financial['key_metrics'])
    annual = metrics.pop('annual', None)
    result = _omit_stale_quarter({**financial, 'key_metrics': metrics})
    period = dict(result['period'])
    if not period['quarter_omitted']:
        return {**result, 'period': period}
    if annual is None:
        raise ValueError('financial_period_policy_invalid')
    omitted = 'and key metrics are omitted.'
    if len(period['limitations']) != 1 or not period['limitations'][0].endswith(omitted):
        raise ValueError('financial_period_policy_invalid')  # the omission wording drifted; never mislabel
    period['limitations'] = [period['limitations'][0].removesuffix(omitted)
                             + 'and quarterly key metrics are omitted; key metrics are shown for the fiscal year.']
    return {**result, 'key_metrics': {**result['key_metrics'], **annual}, 'period': period}


def _omit_stale_quarter(financial):
    """The quarter block older than the annual lines is omitted (#1091); key-metric gaps are reworded."""
    if financial.get('target') is None:
        raise ValueError('financial_period_policy_invalid')
    target_end = financial['target']['period_end']
    annual_end = max((e['period_end'] for e in financial['annual']['evidence']), default=None)
    if annual_end is None or annual_end <= target_end:
        result = dict(financial)
        if 'key_metrics' in result:
            metrics = result['key_metrics']
            result['key_metrics'] = {**metrics, 'limitations': [
                line.replace(' for as of ', ' as of ').replace(' for fiscal year-to-date ', ' for the fiscal year-to-date ')
                for line in metrics['limitations']]}
        return {**result, 'period': dict(policy=FINANCIAL_PERIOD_POLICY, quarter_omitted=False, limitations=[])}
    empty = dict(lines=[], evidence=[], limitations=[])
    result = {**financial, 'lines': [], 'evidence': []}
    for key in ('key_metrics', 'comparatives'):
        if key in result:
            result[key] = {**result[key], **empty, 'selected': {m: None for m in result[key]['selected']}}
    line = (f'The annual report for the fiscal year ended {annual_end} is newer than the latest reported quarter '
            f'(ended {target_end}); quarterly figures, their prior-year comparatives and key metrics are omitted.')
    return {**result, 'period': dict(policy=FINANCIAL_PERIOD_POLICY, quarter_omitted=True, limitations=[line])}


TABLE_INTRO_COUNT_POLICY='report-table-intro-count.v1'


def withheld_notice(withheld):
    """Whole items keep the historical wording; v3 partial items are reported as shortened claims."""
    partial=sum(bool(item.get('partial')) for item in withheld)
    whole=len(withheld)-partial
    # #1463: a meaning-check withhold is never called numeric.
    meaning=any(v.get('rule','').startswith('M') for item in withheld for v in item.get('violations',()))
    policy='numeric and meaning checks' if meaning else 'numeric policy'
    if not partial:
        return f'{whole} claim(s) withheld by {policy}'
    if not whole:
        return f'{partial} claim(s) shortened by {policy}'
    return f'{whole} claim(s) withheld and {partial} claim(s) shortened by {policy}'


def compose_report(*, generated, package, financials,limitation_policy=None,topic_gaps=()):
    """The report's coverage and limitations block, then its code-printed financial lines and the disclaimer; the
    section report puts its plan sections before it (#1349: no other body is composed)."""
    def explain(value):
        if value=='candidate_pool_truncated':return 'The candidate pool omitted passages at its byte limit.'
        if value.startswith('candidate_pool_omitted:'):
            # Pool priority v8 (#1216): a trimmed must-keep kind of the latest periodic filing.
            _,kind,form=value.split(':')
            label,subject={'figure':('figure','reported figures'),'liquidity':('liquidity','liquidity'),
                           'legal':('legal','legal matters')}[kind]
            return (f'Evidence gap: the pool byte limit omitted {label} passages of the latest {form}; '
                    f'the report may understate {subject}.')
        if value=='amendment_unresolved_annual_snapshot':return 'An unresolved amendment limited evidence to the annual anchor.'
        if value=='annual_notes_unavailable':
            # Pool priority v15 (#1394): the 10-K has an Item 8 but the notes scope admitted none of its notes.
            return ("Evidence gap: the annual report's notes to the financial statements could not be read; the "
                    'report may miss annual note topics such as debt, legal matters, segments and commitments.')
        if value.startswith('latest_topic_evidence_omitted:'):return 'The most recent evidence could not be packed for topic '+value.split(':')[-1]+'.'
        if value.startswith('table_intro_unavailable:'):return 'The structural table introduction is unavailable for '+value.split(':')[-1]+'.'
        if value.startswith('table_headers_omitted:'):return 'Some native table header context was omitted for '+value.split(':')[1]+'.'
        return value
    withheld=generated.get('withholding',{}).get('items',[])
    package_limits=package['limitations']
    if limitation_policy is not None:
        if limitation_policy!=TABLE_INTRO_COUNT_POLICY:raise ValueError('report_limitation_policy_invalid')
        intros={v.split(':',1)[1]for v in package_limits if v.startswith('table_intro_unavailable:')}
        package_limits=[v for v in package_limits if not v.startswith('table_intro_unavailable:')]
        if intros:package_limits.append(f'The structural table introduction is unavailable for {len(intros)} passages.')
    limitations=list(dict.fromkeys([*generated['limitations'],
        *financials.get('key_metrics', {}).get('limitations', []),
        *financials.get('derived', {}).get('limitations', []),
        *financials.get('comparatives', {}).get('limitations', []),
        *financials.get('annual', {}).get('limitations', []),
        *financials.get('period', {}).get('limitations', []),
        *financials.get('segments', {}).get('limitations', []),
        *financials.get('picked', {}).get('limitations', []),
        *([withheld_notice(withheld)] if withheld else []),
        *(explain(v) for v in package_limits),
        *(f'No evidence was packed for topic {t}.' for t in topic_gaps),
        *(f"Topic {o['topic']}: {o['bundle_count']} {o['role']} bundles omitted "
          + ('because required context was outside the pool.' if o['reason']=='dependency_outside_pool' else 'at the package byte limit.') for o in package['omissions']),
        *(f"Unreviewed evidence omitted: {s['form']} {s['accession']}, {s['section']} ({s['bytes']} serialized bytes)." for s in package['unreviewed_sections']),
        f"Evidence selection: {package['label']}; unreviewed passages may contain material qualifications.",
        *(f"Verified {metric.replace('_',' ')} is unavailable for {financials['target']['period_start']} through {financials['target']['period_end']}."
          for metric,identity in financials['selected'].items()
          if identity is None and not financials.get('period',{}).get('quarter_omitted'))]))
    text='Coverage and limitations\n'+'\n'.join('- '+line for line in limitations)
    # Same-filing prior-year comparatives (#980) follow the current-quarter lines.
    lines=[*financials['lines'],*financials.get('comparatives',{}).get('lines',[])]
    lines += financials.get('annual',{}).get('lines',[]) + financials.get('annual',{}).get('comparisons',{}).get('lines',[])
    if lines:
        text+='\n\n'+'\n'.join(lines)
    if financials.get('key_metrics', {}).get('lines'):
        text+='\n\n'+'\n'.join(financials['key_metrics']['lines'])
    if financials.get('derived', {}).get('lines'):
        text+='\n\n'+'\n'.join(financials['derived']['lines'])
    if financials.get('segments', {}).get('lines'):
        text+='\n\n'+'\n'.join(financials['segments']['lines'])
    return {'answer_text':text+'\n\n'+CANONICAL_ENGLISH_DISCLAIMER,'limitations':limitations,
            'claims':generated['claims'],'financials':financials}


def pick_line_sections(picked, *, report_plan, metric_needs):
    """{section id or None: pick-driven figure lines} (#1286, #1292): each line goes under the first plan section that
    lists its metric need ID (``metric_needs``: {metric pick ID: need ID}); a line no section lists goes in one
    trailing group (None)."""
    if not picked or not picked['lines']:
        return {}
    out = {}
    for line, item in zip(picked['lines'], picked['evidence'], strict=True):
        need = metric_needs.get(item['figure_id'])
        section = next((s['id'] for s in report_plan['sections'] if need in s['needs']), None)
        out.setdefault(section, []).append(line)
    return out


def compose_section_report(*, generated, package, financials, report_plan, context, metric_needs,
                           limitation_policy=None, component_retention=None, report_coverage=None,
                           notice_grouping=None):
    """The report text: the structure plan's sections with their claims, pick lines and writer-declared question
    statuses, then the coverage and limitations block. Topic gaps come from the research context."""
    from stock_mates.research.report_component_retention import checked_questions
    from stock_mates.research.report_pool_direct_writer import depth_record, not_covered_line
    checked = checked_questions(component_retention)
    generated = {**generated, 'limitations': [
        'Narrative evidence only, excluding separately appended verified financial figures: ' + line
        for line in generated['limitations']]}
    # #1398: covered needs that no delivered claim covers; one visible line only for high-priority sections.
    depth = depth_record(generated, context, report_plan)
    line = not_covered_line(depth, report_plan)
    if line is not None:
        generated = {**generated, 'limitations': [line, *generated['limitations']]}
    if report_coverage is not None:
        # #1109: one attributed line per required area, first among the limitations.
        from stock_mates.research.report_coverage import coverage_lines
        generated = {**generated, 'limitations': [*coverage_lines(report_coverage), *generated['limitations']]}
    kinds = {n['id']: n['kind'] for n in context['needs']}
    base = compose_report(generated=generated, package=package, financials=financials,
                          limitation_policy=limitation_policy,
                          topic_gaps=[g for g in context['gaps'] if kinds[g] in ('code', 'question')])
    shown = [c['text'] for c in generated['claims']]
    if notice_grouping is not None:
        # #1163: display only; the stored claims keep each notice.
        from stock_mates.research.report_status_freshness import group_notice_texts
        shown = group_notice_texts(generated['claims'], notice_grouping)
    placed = pick_line_sections(financials.get('picked'), report_plan=report_plan, metric_needs=metric_needs)
    parts = []
    for section in report_plan['sections']:
        claims = [f"{c['kind'].title()}: {text}" for c, text in zip(generated['claims'], shown)
                  if c['section'] == section['id']]
        statuses = {r['question_id']: r['status'] for r in generated['resolutions'] if r['section_id'] == section['id']}
        questions = [q['question'] + ' — writer-declared ' + statuses[q['id']]
                     + ('; component check: partial (cited figures not written)'
                        if (section['id'], q['id']) in checked else '')
                     for q in section['questions']]
        parts.append(section['title'] + '\n' + '\n'.join((claims or ['No validated claims; evidence gap remains.'])
                                                         + placed.get(section['id'], []))
                     + '\n' + '\n'.join(questions))
    if placed.get(None):
        parts.append('Picked figures\n' + '\n'.join(placed[None]))
    return {**base, 'answer_text': '\n\n'.join(parts) + '\n\n' + base['answer_text'],
            'resolutions': generated['resolutions'], 'depth': depth}
