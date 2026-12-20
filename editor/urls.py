from django.urls import path

from . import views

app_name = "editor"

urlpatterns = [
    path("editor/", views.home, name="home"),
    path("editor/generation/", views.flows, name="flows"),
    path("editor/generation/components/", views.component_picker, name="component_picker"),
    path("editor/generation/instance/", views.instance, name="instance"),
    path("editor/generation/<int:pk>/", views.flow, name="flow"),
    path("editor/generation/<int:pk>/graph/", views.flow_graph, name="flow_graph"),
    path("editor/generation/<int:pk>/states/", views.flow_states, name="flow_states"),
    path("editor/generation/<int:pk>/run/", views.flow_run, name="flow_run"),
    path("editor/generation/<int:pk>/results/<slug:output>/", views.flow_result, name="flow_result"),
    path("editor/generation/<int:pk>/nodes/<str:node_id>/save/", views.flow_save_result, name="flow_save_result"),
    path("editor/generation/<int:pk>/rename/", views.flow_rename, name="flow_rename"),
    path("editor/generation/<int:pk>/delete/", views.flow_delete, name="flow_delete"),
]
