from decimal import Decimal as D
from django.test import TestCase
from . import test_staff_plan as fixtures
from .models import SalesPlanLine,SubdivisionDirectorCoeff
from .services.sales_plans import calculate_plan
from .services.plan_directors import global_comparison_bases
from .services.staff_plan import calculate


class PlanDirectorAssignmentTests(TestCase):
    setUp=fixtures.StaffPlanTests.setUp
    setUp_base=fixtures.StaffPlanTests.setUp_base
    save=fixtures.StaffPlanTests.save

    def global_input(self):
        SalesPlanLine.objects.create(scenario=self.plan,plan_date=self.line.plan_date,subdivision='',planning_group_sales=self.good.planning_group_sales,group=self.good.group,brand=self.good.brand,amount_usd=1000,segment_amounts={'O0':'1000'})

    def assert_no_director_pay(self):
        calculate_plan(self.plan.pk)
        for line in self.plan.lines.all():
            self.assertEqual(line.directors_usd,D(0))
            self.assertEqual(line.calculation['Директора']['employees'],[])
            self.assertEqual(line.total_usd,line.policies_usd+line.sales_usd+line.curators_usd)
        self.assertEqual(global_comparison_bases(self.plan,[self.version]),{})

    def test_removed_assignment_stops_local_global_and_weighted_director_pay(self):
        self.global_input();calculate_plan(self.plan.pk)
        self.assertEqual(self.plan.lines.get(subdivision=self.a.subdivision_key).directors_usd,D(200))
        self.director.subdivisions.clear()
        self.assert_no_director_pay()
        # Stored coefficient rows are history, not an assignment.
        self.assertTrue(SubdivisionDirectorCoeff.objects.filter(employee=self.director).exists())

    def test_archived_director_with_saved_rates_and_assignment_is_not_paid(self):
        self.global_input()
        self.director.is_archived=True;self.director.save()
        self.assert_no_director_pay()

    def test_optional_roles_without_assignments_do_not_request_nonexistent_staff(self):
        self.director.subdivisions.clear()
        self.s1.is_archived=True;self.s1.save()
        result=calculate(self.plan.pk,self.version.pk,self.admin,usd_rub=80).result
        self.assertFalse(any(kind in message and 'нет действующих сотрудников' in message for message in result['warnings'] for kind in ('Директора','Продажи')))

    def test_assignment_without_personal_rates_does_not_use_global_template(self):
        self.global_input()
        SubdivisionDirectorCoeff.objects.filter(employee=self.director).delete()
        self.assert_no_director_pay()

    def test_assignment_to_merged_source_remains_valid_for_canonical_branch(self):
        self.global_input()
        self.director.subdivisions.clear();self.director.subdivisions.add(self.b)
        calculate_plan(self.plan.pk)
        self.assertEqual(self.plan.lines.get(subdivision=self.a.subdivision_key).directors_usd,D(200))
