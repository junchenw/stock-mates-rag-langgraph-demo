from __future__ import annotations


from sqlalchemy import text


def func_sqlite_version():
    return text("sqlite_version()")
