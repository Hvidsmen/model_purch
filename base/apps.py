from django.apps import AppConfig


class BaseConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'base'

    def ready(self):
        from . import sb_registry  # Register SB release checks before manage.py check.
        from portal.sqlserver_json import install
        install()
        from django.db.backends.signals import connection_created
        from portal.application_database import validate_connection
        connection_created.connect(validate_connection, dispatch_uid="base.portal_database_identity")
        from django.db.models.signals import post_migrate
        from .access import ensure_roles
        post_migrate.connect(ensure_roles, dispatch_uid="base.portal_roles")
