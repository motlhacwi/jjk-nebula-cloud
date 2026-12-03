from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("health/", views.health, name="health"),
    # --- STEP 7 ---
    path("catalogue/", views.catalogue, name="catalogue"),
    path("catalogue/<int:pk>/", views.offering_detail, name="offering_detail"),
    # --- STEP 8 ---
    path("requests/new/", views.request_create, name="request_create"),
    path("requests/", views.request_list, name="request_list"),
    path("requests/<int:pk>/", views.request_detail, name="request_detail"),
    path("requests/<int:pk>/transition/", views.request_transition, name="request_transition"),
    path("requests/<int:pk>/assign/", views.request_assign, name="request_assign"),
    # --- STEP 9 ---
    path("requests/<int:pk>/provision/", views.provision, name="provision"),
    path("services/", views.instance_list, name="instance_list"),
    path("services/<int:pk>/", views.instance_detail, name="instance_detail"),
    path("services/<int:pk>/transition/", views.instance_transition, name="instance_transition"),
    path("services/<int:pk>/activate/", views.instance_activate, name="instance_activate"),
    # --- STEP 10 ---
    path("tickets/", views.ticket_list, name="ticket_list"),
    path("tickets/new/", views.ticket_create, name="ticket_create"),
    path("tickets/<int:pk>/", views.ticket_detail, name="ticket_detail"),
    path("tickets/<int:pk>/transition/", views.ticket_transition, name="ticket_transition"),
    # --- STEP 11 ---
    path("dashboard/", views.dashboard, name="dashboard"),
    path("reports/services/", views.report_services, name="report_services"),
    path("reports/performance/", views.report_performance, name="report_performance"),
    path("audit/", views.audit_list, name="audit_list"),
]
