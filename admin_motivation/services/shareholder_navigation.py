"""Shared navigation for reports and their calculation explanations."""
from django.urls import reverse
from . import shareholder_reports as reports
from .shareholder_scope import report_kinds


def navigation(user,run,kind,query):
    visible_reports=report_kinds(user)
    navigation=[]
    for key,label in reports.TITLES.items():
        if key not in visible_reports:continue
        target=query.copy();target.pop('export',None);target.pop('audit',None);target.pop('page',None);target.pop('view',None)
        if key=='today':target.pop('period',None)
        if key=='executive':target.pop('author',None);target.pop('search',None)
        navigation.append({'title':label,'active':key==kind,'url':reverse('motivation_shareholder_report',args=[run.pk,key])+'?'+target.urlencode()})
    how_query=query.copy()
    for key in ('period','export','audit','page','view','search','planning','goods','brand'):how_query.pop(key,None)
    navigation.append({'title':'Коэффициенты и сегменты','active':kind=='coefficients','url':reverse('motivation_how_calculated',args=[run.pk])+'?'+how_query.urlencode()})
    navigation.append({'title':'Как считается премия · кратко','active':kind=='guide','url':reverse('motivation_calculation_guide_2026',args=[run.pk])+'?'+how_query.urlencode()})
    return navigation
