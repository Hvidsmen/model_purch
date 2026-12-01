from decimal import Decimal
from urllib.parse import urlsplit, parse_qs
from django.test import TestCase
from django.urls import reverse
from base.testing import authorize_test_case
from .models import PGGoods, ScenarioModel, KindPurch, GoodsWarningReview
from .services.warning_reviews import warning_details


class GoodsComparisonTests(TestCase):
    def setUp(self):
        self.admin=authorize_test_case(self)
        from django.contrib.auth.models import User
        self.admin=User.objects.get(username='portal-test-admin')
        self.scenario=ScenarioModel.objects.create(name='Сравнение',date_start_plan='2027-01-01',date_end_plan='2027-12-31')
        self.kind=KindPurch.objects.create(name='Закупается')
        self.good=PGGoods.objects.create(scenario_plan=self.scenario,planning_group='Товар А',planning_sales='RAC',
            group_goods='LCAC',brand='DAICHI',purch='GREE',kind_purch=self.kind,volume=1.2,
            plan_volume=1,fact_volume=.8,ddp_usd=120,plan_ddp_usd=100,fact_ddp_usd=80,
            exw_usd=90,kddp=1,stock_cnt_day=0,percent_stock_end=0)
        self.zero=PGGoods.objects.create(scenario_plan=self.scenario,planning_group='Товар Б',kind_purch=self.kind,
            volume=0,plan_volume=0,fact_volume=None,ddp_usd=0,plan_ddp_usd=0,fact_ddp_usd=None,
            exw_usd=0,kddp=1,stock_cnt_day=0,percent_stock_end=0)
        PGGoods.objects.filter(pk=self.good.pk).update(ddp_usd=120)
        self.good.refresh_from_db()
        self.zero.kind_purch=KindPurch.objects.create(name='Иной вид');self.zero.save()
        self.other=ScenarioModel.objects.create(name='Другой',date_start_plan='2026-01-01',date_end_plan='2026-12-31')
        self.hidden=PGGoods.objects.create(scenario_plan=self.other,planning_group='Чужой',kind_purch=self.kind,
            volume=1,ddp_usd=1,exw_usd=1,kddp=1,stock_cnt_day=0,percent_stock_end=0)
        self.url=reverse('goods_comparison')

    def get(self,**params):
        return self.client.get(self.url,{'scenario':self.scenario.pk,**params})

    def test_comparison_units_deltas_scope_and_missing_are_distinct_from_zero(self):
        response=self.get()
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.context['page_obj'].paginator.count,2)
        row=next(r for r in response.context['page_obj'] if r['good'].pk==self.good.pk)
        self.assertEqual(row['values']['ddp_plan_delta'],20)
        self.assertEqual(row['values']['ddp_fact_delta'],50)
        self.assertEqual(row['values']['volume_fact_delta'],50)
        self.assertNotContains(response,'Чужой')
        response=self.get(fact_volume_missing='1')
        self.assertEqual([r['good'].pk for r in response.context['page_obj']],[self.zero.pk])
        response=self.get(plan_volume_min='0',plan_volume_max='0')
        self.assertEqual([r['good'].pk for r in response.context['page_obj']],[self.zero.pk])

    def test_filters_on_every_column_numeric_ranges_and_cyrillic(self):
        from .views_goods_comparison import TEXT, NUMBERS
        for key,_ in TEXT:
            value=str(getattr(self.good,key))
            if key=='planning_group':value='ТОВАР А'
            with self.subTest(key=key):
                response=self.get(**{key:value})
                self.assertEqual([r['good'].pk for r in response.context['page_obj']],[self.good.pk])
        values=self.get(planning_group='Товар А').context['page_obj'][0]['values']
        for key,_ in NUMBERS:
            with self.subTest(key=key):
                value=values[key]
                response=self.get(**{key+'_min':str(value),key+'_max':str(value)})
                self.assertIn(self.good.pk,[r['good'].pk for r in response.context['page_obj']])
        self.assertContains(self.get(volume_min='abc'),'некорректная граница')
        self.assertEqual(self.get(volume_min=2,volume_max=1).context['page_obj'].paginator.count,0)

    def test_checks_review_tokens_and_stale_reviews_match_matrix(self):
        detail=next(d for d in warning_details(self.good,10,{}) if d['kind']=='ddp')
        GoodsWarningReview.objects.create(good=self.good,kind='ddp',fingerprint=detail['token'],reviewed_by=self.admin)
        response=self.get(plan_warning='ddp',review_status='reviewed')
        self.assertEqual([r['good'].pk for r in response.context['page_obj']],[self.good.pk])
        self.assertContains(response,'✓ Проверено')
        PGGoods.objects.filter(pk=self.good.pk).update(plan_ddp_usd=101)
        self.assertEqual(self.get(plan_warning='ddp',review_status='reviewed').context['page_obj'].paginator.count,0)

    def test_product_link_focuses_exact_matrix_row_and_preserves_return_filters(self):
        response=self.get(brand='DAICHI',ddp_threshold=15)
        link=response.context['page_obj'][0]['url']
        parts=urlsplit(link);params=parse_qs(parts.query)
        self.assertEqual(params['good'],[str(self.good.pk)])
        matrix=self.client.get(link)
        self.assertEqual([g.pk for g in matrix.context['page_obj']],[self.good.pk])
        self.assertContains(matrix,'id="goods-'+str(self.good.pk)+'"')
        self.assertContains(matrix,'brand%3DDAICHI')
        self.assertEqual(self.client.get(reverse('pggoods_list'),{'scenario':self.scenario.pk,'good':self.hidden.pk}).context['page_obj'].paginator.count,0)

    def test_sorting_get_only_and_readonly_analyst(self):
        response=self.get(sort='plan_volume',dir='desc')
        self.assertEqual(response.context['page_obj'][0]['good'].pk,self.good.pk)
        self.assertEqual(self.client.post(self.url,{}).status_code,405)
        from django.contrib.auth.models import User
        from base.access import ANALYST,ensure_roles
        from base.models import UserProjectAccess
        ensure_roles();user=User.objects.create_user(username='comparison-analyst')
        UserProjectAccess.objects.create(user=user,project='purchases',role=ANALYST)
        self.client.force_login(user)
        self.assertEqual(self.get().status_code,200)

    def test_multi_value_filters_are_or_within_and_between_columns(self):
        response=self.get(planning_group_in=['Товар А','Товар Б'])
        self.assertEqual(response.context['page_obj'].paginator.count,2)
        response=self.get(planning_group_in=['Товар А','Товар Б'],brand_in=['DAICHI'])
        self.assertEqual([r['good'].pk for r in response.context['page_obj']],[self.good.pk])
        response=self.get(fact_volume_in=['__empty__'])
        self.assertEqual([r['good'].pk for r in response.context['page_obj']],[self.zero.pk])
        response=self.get(plan_ddp_usd_in=['0.0','100.0'])
        self.assertEqual(response.context['page_obj'].paginator.count,2)
        # Other choices remain available after filtering.
        column=next(c for c in self.get(brand_in=['DAICHI']).context['columns'] if c['key']=='planning_group')
        self.assertEqual({o['value'] for o in column['options']},{'Товар А','Товар Б'})

    def test_multiple_checks_and_statuses_can_be_selected(self):
        response=self.get(plan_warning=['ddp','none'])
        self.assertEqual(response.context['page_obj'].paginator.count,2)
        detail=next(d for d in warning_details(self.good,10,{}) if d['kind']=='ddp')
        GoodsWarningReview.objects.create(good=self.good,kind='ddp',fingerprint=detail['token'],reviewed_by=self.admin)
        response=self.get(plan_warning=['ddp','volume'],review_status=['reviewed','pending'])
        self.assertEqual([r['good'].pk for r in response.context['page_obj']],[self.good.pk])
