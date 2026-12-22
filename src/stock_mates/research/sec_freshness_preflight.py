"""Pure SEC freshness preflight: official filing freshness versus local readiness.

Callers supply the official metadata (``SecEdgarProvider.fetch_recent_filing_metadata``)
and the local readiness state. This module never reads storage and never calls
a provider, acquisition or processing code; it only returns exact typed
requirements for later bounded stages to consume.
"""
from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from stock_mates.research.canonical import canonical_json_digest_v1, parse_canonical_utc_timestamp_v1 as timestamp
from stock_mates.research.report_pool_freshness import MAX_ENTRIES

POLICY = 'sec-freshness-preflight.v1'

Cik = Annotated[str, StringConstraints(pattern=r'^[0-9]{10}$')]
Accession = Annotated[str, StringConstraints(pattern=r'^[0-9]{10}-[0-9]{2}-[0-9]{6}$')]
Sha256 = Annotated[str, StringConstraints(pattern=r'^[0-9a-f]{64}$')]
Step = Literal['admission', 'extraction', 'v3_membership']
State = Literal['ready', 'missing_raw', 'retained_unprocessed', 'after_cutoff', 'wrong_issuer',
                'unsupported_form', 'identity_conflict', 'metadata_incomplete']
DEFAULT_FORMS = ('10-K', '10-K/A', '10-Q', '10-Q/A')
# The forms a preflight may name; reports request 10-K/10-Q only (#1145), the acquire-exact CLI may add 8-Ks.
FORMS = frozenset({*DEFAULT_FORMS, '8-K', '8-K/A'})
_KIND_ORDER = ('acquire_raw', 'process', 'prepare_index', 'prepare_financial_observations')


class _Model(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)


def _canonical_time(value):
    if value is not None:
        timestamp(value)
    return value


def _iso_date(value):
    if value is not None and date.fromisoformat(value).isoformat() != value:
        raise ValueError('date is not ISO')
    return value


class PreflightRequestV1(_Model):
    cik: Cik
    cutoff: str
    forms: tuple[str, ...] = DEFAULT_FORMS
    source_policy_id: Literal['sec-edgar.public-data']

    @field_validator('cik')
    @classmethod
    def _nonzero(cls, value):
        if int(value) == 0:
            raise ValueError('cik is zero')
        return value

    @field_validator('cutoff')
    @classmethod
    def _cutoff(cls, value):
        return _canonical_time(value)

    @field_validator('forms')
    @classmethod
    def _forms(cls, value):
        if not value or not set(value) <= FORMS:
            raise ValueError('forms must be a non-empty subset of the supported forms')
        return tuple(sorted(set(value)))


class OfficialEntryV1(_Model):
    form: str
    accession: Accession
    filing_date: str
    acceptance_time: str | None
    report_date: str | None
    primary_document: str | None

    _times = field_validator('acceptance_time')(lambda cls, v: _canonical_time(v))
    _dates = field_validator('filing_date', 'report_date')(lambda cls, v: _iso_date(v))


class OfficialMetadataV1(_Model):
    """The ``fetch_recent_filing_metadata`` result, or the unavailable disclosure."""
    status: Literal['available', 'partial', 'unavailable']
    reason: str | None
    provider: str | None
    source: str | None
    cik: Cik | None
    as_of: str | None
    older_pages: bool
    oldest_listed_filing_date: str | None
    entries: tuple[OfficialEntryV1, ...] = Field(max_length=MAX_ENTRIES)

    _time = field_validator('as_of')(lambda cls, v: _canonical_time(v))
    _date = field_validator('oldest_listed_filing_date')(lambda cls, v: _iso_date(v))

    @model_validator(mode='after')
    def _unique(self):
        if len({e.accession for e in self.entries}) != len(self.entries):
            raise ValueError('duplicate accession')
        return self


class ArtifactStateV1(_Model):
    sha256: Sha256
    byte_count: int = Field(ge=0)
    media_type: str
    verified: bool


class LocalFilingStateV1(_Model):
    cik: Cik
    accession: Accession
    form: str
    acceptance_time: str | None
    primary_document: str | None
    index_artifact: ArtifactStateV1 | None
    primary_artifact: ArtifactStateV1 | None
    admitted: bool
    extracted: bool
    v3_member: bool

    _time = field_validator('acceptance_time')(lambda cls, v: _canonical_time(v))


class LocalReadinessV1(_Model):
    filings: tuple[LocalFilingStateV1, ...]
    index_status: Literal['absent', 'incompatible', 'compatible']
    financial_observations_present: bool
    retrieval_hit_count: int | None = Field(default=None, ge=0)

    @model_validator(mode='after')
    def _unique(self):
        if len({f.accession for f in self.filings}) != len(self.filings):
            raise ValueError('duplicate accession')
        return self


