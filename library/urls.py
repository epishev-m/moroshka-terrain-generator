from django.urls import path

from . import views

app_name = "library"

urlpatterns = [
    path("", views.home, name="home"),
    path("library/", views.catalog, name="catalog"),
    path("assets/", views.assets, name="assets"),
    path("library/import/", views.resource_import, name="resource_import"),
    path("library/import/check/", views.resource_import_check, name="resource_import_check"),
    path("library/import/batch/", views.resource_import_batch, name="resource_import_batch"),
    path("library/import/item/", views.resource_import_item, name="resource_import_item"),
    path("library/<int:pk>/", views.resource_detail, name="resource_detail"),
    path("library/<int:pk>/replace/", views.resource_replace, name="resource_replace"),
    path("library/<int:pk>/replace/check/", views.resource_replace_check, name="resource_replace_check"),
    path("library/<int:pk>/model.stl", views.resource_model, name="resource_model"),
    path("library/<int:pk>/cutter.stl", views.resource_cutter, name="resource_cutter"),
    path("library/<int:pk>/preview.png", views.resource_preview, name="resource_preview"),
    path("library/<int:pk>/download/", views.resource_download, name="resource_download"),
    path("admin/collections/", views.admin_collections, name="admin_collections"),
    path("admin/groups/", views.admin_groups, name="admin_groups"),
    path("admin/tags/", views.admin_tags, name="admin_tags"),
    path("admin/users/", views.admin_users, name="admin_users"),
]
