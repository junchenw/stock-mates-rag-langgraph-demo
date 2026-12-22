"""`stockmates init`: create the checkout's .env from .env.example and say what to fill in (#1324).

It never asks for, writes or prints a key and never preselects a model. An existing .env is left
exactly as it is; nothing in it is read. Real environment variables still override .env.
"""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace


def _setting(field):
    return f'STOCK_MATES_{field.upper()}'


def _needs(llm_model=None, embedding_model=None):
    from stock_mates.config import required_provider_keys
    return [_setting(key) for key in required_provider_keys(
        SimpleNamespace(llm_model=llm_model, embedding_model=embedding_model))]


def guide_lines():
    """What to set, with each model's needs; no entry is marked as a default."""
    from stock_mates.config import llm_models
    from stock_mates.retrieval.dense_contracts import EMBEDDING_MODELS
    lines = ['Fill in these settings in .env (or set them in the environment):',
             '  STOCK_MATES_EXTERNAL_ARTIFACTS_ROOT  an existing absolute folder outside the repository',
             '  STOCK_MATES_SEC_USER_AGENT           "Your Name your@email" (the SEC requires a contact)',
             '  STOCK_MATES_LLM_MODEL                one of (there is no default):']
    for model in sorted(llm_models()):
        keys = _needs(llm_model=model)
        lines.append(f'    {model}' + (f'  needs {", ".join(keys)}' if keys else ''))
    lines.append('  STOCK_MATES_EMBEDDING_MODEL          one of (there is no default):')
    for model in sorted(EMBEDDING_MODELS):
        if EMBEDDING_MODELS[model].provider == 'local':
            need = 'needs a running llama-server and STOCK_MATES_LOCAL_EMBEDDING_MODEL_PATH (see docs/development/configuration.md, Local embeddings)'
        else:
            keys = _needs(embedding_model=model)
            need = f'needs {", ".join(keys)}' if keys else ''
        lines.append(f'    {model}' + (f'  {need}' if need else ''))
    lines += ['Provider keys go in .env or the environment; stockmates never asks for them.',
              'Then run: stockmates doctor']
    return lines


WINDOWS_PERMISSIONS = 'permissions are not checked on Windows (user profile ACLs)'


def posix_permissions():
    """True where file modes mean something; Windows has user profile ACLs instead (decision D3, #1357)."""
    return os.name != 'nt'


def run_init(*, checkout, env_path, say):
    """Create ``env_path`` from the checkout's .env.example when absent; returns a refusal code or None."""
    example = None if checkout is None else Path(checkout) / '.env.example'
    if example is None or not example.is_file() or env_path is None:
        return 'init_checkout_required'
    env_path = Path(env_path)
    if env_path.exists() or env_path.is_symlink():
        say(f'{env_path} already exists; it was left unchanged.')
    else:
        data = example.read_bytes()
        descriptor = os.open(env_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0), 0o600)  # never overwrites
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(data)
        say(f'Created {env_path} from .env.example (readable by you only).' if posix_permissions()
            else f'Created {env_path} from .env.example; {WINDOWS_PERMISSIONS}.')
    for line in guide_lines():
        say(line)
    return None
