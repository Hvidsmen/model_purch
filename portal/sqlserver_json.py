"""Portal SQL Server correction for mssql-django 1.8 JSON scalar lookup parameters."""
import json
from django.conf import settings


def decode_scalar_parameters(parameters):
    """JSON_VALUE returns decoded strings, not JSON escape sequences.

    Keep serialized numbers, booleans, null and containers as the backend expects.
    Only string scalars lose their JSON encoding; embedded quotes/backslashes
    remain part of the bound value. Never interpolate a value into SQL.
    """
    result = []
    for value in parameters:
        decoded = json.loads(value)
        result.append(decoded if isinstance(decoded, str) else value)
    return result


def install():
    # The normal SQLite portal neither imports nor requires mssql-django.
    if not (getattr(settings, 'PORTAL_SQLSERVER_TRIAL', False) or getattr(settings, 'PORTAL_APP_SQLSERVER', False)):
        return False
    from mssql import functions
    functions.unquote_json_rhs = decode_scalar_parameters
    return True
