"""Write a complete projection per round trip on SQL Server (compatibility >=130)."""
import json
from decimal import Decimal
from functools import lru_cache

from django.db import connection, transaction

from ..models import ShareholderSnapshot


def supported(run):
    if connection.vendor != 'microsoft':
        return False
    if not hasattr(run, '_snapshot_openjson'):
        with connection.cursor() as cursor:
            cursor.execute('SELECT compatibility_level FROM sys.databases WHERE database_id=DB_ID()')
            row = cursor.fetchone()
        run._snapshot_openjson = bool(row and int(row[0]) >= 130)
    return run._snapshot_openjson


@lru_cache(maxsize=16)
def statement(model, enriched):
    # All identifiers and SQL types come from the portal models. Use MAX for
    # strings so an oversized value fails at INSERT rather than being clipped.
    quote = connection.ops.quote_name
    fields = [f for f in model._meta.concrete_fields if not f.primary_key and
              f.name not in ('calculation', 'chunk', 'mode', 'dataset', 'sequence', 'payload')]
    types = {'PositiveIntegerField':'int', 'IntegerField':'int', 'BooleanField':'bit',
             'CharField':'nvarchar(max)', 'DateField':'date'}
    schema = []
    for i, field in enumerate(fields):
        kind = field.get_internal_type()
        sql_type = (f'decimal({field.max_digits},{field.decimal_places})'
                    if kind == 'DecimalField' else types[kind])
        schema.append(f"{quote(field.column)} {sql_type} '$[{i}]'")
    columns = ', '.join(quote(f.column) for f in fields)
    values = ', '.join('d.' + quote(f.column) for f in fields)
    # The premium publisher adds annual eligibility to its in-memory copy.
    # Preserve the immutable archive while writing that enriched payload.
    source = 'CAST(%s AS nvarchar(max))' if enriched else 's.[payload]'
    sql = f"""
    INSERT INTO {quote(model._meta.db_table)}
        ([calculation_id], [chunk_id], [mode], [dataset], [sequence], [payload], {columns})
    SELECT s.[calculation_id], s.[id], s.[mode], s.[dataset], s.[sequence], j.[value], {values}
    FROM {quote(ShareholderSnapshot._meta.db_table)} AS s
    CROSS APPLY OPENJSON({source}) AS j
    INNER HASH JOIN OPENJSON(CAST(%s AS nvarchar(max))) WITH ({', '.join(schema)}) AS d
        ON d.[position] = CONVERT(int, j.[key])
    WHERE s.[id] = %s AND j.[type] = 5;
    IF @@ROWCOUNT <> %s THROW 50108, N'Incomplete snapshot projection', 1;
    """
    return sql, tuple(f.name for f in fields)


def encode(value):
    if isinstance(value, Decimal):
        # Scientific notation such as 1E-18 is not a decimal literal in SQL.
        return format(value, 'f')
    return value.isoformat()


def insert(model, chunk, rows, enriched):
    sql, keys = statement(model, enriched)
    matrix = [[row.get(key) for key in keys] for row in rows]
    params = [json.dumps(matrix, ensure_ascii=False, default=encode, allow_nan=False,
                         separators=(',', ':')), chunk.pk, len(matrix)]
    if enriched:
        params.insert(0, json.dumps(chunk.payload, ensure_ascii=False, allow_nan=False,
                                    separators=(',', ':')))
    with transaction.atomic(savepoint=False), connection.cursor() as cursor:
        cursor.execute(sql, params)
        # SQLMoreResults also surfaces errors after the INSERT row count.
        while cursor.nextset():
            pass
