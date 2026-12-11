"""Missing sales target uses actual turnover; absent actual turnover yields 0%."""
from decimal import Decimal
import re
from django.core.exceptions import ValidationError

VERSION='missing-plan-is-actual-v1'


def inputs(plan,fact):
    fact=Decimal(str(fact or 0))
    plan=Decimal(str(plan)) if plan is not None else Decimal(0)
    if plan==0:plan=fact
    return plan,fact


def execution(plan,fact):
    plan,fact=inputs(plan,fact)
    return fact/plan if plan else Decimal(0)


def sql_ratio(fact,plan):
    return '(CASE WHEN COALESCE('+fact+',0)=0 THEN 0.0 WHEN COALESCE('+plan+',0)=0 THEN 1.0 ELSE '+fact+'/NULLIF('+plan+',0) END)'


class _Terms:
    """Recognize only plan/fact aggregates and selectors around those aggregates."""

    def __init__(self, source):
        from .pilot_formula import mask_sql
        self.source = source
        self.code = mask_sql(source)
        self.ends = {}
        stack = []
        for pos, char in enumerate(self.code):
            if char == '(':
                stack.append(pos)
            elif char == ')' and stack:
                self.ends[stack.pop()] = pos

    def skip(self, pos):
        while pos < len(self.code) and self.code[pos].isspace():
            pos += 1
        return pos

    def arguments(self, start, end):
        parts = []
        pos = begin = start
        while pos < end:
            if self.code[pos] == '(' and pos in self.ends:
                pos = self.ends[pos] + 1
                continue
            if self.code[pos] == ',':
                parts.append((begin, pos))
                begin = pos + 1
            pos += 1
        return parts + [(begin, end)]

    def whole(self, bounds, kind):
        start, end = bounds
        value = self.term(self.skip(start), kind)
        return value[1] if value and self.skip(value[0]) == end else None

    def term(self, start, kind):
        pos = self.skip(start)
        if pos >= len(self.code):
            return None
        if self.code[pos] == '(':
            end = self.ends.get(pos)
            if end is None:
                return None
            value = self.whole((pos + 1, end), kind)
            return (end + 1, '(' + value + ')') if value is not None else None
        call = re.match(r'(SUM|IIF|NULLIF)\s*\(', self.code[pos:], re.I)
        if not call:
            return None
        opening = pos + call.end() - 1
        end = self.ends.get(opening)
        if end is None:
            return None
        name = call[1].upper()
        args = self.arguments(opening + 1, end)
        if name == 'SUM':
            metric = 'СуммаОтгрузокUSD' if kind == 'fact' else 'СуммаПланUSD'
            column = r'(?:\[?\w+\]?\s*\.\s*)?\[?' + metric + r'(?:КварталFC)?\]?'
            body = self.code[opening + 1:end].strip()
            if re.fullmatch(column, body, re.I):
                normalized = self.source[pos:end + 1]
            elif kind == 'plan':
                legacy = re.fullmatch(r'IIF\s*\(\s*(' + column + r')\s*=\s*0\s*,\s*1\s*,\s*\1\s*\)', body, re.I)
                if not legacy:
                    return None
                normalized = 'SUM(' + legacy[1] + ')'
            else:
                return None
            tail = self.skip(end + 1)
            window = re.match(r'OVER\s*\(', self.code[tail:], re.I)
            if window:
                window_end = self.ends.get(tail + window.end() - 1)
                if window_end is None:
                    return None
                normalized += self.source[end + 1:window_end + 1]
                end = window_end
            return end + 1, normalized
        if name == 'IIF' and len(args) == 3:
            left = self.whole(args[1], kind)
            right = self.whole(args[2], kind)
            if left is not None and right is not None:
                condition = self.source[args[0][0]:args[0][1]]
                return end + 1, 'IIF(' + condition + ',' + left + ',' + right + ')'
        if name == 'NULLIF' and kind == 'plan' and len(args) == 2:
            if self.code[args[1][0]:args[1][1]].strip() == '0':
                value = self.whole(args[0], kind)
                if value is not None:
                    return end + 1, value
        return None


def patch(source):
    """Change recognized execution ratios, preserving plan amounts elsewhere."""
    terms = _Terms(source)
    edits = []
    consumed = 0
    for candidate in re.finditer(r'\b(?:SUM|IIF)\s*\(|\(', terms.code, re.I):
        start = candidate.start()
        if start < consumed:
            continue
        fact = terms.term(start, 'fact')
        if fact is None:
            continue
        slash = terms.skip(fact[0])
        if slash >= len(source) or terms.code[slash] != '/':
            continue
        plan = terms.term(terms.skip(slash + 1), 'plan')
        if plan is not None:
            edits.append((start, plan[0], sql_ratio(fact[1], plan[1])))
            consumed = plan[0]
    if not edits:
        raise ValidationError('Не найдены поддерживаемые проверки план-факта. Новое правило отсутствующего плана не применено.')
    for start, end, value in reversed(edits):
        source = source[:start] + value + source[end:]
    return source
