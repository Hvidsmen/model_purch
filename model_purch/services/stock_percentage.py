"""Read target end-of-year stock from Excel without changing stored fraction units."""
import re
from decimal import Decimal, InvalidOperation
from django.core.exceptions import ValidationError


def from_excel(value, number_format='General'):
    text = str(value).strip().replace(' ', '').replace('\u00a0', '').replace(',', '.')
    explicit_percent = text.endswith('%')
    if explicit_percent:
        text = text[:-1]
    try:
        number = Decimal(text)
        if isinstance(value, bool) or not number.is_finite() or number < 0:
            raise ValueError
        # A real Excel percentage is already a fraction (25% -> 0.25).
        # Ignore escaped/quoted literal percent signs in custom formats.
        excel_percent = '%' in re.sub(r'"[^"\n]*"|\\.', '', number_format or '')
        if explicit_percent or (not excel_percent and number > 1):
            number /= 100
        if number > 1:
            raise ValueError
        return float(number)
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationError('Остаток на конец года: введите процент от 0% до 100%.')
