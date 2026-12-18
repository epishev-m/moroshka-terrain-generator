from django.urls import path

from . import views

app_name = "library"

urlpatterns = [
    path("", views.home, name="home"),
    path("library/", views.catalog, name="catalog"),
    path("admin/collections/", views.admin_collections, name="admin_collections"),
    path("admin/groups/", views.admin_groups, name="admin_groups"),
    path("admin/tags/", views.admin_tags, name="admin_tags"),
    path("admin/users/", views.admin_users, name="admin_users"),
]
