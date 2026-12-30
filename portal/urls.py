"""
URL configuration for portal project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from base import identity_views, group_views, user_views, update_views, admin_views, sales_planning_preview, sales_planning, sales_planning_groups
from base import sb_access, split_views
from django.contrib import admin
from django.contrib.auth.views import LoginView, LogoutView

from django.urls import include, path
from django.conf import settings
from base import smtp_views
from django.conf.urls.static import static

from base import split_planner_guide

if settings.PLANNING_SB_APPS:
    from base import planning_sb
    sb_patterns = [
        path('split-monitoring/', planning_sb.index, name='split_monitoring_index'),
        path('split-monitoring/updates/', update_views.updates, {'sb_only': True}, name='split_monitoring_updates'),
        path('accounts/updates/sb-start/', update_views.start, {'sb_only': True}, name='portal_update_sb_start'),
        path('split-monitoring/check-data/', planning_sb.check_data, name='sb_check_data'),
        path('', include('planning_portal.urls')),
    ]
else:
    from base import split_monitoring_update_views, split_monitoring_views
    sb_patterns = [
        path('split-monitoring/', split_monitoring_views.application, name='split_monitoring_index'),
        path('split-monitoring/updates/', split_monitoring_update_views.updates, name='split_monitoring_updates'),
        path('split-monitoring/stock-age/', include('stock_age.urls')),
        path('split-monitoring/<path:path>', split_monitoring_views.application, name='split_monitoring_asset'),
        path('card-api/<path:path>', split_monitoring_views.api, name='split_monitoring_api'),
    ]

urlpatterns = (sb_patterns + [
                   path('sales-planning/', sales_planning.index, name='sales_planning_index'),
                   path('sales-planning/guide/', split_planner_guide.guide, name='split_planner_guide'),
                   path('sales-planning/split/', sales_planning.split, name='sales_planning_split'),
                   path('sales-planning/scenarios/', split_views.scenarios, name='split_scenarios'),
                   path('sales-planning/scenarios/<int:pk>/', split_views.scenario, name='split_scenario'),
                   path('sales-planning/directories/', sales_planning.directories, name='sales_planning_directories'),
                   path('sales-planning/directories/channels/', sales_planning.directory, {'kind': 'channels'}, name='sales_planning_channels'),
                   path('sales-planning/directories/goods/', sales_planning.directory, {'kind': 'goods'}, name='sales_planning_goods'),
                   path('sales-planning/directories/groups/', sales_planning_groups.groups, name='sales_planning_groups'),
                   path('sales-planning/directories/groups/<int:pk>/', sales_planning_groups.detail, name='sales_planning_group_detail'),
                   path('accounts/administration/sales-planning-preview/', sales_planning_preview.preview, name='sales_planning_preview'),
                   path('accounts/administration/', admin_views.dashboard, name='portal_administration'),
                   path('accounts/windows/', identity_views.windows_login, name='portal_windows_login'),
                   path('accounts/smtp/', smtp_views.smtp_settings, name='portal_smtp'),
                   path('accounts/updates/', update_views.updates, name='portal_updates'),
                   path('accounts/updates/database-diagnostics/', update_views.database_diagnostics, name='portal_database_diagnostics'),
                   path('accounts/updates/start/', update_views.start, name='portal_update_start'),
                   path('accounts/updates/launch/<str:run_id>/', update_views.launch, name='portal_update_launch'),
                   path('accounts/updates/status/<str:run_id>/', update_views.status, name='portal_update_status'),
                   path('accounts/updates/credentials/<str:run_id>/', update_views.credentials, name='portal_update_credentials'),
                   path('accounts/updates/health/', update_views.health, name='portal_update_health'),
                   path('accounts/users/', user_views.users, name='portal_users'),
                   path('accounts/directory/email/', user_views.directory_email, name='portal_directory_email'),
                   path('accounts/directory/domains/', user_views.directory_domains, name='portal_directory_domains'),
                   path('accounts/directory/', user_views.directory, name='portal_directory_search'),
                   path('accounts/groups/', group_views.groups, name='portal_user_groups'),
                   path('accounts/report-authors/', identity_views.report_authors, name='portal_report_authors'),
                   path('accounts/preview/', identity_views.user_preview, name='portal_user_preview'),
                   path('accounts/preview/sb/<int:preview_target_id>/permissions/', sb_access.assign, name='portal_preview_sb_permissions'),
                   path('accounts/preview/stop/', identity_views.stop_preview, name='portal_stop_preview'),
                   path('accounts/login/', LoginView.as_view(template_name='base/login.html', redirect_authenticated_user=True), name='portal_login'),
                   path('accounts/logout/', LogoutView.as_view(), name='portal_logout'),
                   path('admin/', admin.site.urls),
                   path("plannging_system/", include("PlanningSystem.urls")),
                   path("ref_editor/", include("RefEditor.urls")),
                   path("", include("base.urls")),
                   path("admin_motivation", include("admin_motivation.urls")),
                   path("dashboards/", include("dashboards.urls")),
                   path("model_purch/", include("model_purch.urls")),



               ]
               + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
               + static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
               )


