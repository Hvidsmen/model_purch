from decimal import Decimal as D
from django.test import TestCase,SimpleTestCase
from . import test_shareholders as fixtures
from . import test_shareholder_original_rules as originals
from . import test_zero_premium_reasons as reasons_fixtures
from .services import shareholder_regions as regions,shareholder_runner as runner
from .services.shareholder_sql import private_sql
from .services.zero_premium_reasons import Reasons


class NewPolicyRuleTests(TestCase):
    setUp=fixtures.SnapshotTests.setUp

    def test_new_run_freezes_three_gates_and_legacy_run_keeps_old_version(self):
        run=runner.create({'source_job':self.job,'name':'Three gates','as_of':self.run.as_of,
            'quarters':[1,2,3,4],'scenario':'combined'},self.user)
        self.assertEqual(regions.gate_version(run),regions.GATE_VERSION)
        self.assertEqual(run.configuration['regional_gate_version'],regions.GATE_VERSION)
        self.assertEqual(regions.gate_version(self.run),regions.LEGACY_GATE_VERSION)

    def test_sql_new_policy_and_old_frozen_projection_keep_distinct_rules(self):
        definition=originals.OriginalSQLTests().compiled('all_2026')
        new=private_sql(definition,'combined','new',regional_policy=True,original_rules=True)
        old=private_sql(definition,'combined','old',regional_policy=True,original_rules=True,regional_gates=regions.LEGACY_GATE_VERSION)
        self.assertNotIn('#share_region_department',new)
        self.assertIn('#share_region_department',old)
        self.assertIn('#share_region_policy',new)
        self.assertIn('c.Period_=5',new)
        self.assertIn('d.Period_=5',old)


class PolicyReasonRuleTests(SimpleTestCase):
    def calculate(self,department,policy,formula='Группа планов продаж',legacy=False):
        run=reasons_fixtures.run()
        run.configuration['regional_gate_version']=regions.LEGACY_GATE_VERSION if legacy else regions.GATE_VERSION
        raw=[reasons_fixtures.source(1,90),reasons_fixtures.source(2,96)]
        raw[-1]['VariationCalculate']=formula
        report=Reasons(run,'Политики',raw,[raw[-1]],[reasons_fixtures.base(department)],[reasons_fixtures.base(policy)])
        report.get('Д-Питер','Иванов',2026,'2',D(0))
        return report.failures_for('Д-Питер','Иванов',2026,'2')

    def test_department_is_not_an_independent_gate_or_global_formula_base(self):
        self.assertEqual(self.calculate(10,95),[])
        self.assertEqual(self.calculate(10,95,formula='Подразделение(Глобально)'),[])
        conditions=self.calculate(95,'71.56')
        self.assertEqual(len(conditions),1)
        self.assertEqual(conditions[0]['label'],'Общая база мотивации')
        self.assertEqual(conditions[0]['remaining'],D('8.44'))

    def test_old_frozen_rules_still_explain_actual_legacy_department_gate(self):
        conditions=self.calculate(10,95,legacy=True)
        self.assertEqual([c['label'] for c in conditions],['План подразделения'])
        self.assertEqual(conditions[0]['remaining'],70)
