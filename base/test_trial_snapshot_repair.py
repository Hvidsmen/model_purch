from datetime import datetime,timezone
from django.contrib.auth.models import User,Group
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase,SimpleTestCase
from django.db import transaction
from portal.trial_snapshot_repair import same_millisecond,restore_dates,restore_links,restore_references


class TimestampPrecisionTests(SimpleTestCase):
    def test_only_fixture_millisecond_truncation_is_accepted(self):
        value=datetime(2026,12,6,1,2,3,123456,tzinfo=timezone.utc)
        self.assertTrue(same_millisecond(value,value.replace(microsecond=123000)))
        self.assertFalse(same_millisecond(value,value.replace(microsecond=124000)))
        self.assertFalse(same_millisecond(value,None))


class SnapshotRepairTests(TestCase):
    def test_restore_exact_microseconds_without_modifying_other_fields(self):
        full=datetime(2026,12,6,1,2,3,123456,tzinfo=timezone.utc)
        user=User.objects.create(username='repair-time',date_joined=full.replace(microsecond=123000))
        source={'id':user.pk,'last_login':None,'date_joined':full}
        self.assertEqual(restore_dates(User,[source]),1)
        user.refresh_from_db()
        self.assertEqual(user.date_joined,full)
        self.assertEqual(user.username,'repair-time')
        self.assertEqual(restore_dates(User,[source]),0)

    def test_unexplained_difference_aborts_and_rolls_back_prior_repairs(self):
        full=datetime(2026,12,6,1,2,3,123456,tzinfo=timezone.utc)
        first=User.objects.create(username='first-time',date_joined=full.replace(microsecond=123000))
        second=User.objects.create(username='second-time',date_joined=full.replace(year=2025))
        with self.assertRaises(ValidationError),transaction.atomic():
            restore_dates(User,[{'id':user.pk,'last_login':None,'date_joined':full} for user in (first,second)])
        first.refresh_from_db();self.assertEqual(first.date_joined.microsecond,123000)

    def test_missing_links_only_and_idempotency(self):
        user=User.objects.create(username='repair-links');group=Group.objects.create(name='repair-links')
        through=User.groups.through
        self.assertEqual(restore_links(through,[(user.pk,group.pk)]),1)
        self.assertEqual(restore_links(through,[(user.pk,group.pk)]),0)
        with self.assertRaises(ValidationError):restore_links(through,[])

    def test_reference_pk_preserved_and_conflicts_rejected(self):
        rows=list(Group.objects.values())
        missing={'id':999999,'name':'repaired-reference'}
        self.assertEqual(restore_references(Group,[*rows,missing]),1)
        self.assertEqual(Group.objects.get(pk=999999).name,missing['name'])
        with self.assertRaises(ValidationError):restore_references(Group,[*rows,{**missing,'name':'conflict'}])

    def test_production_guard(self):
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):call_command('sqlserver_trial_repair')
