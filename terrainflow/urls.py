from django.urls import include, path

urlpatterns = [
    path("", include("library.urls")),
    path("", include("editor.urls")),
]
