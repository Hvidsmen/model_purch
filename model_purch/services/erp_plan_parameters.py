from pathlib import Path
from datetime import date
import math
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from ..conns import connect_database
from ..models import PGGoods, ScenarioModel, ScenarioPlanSales
from ..goods_identity import planning_group_key

SQL = (Path(__file__).resolve().parents[1] / 'sql' / 'erp_plan_parameters.sql').read_text(encoding='utf-8')


def attached_sources(scenario):
    return list(dict.fromkeys(name.strip() for name in ScenarioPlanSales.objects.filter(scenario_model=scenario).order_by('pk').values_list('name', flat=True) if name.strip()))


def parameter_sources(scenario):
    """The end-stock plan is the unit-cost/volume reference, not the bridge year."""
    return list(dict.fromkeys(name.strip() for name in ScenarioPlanSales.objects.filter(
        scenario_model=scenario, flag_order_in_purch=True).order_by('pk').values_list('name',flat=True) if name.strip()))


def parameter_period(scenario):
    return max(scenario.date_start_plan,date(scenario.date_end_plan.year,1,1)), scenario.date_end_plan


def update_parameters(scenario, sources=None, connector=None):
    use_attached = sources is None
    if use_attached:
        sources = parameter_sources(scenario)
    sources = list(dict.fromkeys(str(value).strip() for value in sources if str(value).strip()))
    if not sources or len(sources) > 100 or any(len(value) > 255 for value in sources):
        raise ValidationError('В сценарии закупок должны быть указаны от 1 до 100 непустых планов продаж. Отметьте план для расчёта стока на конец года в настройках сценария.')
    quantity_sources = attached_sources(scenario) if use_attached else sources
    if len(quantity_sources)>100 or any(len(value)>255 for value in quantity_sources):
        raise ValidationError('В сценарии закупок допускается не более 100 планов с названием до 255 символов.')
    plan_start, plan_end = parameter_period(scenario)
    connection, cursor = (connector or connect_database)('vm-dwh', 'DataWH')
    try:
        connection.timeout = 120
        statement = SQL.replace('/*SCENARIOS*/', ','.join('?' for _ in sources)).replace('/*QUANTITY_SCENARIOS*/', ','.join('?' for _ in quantity_sources))
        cursor.execute(statement, str(scenario.date_start_plan), str(scenario.date_end_plan), str(plan_start), str(plan_end), *sources, *quantity_sources)
        totals = {}
        fields = ['plan_ddp_usd', 'plan_volume', 'plan_quantity',
                  'stock_ddp_usd', 'stock_volume', 'stock_quantity',
                  'fact_ddp_usd', 'fact_volume', 'fact_quantity']
        for group, *raw in cursor.fetchall():
            if len(raw) not in (9,10,11):
                raise ValidationError('Запрос должен вернуть план, сток и факт с количествами.')
            key = planning_group_key(group or '')
            numbers = [Decimal(str(value)) if value is not None else None for value in raw[:9]]
            parameter_quantity = Decimal(str(raw[9])) if len(raw)>=10 and raw[9] is not None else None
            volume_quantity = Decimal(str(raw[10])) if len(raw)==11 and raw[10] is not None else None
            if volume_quantity is not None and (not volume_quantity.is_finite() or volume_quantity <= 0):
                raise ValidationError('Количество для планового объёма должно быть положительным.')
            if parameter_quantity is not None and (not parameter_quantity.is_finite() or parameter_quantity <= 0):
                raise ValidationError('Количество эталонного плана должно быть положительным.')
            if any(value is not None and not value.is_finite() for value in numbers):
                raise ValidationError('В плане, стоке или факте есть некорректные значения.')
            if any(numbers[index] is not None and numbers[index] <= 0 for index in (2, 5, 8)):
                raise ValidationError('Количество плана, стока и факта должно быть положительным.')
            aggregate = totals.setdefault(key, [[None, Decimal(0)] for _ in fields])
            for index, value in enumerate(numbers):
                if value is None:
                    continue
                total = aggregate[index]
                if index in (2, 5, 8):
                    total[0] = (total[0] or Decimal(0)) + value
                else:
                    quantity_index = (index // 3) * 3 + 2
                    quantity = numbers[quantity_index]
                    if index < 2 and len(raw)>=10:
                        quantity = parameter_quantity
                    if index==1 and len(raw)==11:
                        quantity=volume_quantity
                    if index < 2 and quantity is None:
                        quantity = numbers[5]  # Plan parameters fall back to stock.
                    if quantity is None:
                        raise ValidationError('Для расчёта DDP и объёма отсутствует количество.')
                    total[0] = (total[0] or Decimal(0)) + value * quantity
                    total[1] += quantity
        values = {}
        for key, aggregate in totals.items():
            values[key] = [None if total is None else float(total if index in (2, 5, 8) else total / weight)
                           for index, (total, weight) in enumerate(aggregate)]
        if any(value is not None and not math.isfinite(value) for row in values.values() for value in row):
            raise ValidationError('В плане, стоке или факте есть слишком большие значения.')
    finally:
        connection.close()
    if not values:
        raise ValidationError('В выбранных планах, остатках и фактических продажах нет групп с положительным количеством. Существующие значения сохранены.')
    with transaction.atomic():
        locked = ScenarioModel.objects.select_for_update().get(pk=scenario.pk)
        if (locked.date_start_plan, locked.date_end_plan) != (scenario.date_start_plan, scenario.date_end_plan):
            raise ValidationError('Период сценария изменился во время загрузки. Повторите обновление.')
        if use_attached and (parameter_sources(locked) != sources or attached_sources(locked) != quantity_sources):
            raise ValidationError('Планы продаж сценария изменились во время загрузки. Повторите обновление.')
        goods = list(PGGoods.objects.filter(scenario_plan=locked))
        matched = 0
        for good in goods:
            if not (good.planning_group or '').strip():continue
            pair = values.get(good.planning_group_key)
            for field, value in zip(fields, pair if pair else [None] * len(fields)):
                setattr(good, field, value)
            matched += pair is not None
        PGGoods.objects.bulk_update(goods, fields, batch_size=500)
        locked.erp_sales_plan_sources = sources
        locked.plan_parameters_loaded_at = timezone.now()
        locked.save(update_fields=['erp_sales_plan_sources', 'plan_parameters_loaded_at'])
    return matched, len(goods) - matched
