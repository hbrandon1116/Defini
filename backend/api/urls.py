from django.urls import re_path
from . import views

urlpatterns = [
    re_path(r"^auth/csrf/?$", views.auth_csrf),
    re_path(r"^auth/login/?$", views.auth_login),
    re_path(r"^auth/logout/?$", views.auth_logout),
    re_path(r"^auth/me/?$", views.auth_me),
    re_path(r"^categories/?$", views.categories),
    re_path(r"^categories/(?P<pk>[^/]+)/?$", views.category_detail),
    re_path(r"^categories/restore/(?P<pk>[^/]+)/?$", views.category_restore),
    re_path(r"^trashbox/?$", views.trash_box),
    # Rutas de restauración y eliminación permanente
    re_path(r"^trashbox/restore/(?P<object_type>[^/]+)/(?P<pk>[^/]+)/?$", views.restore_any),
    re_path(r"^trashbox/destroy/(?P<object_type>[^/]+)/(?P<pk>[^/]+)/?$", views.destroy_any),
    re_path(r"^products/?$", views.products),
    re_path(r"^products/(?P<pk>[^/]+)/?$", views.product_detail),
    re_path(r"^movements/?$", views.movements),
    re_path(r"^sales/?$", views.sales),
    re_path(r"^sales/(?P<pk>[^/]+)/?$", views.sale_detail),
    re_path(r"^sales/(?P<pk>[^/]+)/cancel/?$", views.sale_cancel),
    re_path(r"^sale-cancellation-requests/?$", views.sale_cancellation_requests),
    re_path(r"^sale-cancellation-requests/(?P<pk>[^/]+)/review/?$", views.sale_cancellation_request_review),
    re_path(r"^dashboard/stats/?$", views.dashboard_stats),
    re_path(r"^reports/summary/?$", views.reports_summary),
    re_path(r"^reports/export/?$", views.reports_export),
    re_path(r"^users/?$", views.users),
    re_path(r"^users/(?P<pk>[^/]+)/?$", views.user_detail),
]
