from django.urls import path

from . import views

app_name = "library"

# У моделей, изделий и компонентов свои идентификаторы, поэтому тип стоит в адресе карточки.
# Файл и превью есть только у модели.
urlpatterns = [
    path("", views.home, name="home"),
    path("library/", views.catalog, name="catalog"),
    path("library/import/", views.resource_import, name="resource_import"),
    path("library/import/check/", views.resource_import_check, name="resource_import_check"),
    path("library/import/batch/", views.resource_import_batch, name="resource_import_batch"),
    path("library/import/item/", views.resource_import_item, name="resource_import_item"),
    path("library/link/check/", views.link_check, name="link_check"),
    path("library/models/pick/", views.model_picker, name="model_picker"),
    path("library/models/<int:pk>/", views.model_detail, name="model_detail"),
    path("library/models/<int:pk>/replace/check/", views.model_replace_check, name="model_replace_check"),
    path("library/models/<int:pk>/model.stl", views.model_file, name="model_file"),
    path("library/models/<int:pk>/preview.png", views.model_preview, name="model_preview"),
    path("library/models/<int:pk>/download/", views.model_download, name="model_download"),
    path("library/products/<int:pk>/", views.product_detail, name="product_detail"),
    path("library/components/<int:pk>/", views.component_detail, name="component_detail"),
    path("admin/", views.admin_home, name="admin_home"),
    path("admin/collections/", views.admin_collections, name="admin_collections"),
    path("admin/groups/", views.admin_groups, name="admin_groups"),
    path("admin/tags/", views.admin_tags, name="admin_tags"),
    path("admin/users/", views.admin_users, name="admin_users"),
]
