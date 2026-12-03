"""Presentation workbook for team and registry reports; values are not recalculated."""
from decimal import Decimal
from tempfile import TemporaryFile
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from .reports_next_presenter import present, summary_performance

NAVY = '243650'
PURPLE = '6850C8'
PALE = 'F1EDFC'
GREY = '64748B'
NUMBER = '#,##0.00;[Red](#,##0.00);0.00'
ZERO = Decimal(0)


def workbook(kind, data, metadata, query=None, title=None):
    selected = query.getlist('period') or ['all'] if query is not None else 'all'
    display = present(kind, data, data, selected)
    if kind in ('team','registry') and data.get('minimum_plan_requested'):
        from .team_premium_rules import enrich as enrich_team_premiums
        enrich_team_premiums(display,data)
    from .catchup_visibility import columns
    show_catchup=display['show_catchup']
    currency = data['currency']
    heading = title or ('Премии команды' if kind == 'team' else 'Реестр рассчитанных премий')
    book = Workbook(write_only=True)

    def text(value):
        return ILLEGAL_CHARACTERS_RE.sub('', value)[:32767] if isinstance(value, str) else value

    def row(sheet, values, style='body', percent_columns=()):
        dark = style in ('title', 'header', 'grand')
        fill = NAVY if style in ('header', 'grand') else PALE if style == 'subtotal' else 'F7F8FC' if style == 'alternate' else None
        cells = []
        keep=getattr(sheet,'_catchup_keep',None) if len(values)==getattr(sheet,'_catchup_header_size',0) else None
        for index, value in enumerate(values):
            if keep is not None and index not in keep:continue
            cell = WriteOnlyCell(sheet, value=text(value))
            if isinstance(value, str):
                cell.data_type = 's'
            cell.font = Font(name='Calibri', size=20 if style == 'title' else 11,
                             bold=style in ('title', 'header', 'subtotal', 'grand'),
                             color=NAVY if style == 'title' else 'FFFFFF' if dark else GREY if style == 'note' else NAVY)
            if fill:
                cell.fill = PatternFill('solid', fgColor=fill)
            cell.alignment = Alignment(horizontal='right' if isinstance(value, (int, float, Decimal)) else 'left',
                                       vertical='center', wrap_text=style != 'title')
            if isinstance(value, (int, float, Decimal)):
                cell.number_format = '0' if sheet.title == 'Сводка' and index == 2 else '0.00%' if index in percent_columns else NUMBER
            if style not in ('title', 'note', 'blank'):
                cell.border = Border(bottom=Side(style='hair', color='DCE2EE'))
            cells.append(cell)
        current = getattr(sheet, '_portal_row', 0) + 1
        sheet._portal_row = current
        sheet.row_dimensions[current].height = 40 if style in ('title', 'header') else 30 if style == 'note' else 30
        sheet.append(cells)

    def sheet(name, headers, widths, subtitle, *, freeze_panes='C6'):
        ws = book.create_sheet(name)
        ws._catchup_header_size=len(headers)
        ws._catchup_keep=columns(headers,show_catchup)
        widths=[w for i,w in enumerate(widths) if i in ws._catchup_keep]
        ws.sheet_view.showGridLines = False
        ws.sheet_view.zoomScale = 90
        ws.freeze_panes = freeze_panes
        for index, width in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(index)].width = width
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.orientation = 'landscape'
        ws.page_setup.paperSize = '8'  # ISO A3, supported by write-only worksheets
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.print_title_rows = '1:5'
        ws.oddFooter.center.text = 'Страница &P из &N'
        ws.oddFooter.right.text = 'DA портал · Мотивация'
        ws.sheet_properties.outlinePr.summaryRight = False
        row(ws, [heading], 'title')
        row(ws, [subtitle], 'note')
        row(ws, ['Валюта: ' + currency + ' · Рассчитанные суммы; выплата не подтверждена'], 'note')
        row(ws, [], 'blank')
        row(ws, headers, 'header')
        return ws

    if display.get('shareholder_premium_columns'):
        premium_columns=display['shareholder_premium_columns']
        metric_headers=[column['label']+' · '+metric+', '+currency for column in premium_columns for metric in column['metrics']]
        def premium_values(cells,missing=None):
            by_code={cell['code']:{metric['label']:metric['value'] for metric in cell['metrics']} for cell in cells}
            return [by_code.get(column['code'],{}).get(label,missing) for column in premium_columns for label in column['metrics']]
    period_headers = [column['label'] for column in display['period_columns']]
    show_annual=display.get('has_annual_accrual',False)
    annual_header=['В годовую премию, '+currency] if show_annual else []
    from .annual_accrual import total as annual_total
    if kind=='registry' and display.get('shareholder_premium_columns'):
        ws=sheet('Сводка',['Подразделение','Вид мотивации','Сотрудников',*metric_headers],
                 [28,24,16,*([25]*len(metric_headers))],'Премии по выбранным периодам · до распределения',freeze_panes='D6')
        people=[{**employee,'kind':section['kind']} for section in display['team_sections'] for employee in section['rows']]
        def summary_current(items):
            arrays=[premium_values(item['shareholder_premium_cells'],missing=ZERO) for item in items]
            return [sum(values,ZERO) if all(value is not None for value in values) else None for values in zip(*arrays)]
        for branch in sorted({item['subdivision'] for item in people}):
            for section in display['team_sections']:
                items=[item for item in people if item['subdivision']==branch and item['kind']==section['kind']]
                if items:row(ws,[branch,section['kind'],len({i['author'] for i in items if not i['unallocated']}),*summary_current(items)])
        row(ws,['ИТОГО','Все выбранные подразделения',display['people'],*summary_current(people)],'grand')
    else:
        headers = ['Подразделение', 'Вид мотивации', 'Сотрудников', *period_headers, *annual_header, 'Годовая доплата', display['premium_total_label'], display['premium_possible_label'] + ', ' + currency]
        ws = sheet('Сводка', headers, [28, 24, 16, *([21] * len(period_headers)), *([28] if show_annual else []), 22, 24, 48],
                   'Итоги по каждому выбранному подразделению и общий итог по выбранным периодам', freeze_panes='D6')
        employees = display['registry_rows']
        def summary_values(items):
            people = {item['author'] for item in items if not item['unallocated']}
            periods = [sum((item['period_values'][index] or ZERO for item in items), ZERO)
                       for index in range(len(period_headers))]
            possible = [item['possible'] for item in items]
            annual=[annual_total([source for item in items for source in item['rows']])] if show_annual else []
            return [len(people), *periods, *annual,
                    sum((item['bonus'] for item in items), ZERO),
                    sum((item['total'] for item in items), ZERO),
                    sum(possible, ZERO) if possible and all(value is not None for value in possible) else None]
        for branch in sorted({item['subdivision'] for item in employees}):
            branch_rows = [item for item in employees if item['subdivision'] == branch]
            for section in display['team_sections']:
                items = [item for item in branch_rows if item['kind'] == section['kind']]
                if items:
                    row(ws, [branch, section['kind'], *summary_values(items)])
            row(ws, [branch, 'ИТОГО по подразделению', *summary_values(branch_rows)], 'subtotal')
        for section in display['team_sections']:
            row(ws, ['Все выбранные подразделения', section['kind'], section['people'], *section['period_totals'],
                     *([section.get('annual_accrual')] if show_annual else []), section['bonus'], section['total'], section['possible']], 'subtotal')
        row(ws, ['ИТОГО', 'Все выбранные подразделения', display['people'], *display['period_totals'], *([display.get('annual_accrual')] if show_annual else []), display['bonus'], display['total'], display['possible']], 'grand')
        row(ws, [], 'blank')
        row(ws, ['Итог содержит премии выбранных периодов и показанную доплату при её наличии. Начисление «В годовую премию» в этот итог не добавляется.'], 'note')
        if show_annual:row(ws, ['«В годовую премию» — начисленная годовая часть за выбранные кварталы до годового условия выплаты; отдельно в итог к выплате не добавляется. Пустое значение означает, что сохранённых данных нет.'], 'note')
        row(ws, [display['premium_possible_label']+' — сумма по выбранным периодам до применения условия выполнения плана. Начисление «В годовую премию» показано отдельно и в эту сумму не добавлено.'], 'note')
        row(ws, ['Подробности по сотрудникам — на отдельных листах. Состав директоров соответствует текущему справочнику.'], 'note')

    if kind in ('team','registry') and display.get('shareholder_premium_columns'):
        for section in display['team_sections']:
            ws=sheet(section['kind'][:31],['Подразделение','Сотрудник',*metric_headers],[26,44,*([25]*len(metric_headers))],
                     section['kind']+' · Кварталы, годовая премия, доплаты и общий итог')
            for index,employee in enumerate(section['rows']):
                row(ws,[employee['subdivision'],'Не распределено' if employee['unallocated'] else employee['author'],*premium_values(employee['shareholder_premium_cells'])],
                    'alternate' if index%2 else 'body')
            ws.auto_filter.ref='A5:'+get_column_letter(len(ws._catchup_keep))+str(max(5,ws._portal_row))
            row(ws,['ИТОГО · '+section['kind'],None,*premium_values(section['shareholder_premium_cells'])],'grand')
    else:
        for section in display['team_sections']:
            ws = sheet(section['kind'][:31], ['Подразделение', 'Сотрудник', *period_headers,
                       'Премия по расчёту', 'Годовая доплата', display['premium_total_label'], display['premium_possible_label'] + ', ' + currency, 'Статус'],
                       [26, 44, *([21] * len(period_headers)), 23, 22, 24, 48, 36],
                       section['kind'] + ' · Итоги по всем страницам отчёта')
            for index, employee in enumerate(section['rows']):
                row(ws, [employee['subdivision'], employee['author'], *employee['period_values'],
                         employee['amount'], employee['bonus'], employee['total'], employee['possible'],
                         'Не распределено' if employee['unallocated'] else 'Рассчитано; выплата не подтверждена'],
                    'alternate' if index % 2 else 'body')
            last = ws._portal_row
            ws.auto_filter.ref = 'A5:' + get_column_letter(len(ws._catchup_keep)) + str(max(5, last))
            row(ws, ['ИТОГО · ' + section['kind'], None, *section['period_totals'],
                     section['amount'], section['bonus'], section['total'], section['possible'], None], 'grand')

    ws = sheet('По периодам', ['Подразделение', 'Сотрудник', 'Вид мотивации', 'Период',
               'Валюта премии', display['premium_possible_label'] + ', ' + currency, 'Премия по расчёту', 'Годовая доплата', display['premium_total_label'], 'Пояснение'],
               [26, 44, 22, 26, 12, 48, 24, 22, 24, 62],
               'Расшифровка сумм и нулевых начислений по периодам')
    for index, item in enumerate(data['rows']):
        possible = item.get('possible')
        if possible is None:
            note = 'Нет данных о премиальной базе.'
        elif item['amount'] == 0 and possible > 0:
            note = 'База положительная, начисление нулевое. Проверьте выполнение плана, порог и поправочные коэффициенты.'
        elif possible == 0:
            note = 'Нулевая премиальная база. Проверьте отгрузки и ставки периода.'
        else:
            note = 'Рассчитано; выплата не подтверждена.'
        if item['unallocated']:
            note = 'Не распределено. ' + note
        row(ws, [item['subdivision'], item['author'], item['kind'], item['period'], item['currency'],
                 possible, item['amount'], item['bonus'], item['total'], note], 'alternate' if index % 2 else 'body')
    ws.auto_filter.ref = 'A5:'+get_column_letter(len(ws._catchup_keep)) + str(max(5, ws._portal_row))

    if display.get('has_annual_accrual'):
        quarters = [(index, column) for index, column in enumerate(display['period_columns']) if column['code'] != '5']
        if quarters:
            ws = sheet('В годовую по кварталам', ['Подразделение', 'Сотрудник', 'Вид мотивации',
                       *[column['code'] + ' кв. · В годовую премию' for _, column in quarters],
                       'Итого за выбранные кварталы', 'Валюта премии'],
                       [26, 44, 22, *([26] * len(quarters)), 30, 12],
                       'Годовая часть отгрузок квартала с годовым коэффициентом · До проверки годового условия выплаты')
            for section in display['team_sections']:
                for employee in section['rows']:
                    row(ws, [employee['subdivision'], employee['author'], section['kind'],
                             *[employee['period_cells'][index]['annual_accrual'] for index, _ in quarters],
                             employee['annual_accrual'], currency])
                row(ws, ['ИТОГО · ' + section['kind'], None, section['kind'],
                         *[section['period_summary_cells'][index]['annual_accrual'] for index, _ in quarters],
                         section['annual_accrual'], currency], 'subtotal')
            row(ws, ['ИТОГО', None, None,
                     *[display['period_cards'][index]['annual_accrual'] for index, _ in quarters],
                     display['annual_accrual'], currency], 'grand')

    if display.get('department_performance_matrix', {}).get('rows'):
        ws = sheet('План-факт подразделения', ['Подразделение', 'Год', 'Период', 'План, USD', 'Факт, USD', 'Выполнение'],
                   [28, 12, 30, 25, 25, 22], 'Всё подразделение без исключений мотивации · I квартал: настоящий план')
        for department in display['department_performance_matrix']['rows']:
            for index, column in enumerate(display['period_columns']):
                item = department['cells'][index]
                if item:
                    row(ws, [department['subdivision'], department['year'], column['label'], item['plan'], item['fact'], item['ratio']], percent_columns=(5,))
            if department['total']:
                item = department['total']
                row(ws, [department['subdivision'], department['year'], 'Итого · без повторов кварталов', item['plan'], item['fact'], item['ratio']], 'subtotal', percent_columns=(5,))

    if 'plan_fact' in data:
        ws = sheet('План-факт', ['Подразделение', 'Вид мотивации', 'База мотивации', 'Сотрудник / область', 'Период',
                   'План мотивации, USD', 'Факт мотивации, USD', 'Выполнение мотивации'],
                   [28, 24, 34, 44, 30, 27, 27, 27], 'Базы мотивации по видам · Разные базы не складываются · USD')
        performance_items=data['plan_fact'] if kind in ('mine','detail') else data.get('coefficient_plan_fact',summary_performance(data['plan_fact']))
        for index, item in enumerate(performance_items):
            row(ws, [item['subdivision'], item['kind'], item.get('formula', 'Подразделение'), item.get('scope_author', 'Всё подразделение'), item['period'],
                     item['plan'], item['fact'], item['ratio']],
                'alternate' if index % 2 else 'body', percent_columns=(7,))
        ws.auto_filter.ref = 'A5:H' + str(max(5, ws._portal_row))

    ws = sheet('Параметры', ['Параметр', 'Значение'], [38, 100],
               'Источник расчёта, параметры и выбранные условия')
    from .reports import PILOT_BONUS_NOTE
    filters = []
    if query is not None:
        for key, caption in [('subdivision', 'Подразделения'), ('type', 'Виды мотивации'),
                             ('author', 'Сотрудники'), ('period', 'Периоды')]:
            filters.append((caption, ', '.join(query.getlist(key)) or 'Все доступные'))
    for label, value in [*metadata, *filters, ('Доплата за кварталы', PILOT_BONUS_NOTE)]:
        if not show_catchup and 'доплат' in str(label).casefold():continue
        row(ws, [str(label), str(value)])
    from .distribution_reporting import excel_sheet
    excel_sheet(book,data['rows'])
    from .plan_premium_forecast import excel_sheet as forecast_sheet
    forecast_sheet(book,data.get('plan_forecast_rows',[]))
    if data.get('department_slice_plan_fact'):
        diagnostic_sheet=book.create_sheet('ДПП и HEAT')
        row(diagnostic_sheet,['Срез','Подразделение','Год','Период','План, USD','Факт, USD'])
        for item in data['department_slice_plan_fact']:
            row(diagnostic_sheet,[item['kind'],item['subdivision'],item['year'],item['period'],item['plan'],item['fact']])
    output = TemporaryFile(suffix='.xlsx')
    try:
        book.save(output)
        output.seek(0)
        return output
    except Exception:
        output.close()
        raise
    finally:
        book.close()
