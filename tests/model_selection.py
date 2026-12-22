"""The explicit model selection tests use (#1123): the product has no default model, so each test names its own."""
from stock_mates.llm.embeddings import OpenAIEmbeddingAdapter as _OpenAIEmbeddingAdapter
from stock_mates.retrieval.dense_contracts import EMBEDDING_MODELS as _EMBEDDING_MODELS
from tests.support_dense_contracts import OPENAI_PRICING as _OPENAI_PRICING

GPT = 'openai/gpt-6-luna'
HAIKU = 'anthropic/claude-haiku-5-5'
OPENAI_EMBEDDING = 'openai/text-embedding-3-small'
VOYAGE = 'local/voyage-4-nano'
QWEN = 'local/qwen3-embedding-4b'
# The two local profiles, looked up by id in the embedding catalog (#1181: the product names no model in code).
VOYAGE_PROFILE = _EMBEDDING_MODELS[VOYAGE].profile
QWEN3_PROFILE = _EMBEDDING_MODELS[QWEN].profile
OPENAI_PROFILE = _EMBEDDING_MODELS[OPENAI_EMBEDDING].profile


def models(llm=GPT, embedding=OPENAI_EMBEDDING):
    """Settings keyword arguments naming one chat model and one embedding model."""
    return {'llm_model': llm, 'embedding_model': embedding}

GPT_STAGE = {'model': 'gpt-6-luna', 'effort': 'medium', 'service_tier': 'default'}
HAIKU_STAGE = {'model': 'claude-haiku-5-5', 'effort': 'medium', 'service_tier': 'standard'}
OPENAI_EMBEDDING_STAGE = {'model': 'text-embedding-3-small', 'effort': 'none', 'service_tier': 'default'}


def pool_configuration(**overrides):
    """A report configuration naming GPT-6 Luna and OpenAI embeddings unless a stage is overridden.

    The writer parameters (#1227: v3 for every report model) come from the writer model's profile unless given; a
    writer without a profile cap gets a placeholder v3 cap, so tests of the refusals that follow can build one."""
    from stock_mates.research.report_pool_direct_writer import (PARAMETERS_V3, PoolDirectConfiguration,
                                                                writer_parameters)
    stages = {'planner': GPT_STAGE, 'writer': GPT_STAGE, 'embedding': OPENAI_EMBEDDING_STAGE, **overrides}
    model = stages['writer']['model'] if isinstance(stages['writer'], dict) else stages['writer'].model
    try:
        parameters = writer_parameters(model)
    except ValueError:
        parameters = {'parameter_policy': PARAMETERS_V3, 'max_completion_tokens': 32768, 'request_bound_bytes': 786432}
    return PoolDirectConfiguration(**{**parameters, **stages})


def openai_adapter(settings, **keywords):
    """The OpenAI embedding adapter on the approved OpenAI pricing unless a test names its own.

    The class is bound at import, so a test that patches ``embeddings.OpenAIEmbeddingAdapter`` never recurses here."""
    return _OpenAIEmbeddingAdapter(settings, **{'pricing': _OPENAI_PRICING, **keywords})
