from datetime import date
from decimal import Decimal
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models
from django.test import TestCase
from django.urls import reverse
from . import test_shared_versions
from .models import (GlobalCoeffVersion, GlobalDirectorCoeff, SubdivisionDirectorCoeff,
                     CuratorCoefficient, CuratorEmployee, DirectorEmployee, DiscountSegment)
from .services.versions import create_version, restore_as_draft, effective_version
from .services.approval import review_approval, approve_review


class VersionReserveTests(TestCase):
    setUp = test_shared_versions.SharedMotivationVersionTests.setUp

    def prepare(self):
        reserve = create_version(date(2027, 1, 1), 'Резерв', self.first.pk)
        reserve.payout_threshold = Decimal('.85')
        from .test_individual_rules import rule
        reserve.individual_rules = [rule()]
        reserve.save()
        director = DirectorEmployee.objects.create(full_name='Директор')
        curator = CuratorEmployee.objects.create(full_name='Куратор')
        values = dict(version=reserve, goods=self.good, k0=Decimal('.12'), k1=Decimal('.23'),
                      variation_calculate=self.variation)
        GlobalDirectorCoeff.objects.create(**values)
        SubdivisionDirectorCoeff.objects.create(**values, subdivision=self.sub, employee=director)
        CuratorCoefficient.objects.create(**values, subdivision=self.sub, employee=curator)
        DiscountSegment.objects.create(version=reserve, type_discount='Reserve', o0=Decimal('.13'))
        current = create_version(date(2027, 1, 1), 'Новая', reserve.pk, allow_overwrite=True)
        current.coefficients.update(motivation_coeff=.9)
        approve_review(review_approval(current)['token'], confirm_overwrite=True)
        self.actor = self.client.session['_auth_user_id']
        from django.contrib.auth.models import User
        self.actor = User.objects.get(pk=self.actor)
        reserve.refresh_from_db()
        current.refresh_from_db()
        return reserve, current

    def restore(self, reserve, current):
        return restore_as_draft(self.actor, reserve.pk, reserve.revision, current.pk)

    def test_full_copy_preserves_reserve_and_active_until_explicit_approval(self):
        reserve, current = self.prepare()
        before = reserve.revision
        restored = self.restore(reserve, current)
        reserve.refresh_from_db(); current.refresh_from_db()
        self.assertEqual((reserve.status, reserve.revision), ('draft', before))
        self.assertEqual(current.status, 'approved')
        self.assertEqual(effective_version(date(2027, 2, 1)).pk, current.pk)
        self.assertEqual(restored.status, 'draft')
        self.assertEqual(restored.effective_from, reserve.effective_from)
        self.assertEqual(restored.payout_threshold, reserve.payout_threshold)
        self.assertEqual(restored.individual_rules, reserve.individual_rules)
        self.assertEqual(restored.planning_rules, reserve.planning_rules)
        self.assertEqual(restored.fallback_variation, reserve.fallback_variation)
        for model in (self.global_coeff.__class__, self.local_coeff.__class__, self.manager.__class__,
                      GlobalDirectorCoeff, SubdivisionDirectorCoeff, CuratorCoefficient, DiscountSegment):
            def values(v):
                return [{k: value for k, value in row.items() if k not in ('id', 'version_id')}
                        for row in model.objects.filter(version=v).order_by('pk').values()]
            self.assertEqual(values(restored), values(reserve), model.__name__)
        self.assertEqual(restored.edit_history.get().changes[0]['after']['id'], reserve.pk)
        token = review_approval(restored)['token']
        with self.assertRaises(ValidationError):
            approve_review(token)
        approve_review(token, confirm_overwrite=True)
        current.refresh_from_db(); reserve.refresh_from_db()
        self.assertEqual(current.status, 'superseded')
        self.assertEqual(current.replaced_by_id, restored.pk)
        self.assertEqual(reserve.status, 'draft')
        self.assertEqual(effective_version(date(2027, 2, 1)).pk, restored.pk)
        self.assertEqual(current.coefficients.get().motivation_coeff, .9)

    def test_stale_and_review_conflicts_do_not_create_versions(self):
        reserve, current = self.prepare()
        count = GlobalCoeffVersion.objects.count()
        for revision, latest in ((reserve.revision+1, current.pk), (reserve.revision, reserve.pk)):
            with self.assertRaises(ValidationError):
                restore_as_draft(self.actor, reserve.pk, revision, latest)
        models.QuerySet.update(GlobalCoeffVersion.objects.filter(pk=current.pk), status='finance_review')
        with self.assertRaises(ValidationError):
            self.restore(reserve, current)
        self.assertEqual(GlobalCoeffVersion.objects.count(), count)

    def test_post_and_reserve_button_and_readonly_permissions(self):
        reserve, current = self.prepare()
        page = self.client.get(reverse('global_coeff_admin_motivation'), {'version': reserve.pk})
        self.assertContains(page, 'Вернуть в работу')
        response = self.client.post(reverse('gb_act'), {'action_button':'restore_version',
            'version':reserve.pk, 'revision':reserve.revision, 'latest_version':current.pk})
        restored = GlobalCoeffVersion.objects.order_by('-pk').first()
        self.assertRedirects(response, reverse('global_coeff_admin_motivation') + f'?version={restored.pk}')
        count = GlobalCoeffVersion.objects.count()
        self.client.post(reverse('gb_act'), {'action_button':'restore_version',
            'version':reserve.pk, 'revision':reserve.revision, 'latest_version':current.pk})
        self.assertEqual(GlobalCoeffVersion.objects.count(), count)
        from django.contrib.auth.models import User
        viewer = User.objects.create_user(username='reserve-viewer')
        with self.assertRaises(PermissionDenied):
            restore_as_draft(viewer, reserve.pk, reserve.revision, restored.pk)
