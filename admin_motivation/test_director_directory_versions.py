from datetime import date
from unittest.mock import patch
from django.test import TestCase
from django.db.models import QuerySet
from django.http import QueryDict
from django.urls import reverse
from . import test_directors as fixtures
from .models import GlobalCoeffVersion,SubdivisionDirectorCoeff,GlobalDirectorCoeff
from .services.director_directory_versions import enrich


class DirectorDirectoryVersionsTests(TestCase):
    def setUp(self):
        fixtures.DirectorCoefficientTests.setUp(self)
        self.v1=self.version
        SubdivisionDirectorCoeff.objects.create(version=self.v1,employee=self.first,subdivision=self.sub,goods=self.goods)
        SubdivisionDirectorCoeff.objects.create(version=self.v1,employee=self.first,subdivision=self.other_sub,goods=self.goods)
        self.v2=GlobalCoeffVersion.objects.create(effective_from=date(2024,1,1),title='Current')
        GlobalDirectorCoeff.objects.create(version=self.v2,goods=self.goods)
        SubdivisionDirectorCoeff.objects.create(version=self.v2,employee=self.first,subdivision=self.sub,goods=self.goods)
        self.future=GlobalCoeffVersion.objects.create(effective_from=date(2030,1,1),title='Future')
        self.draft=GlobalCoeffVersion.objects.create(effective_from=date(2031,1,1),title='Draft')
        QuerySet.update(GlobalCoeffVersion.objects.filter(pk__in=[self.v1.pk,self.v2.pk,self.future.pk]),status='approved')
        self.url=reverse('motivation_director_directory')
        self.clock=patch('admin_motivation.services.versions.today',return_value=date(2026,1,1));self.clock.start();self.addCleanup(self.clock.stop)

    def test_only_latest_effective_version_is_selected_by_default(self):
        response=self.client.get(self.url)
        self.assertEqual(response.status_code,200)
        self.assertEqual([v.pk for v in response.context['selected_director_versions']],[self.v2.pk])
        self.assertContains(response,'Строк настроек: 1')
        self.assertContains(response,'Нет')
        self.assertEqual(sum(v.directory_selected for v in response.context['director_versions']),1)

    def test_multiple_versions_include_zero_rates_and_branch_details(self):
        response=self.client.get(self.url,{'versions_set':'1','version':[self.v1.pk,self.v2.pk]})
        employee=next(e for e in response.context['all_employees'] if e.pk==self.first.pk)
        cells={cell['version'].pk:cell for cell in employee.coefficient_versions}
        self.assertEqual(cells[self.v1.pk]['count'],2)
        self.assertEqual(cells[self.v2.pk]['count'],1)
        self.assertEqual(len(cells[self.v1.pk]['branches']),2)
        self.assertIn('version='+str(self.v1.pk),cells[self.v1.pk]['branches'][0]['url'])
        missing=next(e for e in response.context['all_employees'] if e.pk==self.second.pk)
        self.assertEqual([cell['count'] for cell in missing.coefficient_versions],[0,0])

    def test_unchecking_every_version_stays_empty_and_does_not_change_data(self):
        before=SubdivisionDirectorCoeff.objects.count()
        response=self.client.get(self.url,{'versions_set':'1'})
        self.assertEqual(response.context['selected_director_versions'],[])
        self.assertEqual(response.context['director_version_colspan'],5)
        self.assertEqual(SubdivisionDirectorCoeff.objects.count(),before)
        self.assertTrue(all(not v.directory_selected for v in response.context['director_versions']))

    def test_branch_filter_and_archived_employee_history(self):
        response=self.client.get(self.url,{'versions_set':'1','version':[self.v1.pk,self.v2.pk],'branch':self.other_sub.pk})
        # Include the branch in the directory filter without altering coefficients.
        self.first.subdivisions.add(self.other_sub)
        response=self.client.get(self.url,{'versions_set':'1','version':[self.v1.pk,self.v2.pk],'branch':self.other_sub.pk})
        employee=response.context['all_employees'][0]
        self.assertEqual({c['version'].pk:c['count'] for c in employee.coefficient_versions},{self.v1.pk:1,self.v2.pk:0})
        self.first.is_archived=True;self.first.save();self.first.subdivisions.clear()
        response=self.client.get(self.url,{'archived':'1','versions_set':'1','version':self.v1.pk})
        self.assertEqual(response.context['all_employees'][0].coefficient_versions[0]['count'],2)

    def test_no_effective_version_and_bounded_query_count(self):
        with patch('admin_motivation.services.director_directory_versions.effective_version',return_value=None):
            info=enrich([self.first],QueryDict(''))
        self.assertEqual(info['selected_director_versions'],[])
        with self.assertNumQueries(3):
            info=enrich([self.first,self.second],QueryDict(f'versions_set=1&version={self.v1.pk}&version={self.v2.pk}'))
        self.assertEqual(len(info['selected_director_versions']),2)

    def test_presence_filter_for_each_version_and_combined_conditions(self):
        params={'versions_set':'1','version':[self.v1.pk,self.v2.pk],f'presence_{self.v1.pk}':'yes'}
        response=self.client.get(self.url,params)
        self.assertEqual([e.pk for e in response.context['all_employees']],[self.first.pk])
        self.assertContains(response,'Есть коэффициенты')
        params[f'presence_{self.v2.pk}']='no'
        response=self.client.get(self.url,params)
        self.assertEqual(response.context['all_employees'],[])
        self.assertContains(response,'Директоры не найдены')
        params[f'presence_{self.v1.pk}']='no'
        response=self.client.get(self.url,params)
        self.assertEqual([e.pk for e in response.context['all_employees']],[self.second.pk])

    def test_presence_filter_respects_branch_and_ignores_hidden_versions(self):
        self.first.subdivisions.add(self.other_sub)
        response=self.client.get(self.url,{'versions_set':'1','version':self.v2.pk,
            'branch':self.other_sub.pk,f'presence_{self.v2.pk}':'no',f'presence_{self.v1.pk}':'yes'})
        self.assertEqual([e.pk for e in response.context['all_employees']],[self.first.pk])
        response=self.client.get(self.url,{'versions_set':'1',f'presence_{self.v2.pk}':'no'})
        self.assertEqual(len(response.context['all_employees']),2)
