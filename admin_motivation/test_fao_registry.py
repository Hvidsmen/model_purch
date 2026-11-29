from datetime import date
from decimal import Decimal
from unittest.mock import patch,MagicMock
from contextlib import nullcontext
from django.core import signing
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from .test_distribution_stages import ClosingWorkflowTests
from .test_fao_review import source_rows
from .models import FaoDocument,FaoReview,FaoCorrection,FaoReviewDocument,Subdivision
from .services import fao_registry as registry,fao_review


class FaoRegistryTests(TestCase):
    setUp=ClosingWorkflowTests.setUp

    def document(self,branch=None,number='123'):
        return FaoDocument.objects.create(subdivision=branch or self.branch,number=number,document_date=date(2026,5,1),execution=self.run,original_amount=100,rows=source_rows(),source_hash=number)

    def token(self,document,year=2026,quarter=3):
        return signing.dumps(dict(branch=document.subdivision_id,number=document.number,date=document.document_date.isoformat(),execution=self.run.pk,year=year,quarter=quarter),salt=registry.SALT)

    def add(self,document):
        with patch('admin_motivation.services.fao_review.timezone.localdate',return_value=date(2026,8,15)):
            return registry.add(self.finance,2026,3,self.token(document))

    def test_selection_is_document_first_and_add_is_persistent_idempotent_and_scoped(self):
        self.client.force_login(self.finance)
        url=reverse('motivation_fao_review')
        page=self.client.get(url,{'year':2026,'quarter':3})
        self.assertContains(page,'Номер документа');self.assertNotContains(page,'Открыть подразделение')
        self.assertNotContains(page,'name="subdivision"')
        document=self.document()
        with patch('admin_motivation.services.fao_review.timezone.localdate',return_value=date(2026,8,15)):
            response=self.client.post(url,dict(action='add',year=2026,quarter=3,choice=self.token(document)))
        self.assertEqual(response.status_code,302)
        self.add(document)
        self.assertEqual(FaoReview.objects.count(),1);self.assertEqual(FaoReviewDocument.objects.count(),1)
        page=self.client.get(response.url)
        self.assertContains(page,'РТУ на проверке');self.assertContains(page,'123')
        self.assertEqual(len(page.context['queue']),1)
        other=Subdivision.all_objects.create(subdivision_key='Other queue',subdivision_name='Other queue',subdivision_global='Other',chanel=self.branch.chanel)
        self.add(self.document(other,'456'))
        page=self.client.get(response.url);self.assertEqual(len(page.context['queue']),2)
        self.assertEqual({r['document'].subdivision_id for r in page.context['queue']},{self.branch.pk,other.pk})

    def test_dialog_saves_new_date_amount_and_cumulative_premium_without_changing_original(self):
        self.client.force_login(self.finance)
        document=self.document();entry=self.add(document);url=reverse('motivation_fao_review')
        original=document.rows.copy()
        response=self.client.get(url,dict(year=2026,quarter=3,document=document.pk))
        self.assertContains(response,'data-fao-dialog');self.assertContains(response,'Изначальная премия')
        self.assertEqual(response.context['opened']['initial_premium'],Decimal('4.20'))
        body=dict(action='adjust',year=2026,quarter=3,document=document.pk,review=entry.review_id,revision=entry.review.revision,new_amount='80',correction_date='2026-08-01')
        self.assertEqual(self.client.post(url,body).status_code,302)
        row=registry.entries(2026,3)[0]
        self.assertEqual((row['current_amount'],row['initial_premium'],row['current_premium'],row['premium_change']),(80,Decimal('4.20'),Decimal('3.36'),Decimal('-.84')))
        self.assertEqual(row['current_dates'],['2026-08-01'])
        self.client.post(url,body);self.assertEqual(FaoCorrection.objects.count(),1)
        entry.review.refresh_from_db();body.update(revision=entry.review.revision,new_amount='90',correction_date='2026-08-05')
        self.client.post(url,body)
        row=registry.entries(2026,3)[0]
        self.assertEqual(row['premium_change'],Decimal('-.42'))
        self.assertEqual(row['current_premium'],Decimal('3.78'))
        self.assertEqual(len(row['history']),2)
        document.refresh_from_db();self.assertEqual(document.original_amount,100);self.assertEqual(document.rows,original)
        self.assertEqual(list(FaoCorrection.objects.values_list('delta',flat=True)),[Decimal('-20'),Decimal('10')])
        self.assertTrue(all(r['ДатаЗакрытияСделки']=='2026-08-05' for r in FaoCorrection.objects.last().payload))

    def test_preview_is_readonly_and_rejected_or_cross_period_requests_do_not_mutate(self):
        self.client.force_login(self.finance);doc=self.document();entry=self.add(doc);url=reverse('motivation_fao_review')
        body=dict(action='preview',year=2026,quarter=3,document=doc.pk,review=entry.review_id,revision=entry.review.revision,new_amount=80,correction_date='2026-08-01')
        response=self.client.post(url,body);self.assertEqual(response.context['preview']['delta'],-20)
        self.assertEqual(FaoCorrection.objects.count(),0)
        body.update(action='adjust',correction_date='2026-11-01');self.client.post(url,body)
        self.assertEqual(FaoCorrection.objects.count(),0)
        body.update(quarter=4,correction_date='2026-11-01');self.assertEqual(self.client.post(url,body).status_code,404)
        self.assertEqual(self.client.get(url,dict(year=2026,quarter=4,document=doc.pk)).status_code,404)
        with self.assertRaises(ValidationError):registry.add(self.finance,2026,4,self.token(doc))
        with self.assertRaises(ValidationError):registry.add(self.finance,2026,3,'tampered')
        self.client.force_login(self.ceo)
        self.assertEqual(self.client.get(url,dict(action='documents',year=2026,quarter=3)).status_code,403)

    def test_closed_period_blocks_add_save_and_reopen(self):
        doc=self.document();entry=self.add(doc)
        with patch('admin_motivation.services.period_closure.ensure_open',side_effect=ValidationError('Период закрыт ФАО')):
            with self.assertRaises(ValidationError):registry.add(self.finance,2026,3,self.token(doc))
            with self.assertRaises(ValidationError):fao_review.adjust(self.finance,entry.review_id,entry.review.revision,doc.pk,80,date(2026,8,1))
        self.assertEqual(FaoCorrection.objects.count(),0)

    def test_finish_retains_queue_and_history_and_reopen_uses_new_cycle(self):
        doc=self.document();entry=self.add(doc)
        correction=fao_review.adjust(self.finance,entry.review_id,entry.review.revision,doc.pk,80,date(2026,8,1))
        entry.review.refresh_from_db();done=fao_review.finish(self.finance,entry.review_id,entry.review.revision)
        self.client.force_login(self.finance);url=reverse('motivation_fao_review')
        with patch('admin_motivation.services.fao_review.timezone.localdate',return_value=date(2026,8,15)):
            response=self.client.post(url,dict(action='reopen',year=2026,quarter=3,entry=entry.pk,revision=done.revision))
        self.assertEqual(response.status_code,302)
        current=registry.entries(2026,3)[0]
        self.assertNotEqual(current['review'].pk,done.pk);self.assertEqual(len(current['history']),1)
        self.assertEqual(current['current_premium'],Decimal('3.36'))
        current['review'].refresh_from_db()
        fao_review.adjust(self.finance,current['review'].pk,current['review'].revision,doc.pk,90,date(2026,8,10))
        self.assertEqual(FaoCorrection.objects.last().delta,10)
        self.assertEqual(registry.entries(2026,3)[0]['current_premium'],Decimal('3.78'))

    def test_choices_use_bound_query_three_labels_signed_token_and_close_connection(self):
        cursor=MagicMock();connection=MagicMock();connection.cursor.return_value=cursor
        cursor.fetchall.return_value=[(self.branch.subdivision_key,'123',date(2026,5,1),date(2026,5,20),date(2026,5,20))]
        with patch.object(registry,'source_execution',return_value=self.run),patch('admin_motivation.conns.connect_database',return_value=(connection,cursor)),patch('admin_motivation.services.reports_next.current_run',return_value=nullcontext()):
            data=registry.choices(self.finance,2026,3,"12%'_")
        self.assertEqual(data['results'][0]['document_date'],'01.05.2026')
        self.assertEqual(data['results'][0]['ozs_date'],'20.05.2026')
        decoded=signing.loads(data['results'][0]['token'],salt=registry.SALT)
        self.assertEqual(decoded['branch'],self.branch.pk)
        sql,pattern=cursor.execute.call_args.args
        self.assertNotIn("12%'_",sql);self.assertIn('~%',pattern);self.assertIn('~_',pattern)
        connection.close.assert_called_once()

    def test_legacy_history_backfill_is_retained_and_idempotent(self):
        from importlib import import_module
        from types import SimpleNamespace
        from django.apps import apps
        from django.db import connection
        document=self.document();entry=self.add(document)
        fao_review.adjust(self.finance,entry.review_id,entry.review.revision,document.pk,80,date(2026,8,1))
        FaoReviewDocument.objects.all().delete()
        migration=import_module('admin_motivation.migrations.0059_fao_document_queue')
        migration.preserve_queue(apps,SimpleNamespace(connection=connection))
        migration.preserve_queue(apps,SimpleNamespace(connection=connection))
        self.assertEqual(FaoReviewDocument.objects.count(),1)
        self.assertEqual(registry.entries(2026,3)[0]['premium_change'],Decimal('-.84'))

    def test_finish_http_keeps_saved_delta_and_starts_existing_calculation_workflow(self):
        self.client.force_login(self.finance);doc=self.document();entry=self.add(doc)
        fao_review.adjust(self.finance,entry.review_id,entry.review.revision,doc.pk,80,date(2026,8,1))
        entry.review.refresh_from_db()
        with patch('admin_motivation.services.fao_review.recalculate') as recalculate:
            response=self.client.post(reverse('motivation_fao_review'),dict(action='finish',year=2026,quarter=3,review=entry.review_id,revision=entry.review.revision))
        self.assertEqual(response.status_code,302);recalculate.assert_called_once()
        entry.review.refresh_from_db();self.assertEqual(entry.review.state,'completed')
        self.assertEqual(FaoCorrection.objects.get().delta,-20)

    def test_another_document_can_join_an_existing_reopened_cycle(self):
        first=self.add(self.document());second=self.add(self.document(number='456'))
        done=fao_review.finish(self.finance,first.review_id,first.review.revision)
        with patch('admin_motivation.services.fao_review.timezone.localdate',return_value=date(2026,8,15)):
            new=registry.reopen(self.finance,first.pk,done.revision,2026,3)
            joined=registry.reopen(self.finance,second.pk,done.revision,2026,3)
        self.assertEqual(new.pk,joined.pk)
        self.assertEqual(FaoReviewDocument.objects.filter(review=new).count(),2)

    def test_other_quarter_does_not_block_branch_but_same_document_is_protected(self):
        first=self.document(number='first')
        old=self.add(first)
        second=self.document(number='second')
        with patch('admin_motivation.services.fao_review.timezone.localdate',return_value=date(2026,11,29)):
            new=registry.add(self.finance,2026,1,self.token(second,quarter=1))
            self.assertEqual(new.review.quarter,1)
            self.assertNotEqual(new.review_id,old.review_id)
            self.assertEqual(registry.add(self.finance,2026,1,self.token(second,quarter=1)).pk,new.pk)
            with self.assertRaisesMessage(ValidationError,'3 квартал 2026'):
                registry.add(self.finance,2026,1,self.token(first,quarter=1))
        self.assertEqual(FaoReview.objects.filter(subdivision=self.branch,state='open').count(),2)
