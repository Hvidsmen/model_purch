"""Use the same page and columns as ordinary closed deals, with frozen facts."""
from django.core.exceptions import ValidationError
from django.http import FileResponse, JsonResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.urls import reverse
from time import perf_counter
from .services import shareholder_deals, shareholder_reports
from .services.deal_presentation import COLUMNS, page_csv


def report(request, run):
    started=perf_counter()
    # Caller has checked shareholder access and the completed snapshot version.
    from .services.shareholder_scope import query as scoped_query,report_kinds
    query = scoped_query(request.GET)
    choices_only = query.pop('_choices', None) == ['1']
    for field in ('period', 'currency', 'year', 'execution'):
        query.pop(field, None)
    for field in ('type', 'subdivision'):
        query.setlist(field, [v for v in query.getlist(field) if v][:1])
    query.setdefault('start', run.as_of.replace(month=1, day=1).isoformat())
    query.setdefault('end', run.as_of.isoformat())
    data, filters, errors = None, [], []
    load = not choices_only and (query.get('run') == '1' or bool(query.get('export')) or '_column_choices' in query or '_partner_column_choices' in query)
    try:
        data, filters = shareholder_deals.build(run, query, load=load)
        if load and (not query.get('type') or not query.get('subdivision')):
            raise ValidationError('Выберите тип коэффициента и подразделение.')
    except ValidationError as exc:
        errors = exc.messages
    if '_column_choices' in query or '_partner_column_choices' in query:
        response=JsonResponse({'errors':errors},status=400) if errors else JsonResponse((data or {}).get('column_choices',{'options':[],'more':False}))
        from .services.report_read_models import ready
        response['Server-Timing']=f'column_choices;dur={(perf_counter()-started)*1000:.1f}'
        response['X-Report-Read-Layer']='sql' if ready(run) else 'archive'
        return response
    if choices_only:
        return JsonResponse({'errors': errors}, status=400) if errors else JsonResponse({
            'html': render_to_string('admin_motivation/reports_next/_deal_filter_fields.html', {'filters': filters}, request=request)})
    if data is not None and query.get('export') == 'csv':
        return page_csv(data)
    if query.get('_partner_rows')=='1':
        from .services.deal_partners import response
        return response(request,data,errors)
    if data is not None and query.get('export') == 'xlsx':
        from .shareholder_views import plain_excel, metadata
        rows = []
        for row in data.get('all_details',[]):
            rows.append([row.get(key) for key, _, _ in COLUMNS])
        output = plain_excel('Факт закрытых сделок', [title for _, title, _ in COLUMNS], rows, metadata(run))
        return FileResponse(output, as_attachment=True, filename=f'shareholder-deals-{run.pk}.xlsx')
    navigation = []
    for key, title in shareholder_reports.TITLES.items():
        if key not in report_kinds(request.user):continue
        target = query.copy()
        for field in ('run', 'export', 'page', 'start', 'end', 'deal_view', '_partner', '_partner_rows'):
            target.pop(field, None)
        for field in list(target):
            if field.startswith('col_') or field.startswith('_column_') or field.startswith('partner_col_') or field.startswith('_partner_column_'):target.pop(field,None)
        navigation.append(dict(title=title, active=key == 'deals', url=reverse(
            'motivation_shareholder_report', args=[run.pk, key]) + '?' + target.urlencode()))
    csv_query = query.copy(); csv_query['export'] = 'csv'; csv_query['run'] = '1'
    excel_query = query.copy(); excel_query['export'] = 'xlsx'; excel_query.pop('page', None)
    audit_query = query.copy(); audit_query['audit'] = '1'
    return render(request, 'admin_motivation/reports_next/deals.html', {
        'kind': 'deals', 'title': 'Факт закрытых сделок', 'shareholder_report': True,
        'skip_motivation_workflow': True, 'run': run, 'navigation': navigation,
        'column_query':[(key,value) for key in query if key.startswith(('col_','partner_col_')) for value in query.getlist(key)],
        'query': query, 'filters': filters, 'data': data, 'errors': errors,
        'csv_url': '?' + csv_query.urlencode(), 'export_url': '?' + excel_query.urlencode(),
        'audit_url': reverse('motivation_shareholder_report', args=[run.pk, 'detail']) + '?' + audit_query.urlencode(),
        'reset_url': reverse('motivation_shareholder_report', args=[run.pk, 'deals']),
    })
