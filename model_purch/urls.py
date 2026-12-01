from django.urls import path
from . import views_goods_comparison
from . import views_goods_fill
from . import views_model_ddp
from . import views_warning_reviews
from . import views, views_freight
from . import  views_graph
from . import views_plan_parameters
from . import views_goods_directory, views_goods_presence, views_scenario_setup
from . import views_purchase_excel
urlpatterns = [
    path('goods-comparison/',views_goods_comparison.comparison,name='goods_comparison'),
    path('pggoods/<int:scenario_id>/fill/', views_goods_fill.fill, name='goods_fill'),
    path('model-ddp/<int:pk>/load-stream/', views_model_ddp.load_stream, name='model_ddp_load_stream'),
    path('model-ddp/', views_model_ddp.index, name='model_ddp_index'),
    path('model-ddp/<int:pk>/', views_model_ddp.detail, name='model_ddp_detail'),
    path('model-ddp/<int:pk>/export/', views_model_ddp.export, name='model_ddp_export'),
    path('pggoods/<int:pk>/review-warning/', views_warning_reviews.review_warning, name='review_goods_warning'),
    path('calculations/prepare-data/', views.prepare_calculation_data, name='prepare_calculation_data'),
    path('scenarios/<int:scenario_id>/dismiss-setup/', views_scenario_setup.dismiss_setup, name='dismiss_scenario_setup'),
    path('pggoods/<int:pk>/sources/', views_goods_presence.goods_presence, name='goods_presence'),
    path('pggoods/<int:scenario_id>/refresh-directory/', views_goods_directory.refresh_directory, name='refresh_goods_directory'),
    path('purch/export/', views_purchase_excel.export_purchases, name='export_purchases'),
    path('purch/import/', views_purchase_excel.import_purchases, name='import_purchases'),
    path('goods-plan-parameters/<int:scenario_id>/', views_plan_parameters.plan_parameters, name='goods_plan_parameters'),
    path('goods-groups/', views.goods_groups, name='goods_groups'),
    path("freight/", views_freight.freight_page, name="freight"),
    path("freight/copy/", views_freight.copy_freight, name="copy_freight"),
    # ==============================================================================
    # PGGoods
    # ==============================================================================
    path('pggoods_list', views.pggoods_list, name='pggoods_list'),
    path('pggoods/<int:pk>/edit/', views.edit_pggoods, name='edit_pggoods'),
    path('pggoods/<int:pk>/delete/', views.delete_pggoods, name='delete_pggoods'),
    path('pggoods/bulk-update/', views.bulk_update_pggoods, name='bulk_update_pggoods'),
    path('pggoods/export/', views.export_to_excel, name='export_pggoods'),
    path('pggoods/import/', views.import_from_excel, name='import_from_excel'),

    # ==============================================================================
    # Сценарии
    # ==============================================================================
    path('', views.scenario_list, name='scenario_list_base'),
    path('scenarios/', views.scenario_list, name='scenario_list'),
    path('scenarios/export-sql/', views.bulk_export_scenarios, name='bulk_export_scenarios'),
    path('scenarios/archive/', views.scenario_archive, name='scenario_archive'),
    path('scenarios/<int:pk>/restore/', views.scenario_restore, name='scenario_restore'),
    path('scenarios/create/', views.scenario_create, name='scenario_create'),
    path('scenarios/<int:pk>/edit/', views.scenario_edit, name='scenario_edit'),
    path('scenarios/<int:pk>/delete/', views.scenario_delete, name='scenario_delete'),

    # ==============================================================================
    # Purch (Закупки)
    # ==============================================================================
    path('purch/', views.purch_list, name='purch_list'),
    path('purch/create/', views.purch_create, name='purch_create'),
    path('purch/<int:pk>/edit/', views.purch_edit, name='purch_edit'),
    path('purch/<int:pk>/delete/', views.purch_delete, name='purch_delete'),

    path('pggoods/copy/', views.copy_pggoods_from_scenario, name='copy_pggoods_from_scenario'),
    path('scenarios/<int:pk>/export-sql/', views.export_scenario_to_sql, name='export_scenario_to_sql'),

    # Страница результатов
    path('results/', views.results_page, name='results_page'),

    # API для пошагового алгоритма
    path('api/algorithm/start/', views.start_algorithm_api, name='start_algorithm_api'),
    path('api/algorithm/<int:run_id>/cancel/', views.cancel_algorithm_api, name='cancel_algorithm_api'),
    path('api/algorithm/<int:run_id>/execute-next/', views.execute_next_step_api, name='execute_next_step_api'),
    path('api/algorithm/<int:run_id>/status/', views.get_algorithm_status_api, name='get_algorithm_statuэ'),

    path('stock-chart/', views_graph.stock_chart_page, name='stock_chart_page'),
    path('api/stock-chart-data/', views_graph.stock_chart_data_api, name='stock_chart_data_api')
]
