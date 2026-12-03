"""Excel export of the same filtered participation plan shown in the table."""
from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Font,PatternFill
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE


def workbook(report):
    book=Workbook();sheet=book.active;sheet.title='План по типам'
    rows=[['Подразделение',*[item['kind']+' · план, USD' for item in report['type_totals']]],
          *[[row['subdivision'],*[item['amount'] if item['amount'] is not None else '—' for item in row['values']]] for row in report['type_rows']],
          ['Итого',*[item['amount'] if item['amount'] is not None else '—' for item in report['type_totals']]]]
    for row in rows:
        sheet.append([ILLEGAL_CHARACTERS_RE.sub('',value) if isinstance(value,str) else value for value in row])
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value,str):cell.data_type='s'
            elif cell.column>1:cell.number_format='#,##0.00####'
    for index in (1,sheet.max_row):
        for cell in sheet[index]:
            cell.font=Font(bold=True,color='334155')
            cell.fill=PatternFill('solid',fgColor='EEE9FF')
    sheet.column_dimensions['A'].width=35
    for column in 'BCDE':sheet.column_dimensions[column].width=28
    sheet.freeze_panes='B2';sheet.auto_filter.ref=f'A1:E{max(1,sheet.max_row-1)}'
    output=BytesIO();book.save(output);book.close();output.seek(0)
    return output
