"""Native structural metadata for pool packages. No evaluator or model transport."""
from collections import defaultdict
import re


def packing_structure(sources):
    """Use structural block order, never chunk ordinal, for table introductions."""
    result = {}
    for source in sources:
        chunks = source.chunks
        owners = defaultdict(set)
        for chunk in chunks:
            for span in chunk.body_source_spans:
                owners[span.block_id].add(chunk.chunk_id)
        blocks = sorted(source.document.blocks, key=lambda b: b.ordinal)
        by_id = {b.block_id:b for b in blocks}
        for chunk in chunks:
            required = set()
            for span in chunk.body_source_spans:
                required.update(owners[span.block_id])
            intro_kind = None
            if chunk.body_kind == 'table':
                cells = [by_id[s.block_id] for s in chunk.body_source_spans]
                table_ids = {b.table_block_id for b in cells}
                for table_id in sorted(table_ids):
                    table = by_id[table_id]
                    preceding = [b for b in blocks if b.ordinal < table.ordinal
                                 and b.section_id == chunk.section_id
                                 and b.kind in {'paragraph','list_item','table'}]
                    intro = preceding[-1] if preceding else None
                    if intro is not None and intro.kind != 'table' and owners[intro.block_id]:
                        required.update(owners[intro.block_id])
                        intro_kind = ('explicit_reference' if re.search(
                            r'\b(?:table|thousands?|millions?|billions?|units?|scale)\b',
                            intro.content or '', re.I) else 'adjacency_structural')
                    else:
                        intro_kind = 'table_intro_unavailable'
            required.discard(chunk.chunk_id)
            result[chunk.chunk_id] = {'requires':sorted(required), 'table_intro':intro_kind,
                'omitted_header_count':len(chunk.omitted_context_source_refs),
                'amendment_metadata':{s.metadata.accession:{'form':s.metadata.form,'acceptance_time':s.metadata.acceptance_time}
                    for s in sources if s.metadata.form==source.metadata.form+'/A'
                    and s.metadata.report_date==source.metadata.report_date
                    and s.metadata.acceptance_time>source.metadata.acceptance_time}}
    return result


