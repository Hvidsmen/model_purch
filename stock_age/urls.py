from django.urls import path

from . import views

app_name = "stock_age"
urlpatterns = [path("", views.report, name="report")]
