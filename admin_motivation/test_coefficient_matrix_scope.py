from datetime import date
from importlib import import_module
from django.apps import apps
from django.db import connection, models
from django.core.exceptions import ValidationError
from django.test import TestCase
from openpyxl import load_workbook
from .models import (GlobalCoeffVersion,Goods,Chanel,Subdivision,TypeCoeff,SegmentCoeff,VariationCalculate,
                     GlobalCoeff,GlobalDirectorCoeff,SubdivisionCoeff,SubdivisionDirectorCoeff,
                     CuratorCoefficient,CuratorEmployee,DirectorEmployee,CoefficientEditLog)
from .services.coefficient_matrix_scope import clean_draft
from .services.coefficient_groups import coefficient_matrix
from .services.subdivision_coeff_export import workbook
from .services.versions import create_version


class GlobalProductMatrixTests(TestCase):
    def setUp(self):
        self.version=GlobalCoeffVersion.objects.exclude(status='superseded').latest('pk')
        self.channel=Chanel.objects.create(chanel_name='Matrix channel')
        self.branches=[Subdivision.objects.create(subdivision_key=k,subdivision_name=k,subdivision_global=k,chanel=self.channel) for k in ('Москва','Астрахань')]
        self.director=DirectorEmployee.objects.create(full_name='Matrix director')
        self.curator=CuratorEmployee.objects.create(full_name='Matrix curator')
        self.kind=TypeCoeff.objects.get_or_create(type_coeff_name='Политики')[0]
        self.segment=SegmentCoeff.objects.get_or_create(segment_name='K0')[0]
        self.formula=VariationCalculate.objects.get_or_create(variation_name='Группа планов продаж')[0]
        self.good=Goods.objects.create(goods_key='matrix-good',planning_group_sales='Matrix',group='Group',brand='AURUM')
        self.orphan=Goods.objects.create(goods_key='matrix-orphan',planning_group_sales='Matrix',group='Group',brand='AIRLAB')
        self.global_row=GlobalCoeff.objects.create(version=self.version,goods=self.good,type_coeff=self.kind,segment=self.segment,motivation_coeff=.0048,manager_coeff=1,variation_calculate=self.formula)

    def local(self,model,good,branch):
        values=dict(version=self.version,goods=good,subdivision=branch)
        if model is SubdivisionCoeff:values.update(type_coeff=self.kind,segment=self.segment,motivation_coeff=.004,manager_coeff=1,variation_calculate=self.formula)
        else:values.update(employee=self.curator if model is CuratorCoefficient else self.director,k0='.0016')
        return model(**values)

    def legacy(self):
        rows=[]
        for branch in self.branches:
            for model in (SubdivisionCoeff,SubdivisionDirectorCoeff,CuratorCoefficient):
                row=self.local(model,self.orphan,branch)
                models.QuerySet(model=model,using='default').bulk_create([row])
                rows.append(row)
        return rows

    def test_local_create_bulk_import_and_edit_cannot_add_products_outside_globals(self):
        for model in (SubdivisionCoeff,SubdivisionDirectorCoeff,CuratorCoefficient):
            with self.subTest(model=model.__name__):
                with self.assertRaisesMessage(ValidationError,'нет в глобальной матрице'):self.local(model,self.orphan,self.branches[0]).save()
                with self.assertRaises(ValidationError):model.objects.bulk_create([self.local(model,self.orphan,self.branches[0])])
                row=self.local(model,self.good,self.branches[0]);row.save()
                with self.assertRaises(ValidationError):model.objects.filter(pk=row.pk).update(goods=self.orphan)
                self.assertTrue(model.objects.filter(pk=row.pk,goods=self.good).exists())

    def test_cleanup_covers_all_branches_and_kinds_preserves_rates_and_is_idempotent(self):
        rows=self.legacy()
        sales=TypeCoeff.objects.get_or_create(type_coeff_name='Продажи')[0]
        extra=self.local(SubdivisionCoeff,self.orphan,self.branches[0]);extra.type_coeff=sales
        models.QuerySet(model=SubdivisionCoeff,using='default').bulk_create([extra])
        kept=self.local(SubdivisionCoeff,self.good,self.branches[0]);kept.save()
        self.assertEqual(clean_draft(self.version.pk),7)
        self.assertEqual(clean_draft(self.version.pk),0)
        kept.refresh_from_db();self.assertEqual(kept.motivation_coeff,.004)
        log=CoefficientEditLog.objects.get(version=self.version)
        self.assertEqual(log.changed_count,7)
        self.assertEqual({c['model'] for c in log.changes},{'SubdivisionCoeff','SubdivisionDirectorCoeff','CuratorCoefficient'})
        self.assertTrue(all(c['before']['goods_id']==str(self.orphan.pk) for c in log.changes))

    def test_global_removal_removes_local_rates_only_after_last_global_reference(self):
        for model in (SubdivisionCoeff,SubdivisionDirectorCoeff,CuratorCoefficient):self.local(model,self.good,self.branches[0]).save()
        global_director=GlobalDirectorCoeff.objects.create(version=self.version,goods=self.good)
        self.global_row.delete()
        self.assertTrue(SubdivisionCoeff.objects.filter(goods=self.good).exists())
        GlobalDirectorCoeff.objects.filter(pk=global_director.pk).delete()
        self.assertFalse(SubdivisionCoeff.objects.filter(goods=self.good).exists())
        self.assertFalse(SubdivisionDirectorCoeff.objects.filter(goods=self.good).exists())
        self.assertFalse(CuratorCoefficient.objects.filter(goods=self.good).exists())

    def test_editor_and_excel_use_global_products_even_without_local_rates(self):
        self.legacy()
        row=self.local(SubdivisionCoeff,self.good,self.branches[0]);row.save()
        matrix=coefficient_matrix(self.version,self.branches[1],self.director)
        ids={g.pk for groups in matrix.values() for entries in groups.values() for g in entries}
        self.assertIn(self.good.pk,ids);self.assertNotIn(self.orphan.pk,ids)
        self.version.refresh_from_db()
        book=load_workbook(workbook(self.version));brands=[book.active.cell(r,4).value for r in range(5,book.active.max_row+1)]
        self.assertIn('AURUM',brands);self.assertNotIn('AIRLAB',brands);book.close()

    def test_curator_matrix_uses_global_goods_and_keeps_missing_rates_unknown(self):
        from .services.curators import matrix,workbook as curator_workbook
        self.legacy()
        rows=matrix(self.version,self.curator,self.branches[0])
        self.assertEqual([row['goods_id'] for row in rows],[self.good.pk])
        self.assertIsNone(rows[0]['k0'])
        book=load_workbook(curator_workbook(self.curator,self.branches[0],self.version))
        self.assertEqual(book.active.cell(2,1).value,self.good.pk)
        self.assertIsNone(book.active.cell(2,3).value)
        self.assertEqual(book.active.max_row,2);book.close()

    def test_migration_uses_audit_and_preserves_historical_version(self):
        self.legacy()
        migration=import_module('admin_motivation.migrations.0058_global_product_matrix')
        from types import SimpleNamespace
        migration.clean(apps,SimpleNamespace(connection=connection))
        self.assertEqual(CoefficientEditLog.objects.get(version=self.version).changed_count,6)
        self.assertFalse(SubdivisionCoeff.objects.filter(goods=self.orphan).exists())
        self.legacy();models.QuerySet.update(GlobalCoeffVersion.objects.filter(pk=self.version.pk),status='approved')
        from types import SimpleNamespace
        migration.clean(apps,SimpleNamespace(connection=connection))
        self.assertTrue(SubdivisionCoeff.objects.filter(goods=self.orphan).exists())
        self.assertEqual(clean_draft(self.version.pk),0)

    def test_new_version_does_not_copy_local_only_history(self):
        self.legacy()
        self.local(SubdivisionCoeff,self.good,self.branches[0]).save()
        new=create_version(date(2031,1,1),source_version=self.version.pk)
        self.assertTrue(SubdivisionCoeff.objects.filter(version=new,goods=self.good).exists())
        for model in (SubdivisionCoeff,SubdivisionDirectorCoeff,CuratorCoefficient):
            self.assertFalse(model.objects.filter(version=new,goods=self.orphan).exists())
            self.assertTrue(model.objects.filter(version=self.version,goods=self.orphan).exists())
