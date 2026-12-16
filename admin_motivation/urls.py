from . import individual_rule_views
from . import dimension_exclusion_views
from . import group_rule_views, planning_group_rename_views, product_removal_views
from . import exclusion_views,subdivision_directory_views
from . import reports_director_scenarios, reports_integral_2026, reports_2025, editor_views, reports_next_views, reports_all_2026, coverage_views, review_views, balancing_views, discount_views, operation_views, views, plan_views, comparison_views, director_views, report_views
from django.urls import include, path
from . import version_threshold_views
from . import report_navigation_views,coefficient_iteration_views,coefficient_iteration_run_views

from . import structure_views
from . import shareholder_views

from . import global_from_branches_views
from . import curator_views, curator_matrix_views

from . import premium_distribution_views, sales_employee_views, closing_details_views, fao_views, calculation_guide_views

from . import staff_plan_views
from . import employee_import_views

from . import how_calculated_views
from . import report_check

urlpatterns = [
    path('reports-next/calculation-guide/<uuid:pk>/',how_calculated_views.guide,name='motivation_calculation_guide_2026'),
    path('reports-next/how-calculated/<uuid:pk>/',how_calculated_views.report,name='motivation_how_calculated'),
    path('reports-next/how-calculated/<uuid:pk>/details/<int:summary_id>/<int:position>/',how_calculated_views.coefficient_details,name='motivation_coefficient_details'),
    path('main-calculations/',structure_views.calculations,name='motivation_main_calculations'),
    path('reports/moscow-2026/',structure_views.moscow_reports,name='motivation_moscow_reports'),
    path('reports/main-plan-2027/<int:pk>/',structure_views.plan_report,name='motivation_main_plan_report'),
    path('versions/payout-threshold/',version_threshold_views.save,name='motivation_version_payout_threshold'),
    path('staff-plan-2027/',staff_plan_views.page,name='motivation_staff_plan'),
    path('staff-plan-2027/<int:pk>/',staff_plan_views.page,name='motivation_staff_plan_result'),
    path('employee-import/<str:kind>/', employee_import_views.import_names, name='motivation_employee_import'),
    path('politicians/', employee_import_views.politicians, name='motivation_politicians'),
    path('calculation-guide/',calculation_guide_views.page,name='motivation_calculation_guide'),
    path('fao-review/',fao_views.page,name='motivation_fao_review'),
    path('distributions/<int:pk>/paid/',fao_views.paid,name='motivation_distribution_paid'),
    path('versions/products/remove/',product_removal_views.page,name='motivation_product_removal'),
    path('versions/planning-groups/rename/',planning_group_rename_views.page,name='motivation_planning_group_rename'),
    path('coefficients/from-subdivisions/',global_from_branches_views.page,name='motivation_global_from_subdivisions'),
    path('curator-coefficients/copy-global/',curator_views.copy_global,name='motivation_curator_copy_global'),
    path('curator-coefficients/global/',curator_views.global_rates,name='motivation_curator_global_rates'),
    path('curator-coefficients/import/',curator_matrix_views.page,name='motivation_curator_matrix_import'),
    path('curator-coefficients/',curator_views.coefficient_workspace,name='motivation_curator_coefficients'),
    path('backoffice-employees/', sales_employee_views.directory, {'backoffice': True}, name='motivation_backoffice_employees'),
    path('sales-employees/',sales_employee_views.directory,name='motivation_sales_employees'),
    path('distributions/comparisons/',closing_details_views.comparisons,name='motivation_closing_comparisons'),
    path('distributions/coefficients/<int:subdivision_id>/',closing_details_views.dialog,name='motivation_closing_details'),
    path('distributions/',premium_distribution_views.index,name='motivation_distributions'),
    path('distributions/preview-allocation/', premium_distribution_views.preview_allocation, name='motivation_preview_allocation'),
    path('distributions/preview-kpi/', premium_distribution_views.preview_director_kpi, name='motivation_preview_director_kpi'),
    path('distributions/<int:pk>/',premium_distribution_views.detail,name='motivation_distribution_detail'),
    path('curators/',curator_views.directory,name='motivation_curators'),
    path('curators/<int:pk>/rates/',curator_views.rates,name='motivation_curator_rates'),
    path('reports-next/shareholders/',shareholder_views.index,name='motivation_shareholders'),
    path('reports-next/shareholders/<uuid:pk>/archive/',shareholder_views.archive,name='motivation_shareholder_archive'),
    path('reports-next/shareholders/<uuid:pk>/status/',shareholder_views.status,name='motivation_shareholder_status'),
    path('reports-next/shareholders/<uuid:pk>/<str:kind>/',shareholder_views.report,name='motivation_shareholder_report'),
    path('directories/exclusions/groups/',dimension_exclusion_views.directory,{'dimension':'groups'},name='motivation_groups_exclusion_directory'),
    path('directories/exclusions/channels/',dimension_exclusion_views.directory,{'dimension':'channels'},name='motivation_channels_exclusion_directory'),
    path('directories/subdivisions/',subdivision_directory_views.directory,name='motivation_subdivision_directory'),
    path('directories/exclusions/',exclusion_views.directory,name='motivation_exclusion_directory'),
    path('coefficient-iterations/<int:pk>/calculations/',coefficient_iteration_run_views.calculations,name='motivation_coefficient_iteration_calculations'),
    path('coefficient-iterations/',coefficient_iteration_views.upload,name='motivation_coefficient_iteration_upload'),
    path('coefficient-iterations/<int:pk>/',coefficient_iteration_views.review,name='motivation_coefficient_iteration_mapping'),
    path('coefficients/editor/check/',editor_views.check,name='motivation_editor_check'),
    path('coefficients/history/<int:log_id>.csv', operation_views.coefficient_edit_log, name='motivation_coefficient_edit_log'),
    path('reports-next/', report_navigation_views.catalog, name='motivation_reports_next'),
    path('reports-next/director-scenarios/', reports_director_scenarios.report, name='motivation_report_director_scenarios'),
    path('reports-next/integral-2026/', reports_integral_2026.report, name='motivation_report_integral_2026'),
    path('reports-next/year-2025/', reports_2025.report, name='motivation_report_2025'),
    path('reports-next/year-2026/', reports_all_2026.report, name='motivation_report_all_2026'),
    path('reports-next/<str:kind>/', reports_next_views.report, name='motivation_report_next'),
    path('coefficients/coverage/repair-all/', coverage_views.repair_all, name='motivation_coverage_repair_all'),
    path('coefficients/coverage/repair/', coverage_views.repair, name='motivation_coverage_repair'),
    path('coefficients/coverage/', coverage_views.coverage, name='motivation_coefficient_coverage'),
    path('versions/fallback-formula/', coverage_views.save_formula, name='motivation_fallback_formula'),
    path('versions/individual-rules/',individual_rule_views.workspace,name='motivation_individual_rules'),
    path('versions/planning-groups/',group_rule_views.workspace,name='motivation_planning_group_rules'),
    path('reviews/', review_views.reviews, name='motivation_reviews'),
    path('reviews/<int:review_id>/', review_views.review_detail, name='motivation_review'),
    path('coefficients/balancing/', balancing_views.balancing, name='motivation_coefficient_balancing'),
    path('versions/reopen/<int:log_id>/snapshot/', operation_views.version_reopen_snapshot, name='motivation_version_reopen_snapshot'),
    path('coefficients/bulk-formula/', operation_views.bulk_coefficient_formula, name='motivation_bulk_formula'),
    path('versions/reopen/', operation_views.reopen_coefficient_version, name='motivation_version_reopen'),
    path('discount-segments/', discount_views.discount_segments, name='motivation_discount_segments'),
    path('administration/calculations/prepared-sales/monitor/', operation_views.prepared_sales_monitor, name='motivation_prepared_sales_monitor'),
    path('administration/calculations/<int:job_id>/monitor/', operation_views.calculation_monitor, name='motivation_calculation_monitor'),
    path('administration/calculations/main-monitor/', operation_views.main_job_monitor, name='motivation_main_job_monitor'),
    path('administration/calculations/', operation_views.calculations, name='motivation_calculations'),
    path('administration/subdivision-merge/', operation_views.merge_subdivisions, name='motivation_subdivision_merge'),
    path("directors/coefficients/import/", director_views.director_coeff_import, name="motivation_director_coeff_import"),
    path("coefficients/template/", views.download_coefficient_template, name="motivation_global_template"),
    path("coefficients/template/<int:subdivision>/", views.download_coefficient_template, name="motivation_subdivision_template"),
    path("copy_group/", director_views.coefficient_group_copy, name="motivation_copy_group"),
    path("directors/", director_views.director_directory, name="motivation_director_directory"),
    path("reports/", structure_views.reports, name="motivation_reports"),
    path('reports/check/<uuid:pk>/', report_check.check, name='motivation_report_check'),
    path("reports/plan-summary/", report_navigation_views.legacy_report, {'kind': 'plan-summary'}, name="motivation_plan_summary"),
    path("reports/<str:kind>/", report_navigation_views.legacy_report, name="motivation_report"),
    path("director_coefficients/global", director_views.director_coefficients, name="motivation_directors_global"),
    path("director_coefficients/local", director_views.director_coefficients, {"local": True}, name="motivation_directors_local"),
    path("coefficient_comparison", comparison_views.comparison_action, name="motivation_coefficient_comparison"),
    path("sales_plans", plan_views.sales_plans, name="motivation_sales_plans"),
    path("sales_plans/<int:scenario_id>", plan_views.sales_plans, name="motivation_sales_plan"),
    path("", views.index, name="index_admin_motivation"),
    path("global_coeff", views.gloabal_coeff, name="global_coeff_admin_motivation"),
    path("goods_matrix", views.goods_matrix, name="goods_matrix_admin_motivation"),
    path("coeff_subdivisions_admin_motivation/<int:subdivision>", views.coef_one_sub,
         name="coeff_subdivisions_admin_motivation"),
    path("gb_act", views.gloabal_coeff_action, name="gb_act"),
    path("sub_act/<int:subdivision>", views.sub_act, name="sub_act"),
    path("loader_motive", views.loader_motive, name="loader_motive"),

]
