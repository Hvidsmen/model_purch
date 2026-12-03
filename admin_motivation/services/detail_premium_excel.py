"""Export the same current premium cells and matrix values shown in detail."""
from io import BytesIO
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font,PatternFill,Alignment
from openpyxl.utils import get_column_letter
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE


def workbook(data,scope='all',provenance=None):
    book=Workbook(write_only=True)
    def append(sheet,values,heading=False,level=0,percent_indices=()):
        cells=[]
        for i,value in enumerate(values):
            if isinstance(value,str):value=ILLEGAL_CHARACTERS_RE.sub('',value)[:32767]
            cell=WriteOnlyCell(sheet,value=value)
            if isinstance(value,str):cell.data_type='s'
            cell.font=Font(name='Calibri',size=11,bold=heading,color='334155')
            cell.alignment=Alignment(vertical='top',wrap_text=heading,indent=min(level,15) if i==0 else 0)
            if heading:cell.fill=PatternFill('solid',fgColor='EEF0FA')
            if value is not None and not isinstance(value,str):cell.number_format='0.00%' if i in percent_indices else '#,##0.00'
            cells.append(cell)
        sheet.append(cells)
    if scope in ('all','summary'):
        sheet=book.create_sheet('Итого по мотивации');sheet.freeze_panes='C3'
        columns=data['premium_summary_columns']
        headings=['Подразделение','Сотрудник',*[column['label']+' · '+label for column in columns for label in column['metrics']]]
        for i in range(1,len(headings)+1):sheet.column_dimensions[get_column_letter(i)].width=38 if i<3 else 24
        append(sheet,['Итого по мотивации · '+data['currency']],True);append(sheet,headings,True)
        def row(node,branch,author):
            values=[branch,author]
            for column,cell in zip(columns,node['premium_cells']):
                metrics={m['label']:m['value'] for m in cell['metrics']}
                values.extend(metrics.get(label) for label in column['metrics'])
            append(sheet,values)
        row(data['premium_totals'],'Итого по компании','')
        for branch in data['nodes']:
            row(branch,branch['label'],'Итого по подразделению')
            for author in branch['children']:row(author,branch['label'],author['label'])
    if scope in ('all','detail'):
        sheet=book.create_sheet('Расширенная мотивация');sheet.freeze_panes='B3'
        periods=[*data['periods'],'Итого за выбранные периоды'];size=len(data['headers'])
        headings=['Подразделение / сотрудник / товары',*[period+' · '+('В годовую за кварталы' if period=='Год' and i==19 else h['label']) for period in periods for i,h in enumerate(data['headers'])]]
        for i in range(1,len(headings)+1):sheet.column_dimensions[get_column_letter(i)].width=42 if i==1 else 24
        append(sheet,['Расширенная мотивация · '+data['currency']],True);append(sheet,headings,True)
        percents={1+b*size+i for b in range(len(periods)) for i in (*range(5),12,16)}
        def row(label,blocks,level=0):append(sheet,[label,*[value for block in blocks for value in block]],level=level,percent_indices=percents)
        for execution in data.get('execution_rows',[]):row(execution['label'],execution['values'])
        row('Итого',data['detail_totals'])
        def walk(nodes):
            for node in nodes:
                row(node['label'],node['values'],node['level']);walk(node['children'])
        walk(data['nodes'])
    info=book.create_sheet('Параметры отчёта');append(info,['Валюта премии',data['currency']])
    for key,value in provenance or []:append(info,[str(key),str(value)])
    output=BytesIO();book.save(output);book.close();output.seek(0);return output
