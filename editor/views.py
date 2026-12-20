import json

from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from library.models import Collection
from library.services import LibraryError

from . import calculation, saving, services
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
    catalog = {
        "models": services.catalog_models(opened.graph),
        "components": services.catalog_components(opened.graph),
    }
    saved = services.saved_models(opened.graph)
    collections = [{"id": collection.pk, "name": collection.name} for collection in Collection.objects.all()]
    context = {**NAV, "flow": opened, "catalog": catalog, "saved": saved, "collections": collections, **_states(opened)}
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
        start = request.POST.get("start")
        calculation.start(pk, {start} if start else None)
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


def _link(resource):
    return {"id": resource.pk, "name": resource.name, "page": resource.get_absolute_url()}


@require_POST
def flow_save_result(request, pk, node_id):
    preview = request.FILES.get("preview")
    try:
        existing = request.POST.get("existing_model")
        saved = saving.save_result(
            pk,
            node_id,
            preview_png=preview.read() if preview else b"",
            allow_duplicate=bool(request.POST.get("allow_duplicate")),
            existing_model=int(existing) if existing else None,
        )
    except Flow.DoesNotExist:
        raise Http404("Флоу не найден.") from None
    except saving.DuplicateResult as error:
        duplicates = [_link(model) for model in error.duplicates]
        return JsonResponse({"error": str(error), "duplicates": duplicates}, status=409)
    except ValueError:
        return JsonResponse({"error": "Выбор модели записан неверно."}, status=400)
    except LibraryError as error:
        return JsonResponse({"error": str(error)}, status=400)
    answer = {"model": _link(saved.model)}
    if saved.product:
        answer["product"] = _link(saved.product)
    return JsonResponse(answer)


@require_GET
def component_picker(request):
    query = request.GET.get("q", "").strip()
    context = {"components": services.find_components(query), "filtered": bool(query)}
    return render(request, "editor/_component_results.html", context)


def _reference(request, key):
    value = request.GET.get(key, "")
    return int(value) if value else None


@require_GET
def instance(request):
    try:
        params = {
            "component_id": _reference(request, "component_id"),
            "cut": request.GET.get("cut"),
            "cut_model_id": _reference(request, "cut_model_id"),
        }
        return JsonResponse(services.instance_catalog(params))
    except ValueError:
        return JsonResponse({"error": "Выбор записан неверно."}, status=400)
    except LibraryError as error:
        return JsonResponse({"error": str(error)}, status=400)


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