class ProvenanceV1(_Model):
    source: Literal['official', 'local', 'both']
    acceptance_time: str | None
    primary_document: str | None
    report_date: str | None


class FilingPreflightV1(_Model):
    accession: str
    form: str
    state: State
    provenance: ProvenanceV1


class RequirementV1(_Model):
    kind: Literal['acquire_raw', 'process', 'prepare_index', 'prepare_financial_observations']
    accession: str | None = None
    need: tuple[Literal['index', 'primary'], ...] = ()
    primary_document: str | None = None
    steps: tuple[Step, ...] = ()
    index_status: Literal['absent', 'incompatible'] | None = None


class CoverageV1(_Model):
    metadata_status: Literal['available', 'partial', 'unavailable']
    as_of: str | None
    older_pages: bool
    oldest_listed_filing_date: str | None
    anchor_accession: str | None
    window_covered: bool


class SecFreshnessPreflightV1(_Model):
    policy: Literal['sec-freshness-preflight.v1']
    request: PreflightRequestV1
    freshness: Literal['current', 'stale', 'uncertain']
    latest_local_eligible: str | None
    latest_official_eligible: str | None
    coverage: CoverageV1
    filings: tuple[FilingPreflightV1, ...]
    requirements: tuple[RequirementV1, ...]
    blocking: bool
    limitations: tuple[str, ...]
    digest: Sha256


def window_official_metadata(raw, cutoff, keep):
    """The provider's metadata with a list over the cap narrowed to the filings the preflight uses (#1140).

    Takes the raw provider result, before validation. A list within ``MAX_ENTRIES`` is returned as is. A
    longer one drops what the preflight and ``classify_pool_freshness`` drop anyway: filings older than the
    latest 10-K accepted by the cutoff, by the same entry rule. ``keep()`` names accessions held locally,
    which stay so an identity conflict on an old filing still refuses. It is read only above the cap.
    A window still over the cap, or a list with no such 10-K, raises ``inventory_capacity``.
    """
    from stock_mates.data.exceptions import FilingInventoryError
    try:
        entries = raw['entries']
        if len(entries) <= MAX_ENTRIES:
            return raw
        effective = timestamp(cutoff)
        annual = [timestamp(e['acceptance_time']) for e in entries
                  if e['form'] == '10-K' and e['acceptance_time'] is not None
                  and timestamp(e['acceptance_time']) <= effective]
        if not annual:
            raise FilingInventoryError('inventory_capacity')
        anchor = max(annual)

        def in_window(e):
            if e['acceptance_time'] is not None:
                return timestamp(e['acceptance_time']) >= anchor
            return date.fromisoformat(e['filing_date']) >= anchor.date()
        decided = [(e, in_window(e)) for e in entries]
    except FilingInventoryError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError):
        raise FilingInventoryError('response_invalid') from None
    held = set(keep())
    kept = [e for e, inside in decided if inside or e['accession'] in held]
    if len(kept) > MAX_ENTRIES:
        raise FilingInventoryError('inventory_capacity')
    return {**raw, 'entries': kept}


def _verified(artifact):
    return artifact is not None and artifact.verified


