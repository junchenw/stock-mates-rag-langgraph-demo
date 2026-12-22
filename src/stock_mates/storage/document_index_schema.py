from stock_mates.retrieval.document_index import DOCUMENT_FTS_TOKENIZER_IDENTITY


DOCUMENT_FTS_SQL = (
    "CREATE VIRTUAL TABLE document_chunk_fts USING fts5("
    "chunk_id UNINDEXED, content, "
    f"tokenize='{DOCUMENT_FTS_TOKENIZER_IDENTITY}')"
)
