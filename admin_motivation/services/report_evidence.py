"""Request-local evidence for the administrator's read-only report check."""
from contextvars import ContextVar
from contextlib import contextmanager
from django.db import connection

_current = ContextVar('report_evidence', default=None)


def consumed(model, *, aggregate=False):
    evidence = _current.get()
    if evidence is not None:
        evidence['used'].add(model._meta.db_table)
        if aggregate:
            evidence['aggregated'].add(model._meta.db_table)


@contextmanager
def observe(tables):
    state = {key: set() for key in ('used','aggregated','read','summed')}

    def record(execute, sql, params, many, context):
        result = execute(sql, params, many, context)
        statement = sql.lower().lstrip()
        if statement.startswith('select'):
            for table in tables:
                if table in statement:
                    state['read'].add(table)
                    if 'sum(' in statement:
                        state['summed'].add(table)
        return result

    token = _current.set(state)
    try:
        with connection.execute_wrapper(record):
            yield state
    finally:
        _current.reset(token)