def resolve_sec_freshness(request, metadata, local):
    cutoff = timestamp(request.cutoff)
    limitations = set()
    trusted = metadata.status != 'unavailable' and metadata.cik == request.cik
    if metadata.status == 'unavailable':
        limitations.add('metadata_unavailable')
    elif not trusted:
        limitations.add('metadata_wrong_issuer')
    elif metadata.status == 'partial':
        limitations.add('metadata_partial')
    official = {e.accession: e for e in metadata.entries} if trusted else {}
    retained = {f.accession: f for f in local.filings}

    rows = {}
    for accession in sorted(set(official) | set(retained)):
        o, l = official.get(accession), retained.get(accession)
        identity = None
        if l is not None and l.cik != request.cik:
            identity = 'wrong_issuer'
        elif o is not None and l is not None and any(
                a is not None and b is not None and a != b for a, b in (
                    (o.form, l.form), (o.acceptance_time, l.acceptance_time),
                    (o.primary_document, l.primary_document))):
            identity = 'identity_conflict'
        if identity is not None and o is not None:
            limitations.add('local_identity_conflict')
        source = o or l  # official fields alone when present; local only corroborates
        rows[accession] = dict(
            o=o, l=l, identity=identity, form=source.form,
            accepted=source.acceptance_time, primary=source.primary_document)

    anchors = [(timestamp(r['accepted']), a) for a, r in rows.items()
               if r['identity'] is None and r['form'] == '10-K' and r['accepted'] is not None
               and timestamp(r['accepted']) <= cutoff]
    anchor_time, anchor = max(anchors) if anchors else (None, None)
    if anchor is None:
        limitations.add('no_annual_anchor')
    covered = anchor is not None and anchor in official
    if anchor is not None and not covered:
        limitations.add('window_not_covered')

    filings, requirements = [], []
    for accession, r in rows.items():
        o, l, accepted = r['o'], r['l'], r['accepted']
        state = r['identity']
        if state is None:
            if anchor_time is None:
                continue
            if accepted is not None:
                if timestamp(accepted) < anchor_time:
                    continue
            elif o is not None and date.fromisoformat(o.filing_date) < anchor_time.date():
                continue
            if accepted is None:
                state = 'metadata_incomplete'
            elif timestamp(accepted) > cutoff:
                state = 'after_cutoff'
            elif r['form'] not in request.forms:
                state = 'unsupported_form'
            else:
                if trusted and o is None:
                    limitations.add('local_not_in_official_metadata')
                state, requirement = _readiness(o, l, accession, r['primary'])
                if requirement is not None:
                    requirements.append(requirement)
        filings.append(FilingPreflightV1(
            accession=accession, form=r['form'], state=state,
            provenance=ProvenanceV1(
                source='both' if o and l else 'official' if o else 'local', acceptance_time=accepted,
                primary_document=r['primary'], report_date=o.report_date if o else None)))

    if local.index_status != 'compatible':
        requirements.append(RequirementV1(kind='prepare_index', index_status=local.index_status))
    if not local.financial_observations_present:
        requirements.append(RequirementV1(kind='prepare_financial_observations'))
    if local.retrieval_hit_count == 0:
        limitations.add('retrieval_empty_not_acquisition')
    requirements.sort(key=lambda q: (_KIND_ORDER.index(q.kind), q.accession or ''))

    local_ready = [(timestamp(rows[f.accession]['accepted']), f.accession) for f in filings
                   if f.state == 'ready' and rows[f.accession]['l'] is not None]
    official_eligible = [(timestamp(e.acceptance_time), a) for a, e in official.items()
                         if anchor_time is not None and e.acceptance_time is not None
                         and anchor_time <= timestamp(e.acceptance_time) <= cutoff
                         and e.form in request.forms]
    latest_local = max(local_ready)[1] if local_ready else None
    latest_official = max(official_eligible)[1] if official_eligible else None
    incomplete = any(f.state == 'metadata_incomplete' for f in filings)
    freshness = ('uncertain' if anchor is None or not covered or incomplete
                 or limitations & {'local_identity_conflict', 'local_not_in_official_metadata'}
                 else 'current' if latest_local is not None and latest_local == latest_official
                 else 'stale')
    body = dict(
        policy=POLICY, request=request, freshness=freshness, latest_local_eligible=latest_local,
        latest_official_eligible=latest_official,
        coverage=CoverageV1(
            metadata_status=metadata.status, as_of=metadata.as_of, older_pages=metadata.older_pages,
            oldest_listed_filing_date=metadata.oldest_listed_filing_date, anchor_accession=anchor,
            window_covered=covered),
        filings=tuple(filings), requirements=tuple(requirements), blocking=bool(requirements),
        limitations=tuple(sorted(limitations)))
    digest = canonical_json_digest_v1(
        'stock-mates.sec-freshness-preflight.v1',
        SecFreshnessPreflightV1.model_construct(digest='0' * 64, **body).model_dump(mode='json', exclude={'digest'}))
    return SecFreshnessPreflightV1(digest=digest, **body)


def _readiness(o, l, accession, primary):
    """State and requirement for one eligible filing; reuse only verified artifacts."""
    need = tuple(name for name, artifact in (('index', l.index_artifact if l else None),
                                              ('primary', l.primary_artifact if l else None))
                 if not _verified(artifact))
    if not need:
        steps = tuple(step for step, done in (('admission', l.admitted), ('extraction', l.extracted),
                                              ('v3_membership', l.v3_member)) if not done)
        if not steps:
            return 'ready', None
        return 'retained_unprocessed', RequirementV1(kind='process', accession=accession, steps=steps)
    if o is None or ('primary' in need and primary is None):
        return 'metadata_incomplete', None
    return 'missing_raw', RequirementV1(
        kind='acquire_raw', accession=accession, need=need,
        primary_document=primary if 'primary' in need else None)
