import json
from functools import wraps

from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.cache import patch_vary_headers
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from library.models import Collection, normalize_name
from library.services import LibraryError

from . import calculation, saving, services
from .models import Flow, NodeState

NAV = {"crumb": "Редактор"}


def _flow_or_404(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except Flow.DoesNotExist:
            raise Http404("Схема не найдена.") from None

    return wrapped


def _refusals(malformed):
    """Отказ правила — ответ 400 с его текстом, malformed — текст для значения, которое не разобрать."""

    def decorate(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            try:
                return view(*args, **kwargs)
            except ValueError:
                return JsonResponse({"error": malformed}, status=400)
            except LibraryError as error:
                return JsonResponse({"error": str(error)}, status=400)

        return wrapped

    return decorate


@require_GET
def home(request):
    return render(request, "editor/home.html", NAV)


def _flows(request, **context):
    query = request.GET.get("q", "").strip()
    flows = Flow.objects.all()
    if needle := normalize_name(query):
        flows = flows.filter(name_normalized__contains=needle)
    htmx = request.headers.get("HX-Request") == "true"
    template = "editor/_flows_update.html" if htmx else "editor/flows.html"
    context = {**NAV, "flows": flows, "query": query, "filtered": bool(query), **context}
    response = render(request, template, context)
    patch_vary_headers(response, ["HX-Request"])
    return response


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
    return _flow_page(request, get_object_or_404(Flow, pk=pk))


def _flow_page(request, opened, **extra):
    catalog = {
        "models": services.catalog_models(opened.graph),
        "components": services.catalog_components(opened.graph),
    }
    saved = services.saved_models(opened.graph)
    collections = [{"id": collection.pk, "name": collection.name} for collection in Collection.objects.all()]
    context = {**NAV, "flow": opened, "catalog": catalog, "saved": saved, "collections": collections, **_states(opened), **extra}
    return render(request, "editor/flow.html", context)


def _states(flow):
    states = calculation.node_states(flow)
    return {"flow": flow, "states": states, "running": calculation.is_running(flow.pk, states)}


@require_GET
def flow_states(request, pk):
    return render(request, "editor/_states.html", _states(get_object_or_404(Flow, pk=pk)))


@require_POST
@_flow_or_404
def flow_run(request, pk):
    start = request.POST.get("start")
    started = calculation.start(pk, {start} if start else None)
    response = render(request, "editor/_states.html", _states(Flow.objects.get(pk=pk)))
    if not started:
        response["HX-Trigger"] = "run-refused"
    return response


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
@_flow_or_404
@_refusals("Выбор модели записан неверно.")
def flow_save_result(request, pk, node_id):
    preview = request.FILES.get("preview")
    existing = request.POST.get("existing_model")
    try:
        saved = saving.save_result(
            pk,
            node_id,
            preview_png=preview.read() if preview else b"",
            allow_duplicate=bool(request.POST.get("allow_duplicate")),
            existing_model=int(existing) if existing else None,
        )
    except saving.DuplicateResult as error:
        duplicates = [_link(model) for model in error.duplicates]
        return JsonResponse({"error": str(error), "duplicates": duplicates}, status=409)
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
@_refusals("Выбор записан неверно.")
def instance(request):
    params = {
        "component_id": _reference(request, "component_id"),
        "cut": request.GET.get("cut"),
        "cut_model_id": _reference(request, "cut_model_id"),
    }
    return JsonResponse(services.instance_catalog(params))


@require_POST
@_flow_or_404
@_refusals("Граф записан неверно.")
def flow_graph(request, pk):
    services.save_graph(pk, json.loads(request.body))
    return JsonResponse({})


@require_POST
@_flow_or_404
def flow_rename(request, pk):
    try:
        services.rename_flow(pk, request.POST.get("name"))
    except LibraryError as error:
        return HttpResponse(error.message, status=422, content_type="text/plain")
    if request.headers.get("X-Autosave"):
        return HttpResponse(status=204)
    return redirect("editor:flow", pk)


@require_POST
@_flow_or_404
def flow_delete(request, pk):
    services.delete_flow(pk)
    return redirect("editor:flows")
