from django.db.models import Func


class BinaryText(Func):
    """SQL Server requires the collation name as a bare, fixed SQL token."""

    arity = 1
    template = '(%(expressions)s COLLATE Latin1_General_100_BIN2)'
