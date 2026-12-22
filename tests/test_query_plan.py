from __future__ import annotations



def test_public_stopwords_preserve_existing_query_planner_behavior() -> None:
    from stock_mates.research.query_plan import QUERY_PLAN_STOPWORDS, build_query_variants

    assert "the" in QUERY_PLAN_STOPWORDS
    assert build_query_variants(
        "Compare AAPL revenue growth and liquidity risks", symbol="AAPL"
    ) == (
        "factors risk",
        "risk",
        "compare growth liquidity revenue",
        "compare revenue",
        "compare",
        "operations results",
        "revenue",
    )




def test_substantive_terms_drop_short_tokens_stopwords_and_the_symbol() -> None:
    from stock_mates.research.query_plan import substantive_query_terms

    assert substantive_query_terms("Is AAPL up on revenue and revenue?", symbol="AAPL") == ("revenue",)


def test_ranked_query_terms_keep_every_substantive_term_in_question_order() -> None:
    """Question retrieval's lexical arm (#1501): no first-four cut, so a filler word cannot crowd out a real one."""
    from stock_mates.research.query_plan import ranked_query_terms

    assert ranked_query_terms("How much did AAPL supplier contracts change last year?", symbol="AAPL") == (
        "much", "supplier", "contracts", "change", "last", "year")
    assert ranked_query_terms("What is it?", symbol="AAPL") == ()


def test_ranked_query_terms_stop_at_the_query_contract_limits() -> None:
    from stock_mates.research.query_plan import ranked_query_terms
    from stock_mates.retrieval.document_retrieval import normalize_document_query

    short = " ".join(f"term{n:02d}" for n in range(20))
    assert ranked_query_terms(short, symbol="AAPL") == tuple(f"term{n:02d}" for n in range(16))
    long_words = tuple("w" * 18 + chr(97 + n) * 2 for n in range(16))
    kept = ranked_query_terms(" ".join(long_words), symbol="AAPL")
    assert kept == long_words[:12]
    assert len(normalize_document_query(" ".join(kept))[0].encode("utf-8")) <= 256
