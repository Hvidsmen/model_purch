from django.core.management.base import BaseCommand
from django.db import transaction

from base.planning_sb import ensure_section_groups


class Command(BaseCommand):
    help = 'Создать недостающие группы новых разделов Портала SB без назначения сотрудников.'
    requires_system_checks = []  # The updater checked this exact release before activation.

    @transaction.atomic
    def handle(self, **options):
        ensure_section_groups()
