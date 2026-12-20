import json

from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from library.services import LibraryError

from . import calculation, services
from .models import Flow, NodeState

NAV = {"crumb": "Редактор"}


@require_GET
def home(request):
    return render(request, "editor/home.html", NAV)


def _flows(request, **context):
    return render(request, "editor/flows.html", {**NAV, "flows": Flow.objects.all(), **context})


@require_http_methods(["GET", "POST"])
def flows(request):
    if request.method == "POST":
        try:
            created = services.create_flow(request.POST.get("name"))
        except LibraryError as error:
            return _flows(request, error=error, failed="create", draft=request.POST.get("name", ""))
        return redirect(created)
    return _flows(request)


@require_GET
def flow(request, pk):
    opened = get_object_or_404(Flow, pk=pk)
    catalog = {"models": services.catalog_models(opened.graph)}
    context = {**NAV, "flow": opened, "catalog": catalog, **_states(opened)}
    return render(request, "editor/flow.html", context)


def _states(flow):
    states = calculation.node_states(flow)
    running = calculation.is_active(flow.pk) or any(
        state["state"] == calculation.RUNNING for state in states.values()
    )
    return {"flow": flow, "states": states, "running": running}


@require_GET
def flow_states(request, pk):
    return render(request, "editor/_states.html", _states(get_object_or_404(Flow, pk=pk)))


@require_POST
def flow_run(request, pk):
    try:
        calculation.start(pk)
    except Flow.DoesNotExist:
        raise Http404("Флоу не найден.") from None
    return render(request, "editor/_states.html", _states(Flow.objects.get(pk=pk)))


@require_GET
def flow_result(request, pk, output):
    try:
        file = calculation.open_result(pk, output)
    except NodeState.DoesNotExist:
        raise Http404("Результат не найден.") from None
    return FileResponse(file, content_type="model/stl")


@require_POST
def flow_graph(request, pk):
    try:
        services.save_graph(pk, json.loads(request.body))
    except Flow.DoesNotExist:
        raise Http404("Флоу не найден.") from None
    except ValueError:
        return JsonResponse({"error": "Граф записан неверно."}, status=400)
    except LibraryError as error:
        return JsonResponse({"error": str(error)}, status=400)
    return JsonResponse({})


@require_POST
def flow_rename(request, pk):
    try:
        services.rename_flow(pk, request.POST.get("name"))
    except Flow.DoesNotExist:
        raise Http404("Флоу не найден.") from None
    except LibraryError as error:
        return _flows(request, error=error, failed=pk, draft=request.POST.get("name", ""))
    return redirect("editor:flows")


@require_POST
def flow_delete(request, pk):
    try:
        services.delete_flow(pk)
    except Flow.DoesNotExist:
        raise Http404("Флоу не найден.") from None
    return redirect("editor:flows")
