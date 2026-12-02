"""Local scheduler supervised by the portal's start.ps1 process."""
import logging
import time
from django.core.management.base import BaseCommand
from django.db import close_old_connections
from admin_motivation.services.main_calculation_job import tick

logger=logging.getLogger(__name__)


class Command(BaseCommand):
    help='Run the durable main calculation schedule while the portal is active.'

    def add_arguments(self,parser):parser.add_argument('--once',action='store_true')

    def handle(self,*args,**options):
        while True:
            try:
                close_old_connections()
                tick()
            except Exception:
                logger.exception('Main calculation scheduler tick failed; retry in 30 seconds')
            finally:close_old_connections()
            if options['once']:return
            time.sleep(30)
