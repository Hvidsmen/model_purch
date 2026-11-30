from unittest.mock import Mock
from django.test import TestCase
from django.urls import reverse
from . import test_curators as fixtures
from .models import CuratorEmployee, CuratorCoefficient
from .services import curators, curator_sql


class EmptyCuratorAssignmentsTests(TestCase):
    setUp = fixtures.CuratorTests.setUp
    save = fixtures.CuratorTests.save

    def test_create_without_branches_and_assign_later(self):
        url = reverse('motivation_curators')
        response = self.client.post(url, {'full_name': 'Без подразделений'})
        self.assertRedirects(response, url)
        employee = CuratorEmployee.objects.get(full_name='Без подразделений')
        self.assertFalse(employee.assigned_subdivisions().exists())
        self.assertFalse(any(t['value'].startswith(f'{employee.pk}:') for t in curators.global_copy_targets()))
        self.assertContains(self.client.get(url), 'Не назначены — без расчёта')
        response = self.client.post(url + f'?employee={employee.pk}', {'full_name': employee.full_name, 'subdivisions': [self.a.pk]})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(employee.assigned_subdivisions().filter(pk=self.a.pk).exists())

    def test_remove_all_excludes_export_but_preserves_historical_rates(self):
        self.save()
        before = CuratorCoefficient.objects.filter(employee=self.employee).count()
        url = reverse('motivation_curators') + f'?employee={self.employee.pk}'
        response = self.client.post(url, {'full_name': self.employee.full_name})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(self.employee.assigned_subdivisions().exists())
        self.assertEqual(CuratorCoefficient.objects.filter(employee=self.employee).count(), before)
        cursor = Mock()
        curator_sql.export_assignments(cursor)
        cursor.executemany.assert_not_called()
        self.assertEqual(curators.global_copy_targets(), [])
