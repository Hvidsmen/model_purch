"""Read only the browser payload using the web service identity."""
from contextlib import closing

import pyodbc
from django.conf import settings


def payload():
    with closing(pyodbc.connect(settings.STOCK_AGE_ODBC, timeout=15,
                                readonly=True, autocommit=True)) as connection:
        connection.timeout = 90
        record = connection.execute("SELECT [web_gzip] FROM [pln_test].[stock_age_web]").fetchone()
        return bytes(record[0]) if record and record[0] else None
