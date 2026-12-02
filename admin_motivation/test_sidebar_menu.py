from types import SimpleNamespace
from unittest.mock import patch
from django.test import SimpleTestCase
from django.template.loader import render_to_string
from .services.sidebar_menu import menu


def context(route='index_admin_motivation',role='Администратор'):
    return dict(request=SimpleNamespace(resolver_match=SimpleNamespace(url_name=route),user=object()),portal_role_label=role,
                portal_can_administer_motivation=True,portal_reports_only=False,portal_financier=False,
                portal_can_review_motivation=True,portal_can_view_motivation_settings=True)


class SidebarMenuTests(SimpleTestCase):
    @patch('admin_motivation.services.shareholder_access.can_view',return_value=True)
    def test_admin_groups_keep_workflow_labels_and_active_section(self,allowed):
        groups=menu(context('motivation_fao_review'))
        self.assertEqual([g['label'] for g in groups],['Расчёт','Коэффициенты','Проверка и выплаты','Д-Москва 2026','Отчёты'])
        self.assertEqual([g['key'] for g in groups if g['active']],['payments'])
        labels=[i['label'] for g in groups for i in g['items']]
        for label in ['Основной расчёт · 2026 / 2027','Планы продаж','Выгрузка в DWH','Кураторы']:self.assertIn(label,labels)
        self.assertNotIn('На согласовании',labels)
        self.assertNotIn('На проверке',labels)

    @patch('admin_motivation.services.shareholder_access.can_view',return_value=True)
    def test_politician_cannot_see_settings_or_payments(self,allowed):
        ctx=context(role='Политик');ctx.update(portal_reports_only=True,portal_can_administer_motivation=False,portal_can_review_motivation=False,portal_can_view_motivation_settings=False)
        groups=menu(ctx)
        self.assertEqual([g['key'] for g in groups],['reports'])
        self.assertEqual([i['label'] for i in groups[0]['items']],['2026','2027'])

    @patch('admin_motivation.services.shareholder_access.can_view',return_value=False)
    def test_finance_and_view_only_keep_existing_visibility(self,allowed):
        ctx=context(role='Финансист');ctx.update(portal_financier=True,portal_can_administer_motivation=False,portal_can_view_motivation_settings=False)
        labels=[i['label'] for g in menu(ctx) for i in g['items']]
        self.assertNotIn('Задания расчёта',labels);self.assertNotIn('Выгрузка в DWH',labels)
        self.assertNotIn('Глобальные',labels);self.assertIn('Проверка ОЗС ФАО',labels)

    @patch('admin_motivation.services.shareholder_access.can_view',return_value=True)
    def test_server_opens_current_group_and_branch_search_is_retained(self,allowed):
        from django.template import Context,Template
        for route,key in [('motivation_calculations','moscow_2026'),('motivation_main_calculations','calculation'),('motivation_curator_rates','coefficients'),('motivation_shareholder_report','reports')]:
            self.assertEqual([g['key'] for g in menu(context(route)) if g['active']],[key])
        with patch('admin_motivation.templatetags.motivation_navigation.navigation_subdivisions',return_value=[]):
            html=render_to_string('admin_motivation/_sidebar_menu.html',context('motivation_fao_review'))
        self.assertIn('Найти подразделение',html)
        self.assertEqual(html.count('data-motivation-menu open'),1)
        self.assertNotIn('На проверке',html)

    @patch('admin_motivation.services.reports_next.available',return_value={'team':('Премии команды',''),'detail':('Детальный расчёт','')})
    def test_moscow_reports_are_nested_and_only_current_report_is_active(self,available):
        ctx=context('motivation_report_next')
        ctx['request'].user=SimpleNamespace(is_authenticated=True)
        ctx['request'].resolver_match.kwargs={'kind':'team'}
        groups=menu(ctx)
        group=next(g for g in groups if g['key']=='reports')
        self.assertEqual([i['label'] for i in group['items']],['2026','2027','Д-Москва 2026'])
        reports=next(i for i in group['items'] if i['label']=='Д-Москва 2026')
        self.assertTrue(group['active']);self.assertTrue(reports['active'])
        self.assertEqual([i['label'] for i in reports['children']],['Все отчёты','Премии команды','Детальный расчёт'])
        self.assertEqual([i['label'] for i in reports['children'] if i['active']],['Премии команды'])
        self.assertFalse(next(g for g in groups if g['key']=='moscow_2026')['active'])
        with patch('admin_motivation.templatetags.motivation_navigation.navigation_subdivisions',return_value=[]):
            html=render_to_string('admin_motivation/_sidebar_menu.html',ctx)
        self.assertIn('motivation-menu-subgroup" open',html)
        self.assertIn('Премии команды</a>',html)
        self.assertNotIn('Моя премия</a>',html)
        # Only root groups participate in the exclusive accordion.
        self.assertNotIn('motivation-menu-subgroup" name=',html)


    def test_year_links_have_explicit_year_and_correct_active_item(self):
        for route,year in [('motivation_reports','2026'),('motivation_reports','2027'),('motivation_shareholder_report','2026'),('motivation_main_plan_report','2027')]:
            ctx=context(route)
            ctx['request'].GET={'year':year}
            reports=next(g for g in menu(ctx) if g['key']=='reports')
            self.assertEqual([i['label'] for i in reports['items']],['2026','2027','Д-Москва 2026'])
            self.assertEqual([i['label'] for i in reports['items'] if i['active']],[year])
            self.assertTrue(reports['items'][0]['url'].endswith('?year=2026'))
            self.assertTrue(reports['items'][1]['url'].endswith('?year=2027'))
