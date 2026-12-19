from pathlib import PurePath
from urllib.parse import urlencode

from django.core.exceptions import ObjectDoesNotExist
from django.db.models import Count, OuterRef
from django.http import (
    FileResponse,
    Http404,
    HttpResponse,
    HttpResponseBadRequest,
    QueryDict,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.cache import patch_vary_headers
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

import geometry

from . import services
from .models import CatalogType, Collection, Component, Product, StlModel, TechnicalGroup
from .models import normalize_name
from .services import DuplicateSTL, LibraryError, ModelSource

NO_COLLECTION = "none"

ADMIN_SECTIONS = [
    ("library:admin_groups", "Группы"),
    ("library:admin_collections", "Коллекции"),
]

# Связанные записи, которые нужны карточкам выдачи и окну карточки.
RELATED = {
    CatalogType.PRODUCTS: (("model",), ("collections",)),
    CatalogType.MODELS: ((), ()),
    CatalogType.COMPONENTS: (("model", "cutter"), ()),
}


def home(request):
    return render(request, "library/home.html", {"summary": services.library_summary()})


def _ids(values):
    return sorted({int(value) for value in values if value.isdecimal()})


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _catalog_nav(chosen_type=""):
    """Пункт «Каталог» в меню и список типов под ним, общий для всех страниц каталога."""
    return {"crumb": "Каталог", "types": CatalogType.choices, "chosen_type": chosen_type}


def _list_url(catalog_type):
    return f"{reverse('library:catalog')}?type={catalog_type}"


def _with_related(queryset, catalog_type):
    selected, prefetched = RELATED[catalog_type]
    return queryset.select_related(*selected).prefetch_related(*prefetched)


def _catalog_context(request, chosen_type, params):
    """Список ресурсов одного типа с поиском и отметками фильтров из params."""
    query = params.get("q", "").strip()
    # Группы и коллекции относятся к изделиям: на других вкладках фильтры отключены.
    product_filters = chosen_type == CatalogType.PRODUCTS
    group_ids = _ids(params.getlist("group")) if product_filters else []
    collection_ids = _ids(params.getlist("collection")) if product_filters else []
    without_collection = product_filters and NO_COLLECTION in params.getlist("collection")

    resources = services.find_resources(
        chosen_type,
        query=query,
        technical_group_ids=group_ids,
        collection_ids=collection_ids,
        without_collection=without_collection,
    )
    return {
        **_catalog_nav(chosen_type),
        "title": CatalogType(chosen_type).label,
        "page_url": reverse("library:catalog"),
        "reset_url": _list_url(chosen_type),
        "resources": _with_related(resources, chosen_type),
        "query": query,
        "product_filters": product_filters,
        "chosen_groups": set(group_ids),
        "chosen_collections": set(collection_ids),
        "without_collection": without_collection,
        "counts": {
            "group": len(group_ids),
            "collection": len(collection_ids) + without_collection,
        },
        "filtered": bool(query or group_ids or collection_ids or without_collection),
    }


def _filter_lists():
    return {
        "groups": TechnicalGroup.objects.prefetch_related("collections"),
        "collections": Collection.objects.select_related("technical_group"),
    }


def catalog(request):
    """Без типа — страница с типами, как в настройках. С типом — список ресурсов.

    Состояние списка целиком лежит в адресе: тип, поиск и отметки фильтров.
    """
    chosen_type = request.GET.get("type", "")
    if chosen_type not in CatalogType.values:
        context = {**_catalog_nav(), "summary": services.library_summary()}
        return render(request, "library/catalog_home.html", context)
    context = _catalog_context(request, chosen_type, request.GET)
    htmx = request.headers.get("HX-Request") == "true"
    if not htmx:
        context.update(_filter_lists())
    template = "library/_catalog_update.html" if htmx else "library/catalog.html"
    response = render(request, template, context)
    # Один адрес отдаёт и страницу, и её часть для HTMX: кэш браузера должен их различать.
    patch_vary_headers(response, ["HX-Request"])
    return response


def model_picker(request):
    """Список моделей для окна выбора: поиск вкладки «Модели»."""
    query = request.GET.get("q", "").strip()
    models = services.find_resources(CatalogType.MODELS, query=query)
    context = {"models": models, "filtered": bool(query)}
    return render(request, "library/_picker_results.html", context)


# Имена полей формы для ссылки на модель: файл, превью, модель из каталога, согласие на дубликат.
SOURCE_FIELDS = {
    "model": ("stl", "preview", "model_id", "allow_duplicate"),
    "cutter": ("cutter", "cutter_preview", "cutter_model_id", "cutter_allow_duplicate"),
}


def _source(request, fields="model", label=""):
    """Откуда форма берёт модель: из каталога или из приложенного файла. Без обоих — None."""
    file_field, preview_field, id_field, allow_field = SOURCE_FIELDS[fields]
    model_id = request.POST.get(id_field, "").strip()
    if model_id:
        return ModelSource(model_id=model_id, label=label)
    upload = request.FILES.get(file_field)
    if upload is None:
        return None
    preview = request.FILES.get(preview_field)
    return ModelSource(
        check=services.check_stl(upload.read(), label),
        stl_name=upload.name,
        preview_png=preview.read() if preview else b"",
        allow_duplicate=request.POST.get(allow_field) == "1",
        label=label,
    )


def _model_facts(model):
    return {
        "model": model,
        "file_name": model.stl_original_name,
        "size_mm": model.size_mm,
        "triangle_count": model.geometry_report.get("triangle_count"),
        "passed": model.geometry_passed,
        "warnings": model.geometry_warnings,
        "duplicates": [],
    }


def _check_facts(check, file_name):
    return {
        "model": None,
        "file_name": file_name,
        "size_mm": check.report.size_mm,
        "triangle_count": check.report.triangle_count,
        "passed": geometry.passed_checks(check.report.warnings),
        "warnings": [geometry.warning_text(w.code, w.count) for w in check.report.warnings],
        "duplicates": check.duplicates,
    }


def _source_facts(source):
    """Данные модели для показа до сохранения: выбранной из каталога или проверенного файла."""
    if source is None:
        return None
    if source.check is not None:
        return _check_facts(source.check, source.stl_name)
    model = StlModel.objects.filter(pk=_int(source.model_id)).first()
    if model is None:
        raise LibraryError(f"{source.label}Выбранная модель не найдена.")
    return _model_facts(model)


def _posted_type(request):
    catalog_type = request.POST.get("type", "")
    if catalog_type not in CatalogType.values:
        raise Http404("Неизвестный тип ресурса.")
    return CatalogType(catalog_type)


def _import_details(request, catalog_type, part=None, cutter=None, error=None, name=None, cutter_name=None):
    """Часть окна импорта под выбором модели: итог проверки и поля ресурса."""
    post = request.POST
    context = {
        "chosen_type": catalog_type,
        "part": part,
        "cutter": cutter,
        "error": error,
        "values": post,
        # На вкладке «Модели» дубликат открывают, изделию и компоненту его можно назначить.
        "use_existing": catalog_type != CatalogType.MODELS,
    }
    # Свойства изделия и компонента видны и без модели.
    if part or catalog_type != CatalogType.MODELS:
        context.update(
            suggested_name=name,
            name=post.get("name", "") if name is None else name,
            model_name=post.get("model_name", "") if name is None else name,
            cutter_name=post.get("cutter_model_name", "") if cutter_name is None else cutter_name,
        )
    return render(request, "library/_import_details.html", context)


def _import_sources(request, catalog_type, found):
    """Источники модели и выреза из формы импорта. Уже разобранное копится в found для показа при отказе.

    Только при импорте самой модели обязателен файл STL.
    """
    found["source"] = _source(request)
    found["part"] = _source_facts(found["source"])
    if catalog_type == CatalogType.MODELS and (found["source"] is None or found["source"].check is None):
        raise LibraryError("Выберите файл STL.")
    if catalog_type == CatalogType.COMPONENTS:
        found["cutter_source"] = _source(request, "cutter", services.CUTTER_LABEL)
        found["cutter"] = _source_facts(found["cutter_source"])


@require_POST
def resource_import_check(request):
    """Проверка выбранного до сохранения: файла или модели из каталога, у компонента — ещё и выреза."""
    catalog_type = _posted_type(request)
    found = {}
    error = None
    try:
        _import_sources(request, catalog_type, found)
    except LibraryError as failure:
        error = failure
    # Название подставляется только при выборе самого файла или модели: позже его уже могли поправить.
    trigger = request.headers.get("HX-Trigger")
    name = None
    if found.get("part") and trigger == "import-stl":
        name = PurePath(found["source"].stl_name).stem
    elif found.get("part") and trigger == "import-model-id" and not request.POST.get("name", "").strip():
        name = found["part"]["model"].name
    cutter_name = None
    if found.get("cutter_source") and trigger == "import-cutter":
        cutter_name = PurePath(found["cutter_source"].stl_name).stem
    return _import_details(request, catalog_type, found.get("part"), found.get("cutter"), error, name, cutter_name)


def _create(request, catalog_type, source, cutter_source, name):
    post = request.POST
    common = dict(name=name, description=post.get("description", ""))
    if catalog_type == CatalogType.MODELS:
        return services.import_model(
            source.check,
            stl_name=source.stl_name,
            preview_png=source.preview_png,
            allow_duplicate=source.allow_duplicate,
            **common,
        )
    if catalog_type == CatalogType.PRODUCTS:
        return services.create_product(
            source=source,
            collection_ids=post.getlist("collections"),
            **common,
        )
    for chosen, prefix in ((source, "model"), (cutter_source, "cutter_model")):
        if chosen is not None and chosen.check is not None:
            chosen.name = post.get(f"{prefix}_name", "")
            chosen.description = post.get(f"{prefix}_description", "")
    return services.create_component(source=source, cutter_source=cutter_source, **common)


@require_POST
def resource_import(request):
    """Импорт идёт через HTMX: файл остаётся в поле формы, пока сервер отвечает частями.

    Сама форма — окно на странице каталога.
    """
    catalog_type = _posted_type(request)
    found = {}
    try:
        _import_sources(request, catalog_type, found)
        resource = _create(
            request, catalog_type, found["source"], found.get("cutter_source"), request.POST.get("name")
        )
    except LibraryError as error:
        return _import_details(request, catalog_type, found.get("part"), found.get("cutter"), error)
    response = HttpResponse()
    response["HX-Redirect"] = resource.get_absolute_url()
    return response


def resource_import_batch(request):
    """Список файлов для пакетного импорта. Сами файлы браузер отправляет по одному."""
    chosen_type = request.GET.get("type", "")
    if chosen_type not in CatalogType.values:
        raise Http404("Неизвестный тип ресурса.")
    context = {
        "chosen_type": chosen_type,
    }
    return render(request, "library/_import_batch.html", context)


@require_POST
def resource_import_item(request):
    """Один файл из нескольких. Ответ — итог для его строки в списке файлов.

    Файл становится моделью, на вкладках изделий и компонентов — ещё и ресурсом со ссылкой на неё.
    """
    catalog_type = _posted_type(request)
    context = {"chosen_type": catalog_type}
    source = None
    try:
        source = _source(request)
        if source is None or source.check is None:
            raise LibraryError("Выберите файл STL.")
        resource = _create(request, catalog_type, source, None, PurePath(source.stl_name).stem)
    except DuplicateSTL:
        context["duplicates"] = source.check.duplicates
    except LibraryError as error:
        context["error"] = error
    else:
        context.update(resource=resource, warnings=_check_facts(source.check, "")["warnings"])
    return render(request, "library/_import_item.html", context)


def _edit_fields(resource, post=None):
    """Поля формы правки: из отклонённой отправки или из самого ресурса."""
    if post is not None:
        return {
            "name": post.get("name", ""),
            "values": post,
            "chosen_collections": set(post.getlist("collections")),
        }
    product = resource.catalog_type == CatalogType.PRODUCTS
    return {
        "name": resource.name,
        "values": {
            "description": resource.description,
        },
        "chosen_collections": (
            {str(collection.pk) for collection in resource.collections.all()} if product else set()
        ),
    }


def _local_path(value):
    if value and value.startswith("/") and url_has_allowed_host_and_scheme(value, allowed_hosts=set()):
        return value
    return ""


def _card(request, resource, shown, draft=None, **context):
    """Карточка ресурса — окно поверх списка его типа, устроенное как окно импорта."""
    context = {
        # Под окном лежит список без фильтров: закрытие окна ведёт на него же.
        **_catalog_context(request, resource.catalog_type, QueryDict()),
        **_filter_lists(),
        "resource": resource,
        "back_url": _local_path(request.GET.get("back")),
        # Модель в окне просмотра: сама модель, модель изделия или деталь компонента.
        "shown": shown,
        # Поля окна лежат отдельно: у фильтров списка свои отметки коллекций.
        "form": _edit_fields(resource, draft),
        **context,
    }
    return render(request, "library/catalog.html", context)


def _autosave_response(error=None):
    if error:
        return HttpResponse(error.message, status=422, content_type="text/plain")
    return HttpResponse(status=204)


def _after_save(request, resource):
    if request.headers.get("X-Autosave") and request.POST.get("action") == "update":
        return _autosave_response()
    if destination := _local_path(request.POST.get("next")):
        return redirect(destination)
    back = _local_path(request.GET.get("back"))
    if request.POST.get("then") == "close":
        return redirect(back or _list_url(resource.catalog_type))
    if back:
        return redirect(resource.get_absolute_url() + "?" + urlencode({"back": back}))
    return redirect(resource.get_absolute_url())


def _properties(post):
    return dict(
        name=post.get("name"),
        description=post.get("description", ""),
    )


def model_detail(request, pk):
    """Карточка модели. Свойства правятся прямо в окне, новый файл заменяет STL тем же сохранением."""
    model = get_object_or_404(_with_related(StlModel.objects.all(), CatalogType.MODELS), pk=pk)
    mode = request.GET.get("mode", "")
    draft = error = None
    if request.method == "POST":
        post = request.POST
        action = post.get("action")
        if action == "unlink_product":
            services.unlink_model_from_product(model.pk, post.get("product_id"))
            return redirect(model.get_absolute_url())
        if action in ("unlink_component", "unlink_component_cutter"):
            services.unlink_model_from_component(
                model.pk, post.get("component_id"), cutter=action == "unlink_component_cutter"
            )
            return redirect(model.get_absolute_url())
        if action not in ("update", "delete"):
            return HttpResponseBadRequest("Неизвестное действие.")
        try:
            if action == "delete":
                services.delete_model(pk)
                return redirect(_list_url(CatalogType.MODELS))
            upload = request.FILES.get("stl")
            if upload:
                preview = request.FILES.get("preview")
                services.replace_stl(
                    pk,
                    services.check_stl(upload.read()),
                    stl_name=upload.name,
                    preview_png=preview.read() if preview else b"",
                    properties=_properties(post),
                )
            else:
                services.update_model(pk, **_properties(post))
        except StlModel.DoesNotExist:
            raise Http404("Модель не найдена.") from None
        except LibraryError as failure:
            # Отказ в удалении показывает то же окно подтверждения: в нём список зависимостей.
            if action == "delete":
                mode = "delete"
            else:
                if request.headers.get("X-Autosave"):
                    return _autosave_response(failure)
                mode, draft, error = "", post, failure
        else:
            return _after_save(request, model)
    return _card(request, model, model, draft, mode=mode, error=error, **_file_facts(request, model))


def _file_facts(request, model, check=None, file_error=None):
    """Данные файла для карточки модели: текущего или проверенного на замену."""
    context = {
        "check": check,
        "file_error": file_error,
        # Замена меняет геометрию у всех, кто ссылается на модель: их называем до сохранения.
        "usage": services.model_usage(model.pk),
    }
    if check:
        upload = request.FILES.get("stl")
        facts = _check_facts(check, upload.name if upload else "")
        facts["duplicates"] = [d for d in check.duplicates if d.pk != model.pk]
        context["same_file"] = check.sha256 == model.stl_sha256
    else:
        facts = _model_facts(model)
    return {**context, "facts": facts, "file_name": facts["file_name"]}


@require_POST
def model_replace_check(request, pk):
    """Проверка файла, выбранного в карточке на замену. Модель не меняется."""
    model = get_object_or_404(StlModel, pk=pk)
    check = error = None
    try:
        upload = request.FILES.get("stl")
        if upload is None:
            raise LibraryError("Выберите файл STL.")
        check = services.check_stl(upload.read())
    except LibraryError as failure:
        error = failure
    context = {"resource": model, **_file_facts(request, model, check, error)}
    return render(request, "library/_resource_file_check.html", context)


@require_POST
def link_check(request):
    """Проверка файла, загруженного в карточке изделия или компонента вместо текущей модели."""
    slot = "cutter" if request.POST.get("slot") == "cutter" else "model"
    context = {"slot": slot}
    try:
        upload = request.FILES.get("stl")
        if upload is None:
            raise LibraryError("Выберите файл STL.")
        check = services.check_stl(upload.read(), services.CUTTER_LABEL if slot == "cutter" else "")
        context["facts"] = _check_facts(check, upload.name)
    except LibraryError as failure:
        context["error"] = failure
    return render(request, "library/_link_report.html", context)


def _linked_detail(request, pk, catalog_type):
    """Карточка изделия или компонента: свои свойства и блоки моделей, на которые ресурс ссылается.

    Модель меняют выбором из каталога или загрузкой файла, связь можно снять.
    """
    is_component = catalog_type == CatalogType.COMPONENTS
    entity = Component if is_component else Product
    resource = get_object_or_404(_with_related(entity.objects.all(), catalog_type), pk=pk)
    mode = request.GET.get("mode", "")
    draft = error = link_error = None
    if request.method == "POST":
        post = request.POST
        action = post.get("action")
        if action not in ("update", "delete", "set_link", "remove_model") + (("remove_cutter",) if is_component else ()):
            return HttpResponseBadRequest("Неизвестное действие.")
        try:
            if action == "delete":
                (services.delete_component if is_component else services.delete_product)(pk)
                return redirect(_list_url(catalog_type))
            if action == "set_link":
                to_cutter = is_component and post.get("slot") == "cutter"
                source = _source(request, label=services.CUTTER_LABEL if to_cutter else "")
                if to_cutter:
                    services.set_component_cutter(pk, source)
                elif is_component:
                    services.set_component_model(pk, source)
                else:
                    services.set_product_model(pk, source)
            elif action == "remove_model":
                if is_component:
                    services.remove_component_model(pk)
                elif model_id := _int(post.get("model_id")):
                    services.unlink_model_from_product(model_id, pk)
                else:
                    return HttpResponseBadRequest("Не указана модель.")
            elif action == "remove_cutter":
                services.remove_component_cutter(pk)
            elif is_component:
                services.update_component(pk, **_properties(post))
            else:
                services.update_product(
                    pk,
                    collection_ids=post.getlist("collections"),
                    **_properties(post),
                )
        except entity.DoesNotExist:
            raise Http404("Ресурс не найден.") from None
        except LibraryError as failure:
            mode = ""
            if action == "update":
                if request.headers.get("X-Autosave"):
                    return _autosave_response(failure)
                draft, error = post, failure
            else:
                link_error = failure
        else:
            return _after_save(request, resource)
    cutter = resource.cutter if is_component else None
    return _card(
        request,
        resource,
        # У компонента без основы в окне просмотра показан вырез.
        resource.model or cutter,
        draft,
        mode=mode,
        error=error,
        link_error=link_error,
        model_facts=_model_facts(resource.model) if resource.model else None,
        cutter_facts=_model_facts(cutter) if cutter else None,
    )


def product_detail(request, pk):
    return _linked_detail(request, pk, CatalogType.PRODUCTS)


def component_detail(request, pk):
    return _linked_detail(request, pk, CatalogType.COMPONENTS)


def model_file(request, pk):
    """Модель для 3D-просмотра. Скачивание исходного файла идёт по своему адресу."""
    model = get_object_or_404(StlModel, pk=pk)
    return FileResponse(model.stl.open("rb"), content_type="model/stl")


def model_preview(request, pk):
    """Превью модели. POST принимает превью от карточки, если его ещё нет."""
    model = get_object_or_404(StlModel, pk=pk)
    if request.method == "POST":
        upload = request.FILES.get("preview")
        try:
            services.add_missing_preview(pk, upload.read() if upload else b"")
        except LibraryError as error:
            return HttpResponseBadRequest(error.message)
        return HttpResponse(status=204)
    if not model.preview:
        raise Http404("У модели нет превью.")
    return FileResponse(model.preview.open("rb"), content_type="image/png")


def model_download(request, pk):
    model = get_object_or_404(StlModel, pk=pk)
    return FileResponse(
        model.stl.open("rb"),
        as_attachment=True,
        filename=model.stl_original_name,
        content_type="model/stl",
    )


def _admin(request, title, body, load, actions=None):
    """Страница справочника.

    Состояние страницы задают mode и mode_id: какая запись открыта и в каком
    виде (правка, подтверждение удаления, связанные ресурсы). GET берёт их из
    адреса. POST вызывает сервис по полю action. При отказе сервиса та же
    форма открывается снова с введёнными значениями и текстом ошибки.

    actions: имя действия → (функция от POST и id записи, режим формы при отказе).
    load: функция от mode, mode_id и строки поиска, возвращает данные для шаблона.
    HTMX получает только тело страницы, обычный запрос — страницу целиком.
    """
    htmx = request.headers.get("HX-Request") == "true"
    query = request.GET.get("q", "").strip()
    search = urlencode({"q": query}) if query else ""
    list_url = request.path + ("?" + search if search else "")
    back = _local_path(request.GET.get("back"))
    mode_id = _int(request.GET.get("id"))
    mode = request.GET.get("mode", "")
    # Форма создания открывается без записи, остальные состояния относятся к записи.
    if not mode_id and not mode.startswith("create"):
        mode = ""
    draft = error = None
    if request.method == "POST":
        handler, error_mode = (actions or {}).get(request.POST.get("action"), (None, None))
        if handler is None:
            return HttpResponseBadRequest("Неизвестное действие.")
        mode, mode_id = "", _int(request.POST.get("id"))
        try:
            handler(request.POST, mode_id)
        except ObjectDoesNotExist:
            raise Http404("Запись не найдена.") from None
        except LibraryError as failure:
            if request.headers.get("X-Autosave"):
                return _autosave_response(failure)
            mode, draft, error = error_mode, request.POST, failure
        else:
            if request.headers.get("X-Autosave"):
                return _autosave_response()
            destination = _local_path(request.POST.get("next")) or back
            if destination and request.POST.get("action") in ("update", "delete"):
                if htmx:
                    return HttpResponse(headers={"HX-Redirect": redirect(destination).url})
                return redirect(destination)
            if not htmx:
                return redirect(list_url)
    unlink = request.method == "POST" and request.POST.get("action") == "unlink_collection"
    if unlink:
        mode = "view"
        draft = request.POST if "name" in request.POST else None
    context = {
        "sections": ADMIN_SECTIONS,
        "title": title,
        "crumb": "Настройки",
        "body": body,
        "query": query,
        "list_url": list_url,
        "back_url": back,
        "search_suffix": "&" + search if search else "",
        "mode": mode,
        "mode_id": mode_id,
        "draft": draft,
        "error": error,
        **load(mode, mode_id, normalize_name(query)),
    }
    if unlink and draft and (record := context["record"]):
        if draft.get("name") == record.name and draft.get("description") == record.description:
            context["draft"] = None
    response = render(request, body if htmx else "library/admin_page.html", context)
    if htmx and request.method == "POST":
        response["HX-Push-Url"] = "false" if error or unlink else list_url
    return response


def admin_home(request):
    context = {
        "sections": ADMIN_SECTIONS,
        "crumb": "Настройки",
        "summary": services.library_summary(),
    }
    return render(request, "library/admin_home.html", context)


def _with_cover(entries):
    # Одно изделие с превью на каждую группу или коллекцию.
    relation = "collections__technical_group" if entries.model is TechnicalGroup else "collections"
    cover = (
        Product.objects.filter(model__isnull=False, **{relation: OuterRef("pk")})
        .exclude(model__preview="")
        .order_by("name_normalized", "pk")
        .values("model_id")[:1]
    )
    entries = list(entries.annotate(cover_id=cover))
    covers = StlModel.objects.in_bulk({entry.cover_id for entry in entries if entry.cover_id})
    for entry in entries:
        entry.cover = covers.get(entry.cover_id)
    return entries


def admin_groups(request):
    def load(mode, mode_id, query):
        groups = TechnicalGroup.objects.annotate(
            collection_count=Count("collections", distinct=True),
            product_count=Count("collections__products", distinct=True),
        )
        related = []
        record = None
        if mode in ("view", "edit", "delete"):
            record = groups.filter(pk=mode_id).first()
            related = services.technical_group_dependencies(mode_id)
        groups = groups.filter(name_normalized__contains=query)
        return {
            "groups": _with_cover(groups),
            "record": record,
            "related": related,
            "linked_collections": record.collections.all() if record else [],
        }

    actions = {
        "create": (
            lambda post, pk: services.create_technical_group(
                post.get("name"), post.get("description", "")
            ),
            "create",
        ),
        "update": (
            lambda post, pk: services.update_technical_group(
                pk, post.get("name"), post.get("description", "")
            ),
            "edit",
        ),
        "unlink_collection": (
            lambda post, pk: services.unlink_collection(pk, post.get("collection_id")),
            "view",
        ),
        "delete": (lambda post, pk: services.delete_technical_group(pk), "delete"),
    }
    return _admin(request, "Группы", "library/_admin_groups.html", load, actions)


def admin_collections(request):
    def load(mode, mode_id, query):
        collections = Collection.objects.select_related("technical_group").annotate(
            product_count=Count("products")
        )
        related = []
        record = None
        if mode in ("view", "edit", "delete"):
            record = collections.filter(pk=mode_id).first()
            related = [f"Изделие «{product.name}»" for product in Product.objects.filter(collections=mode_id)]
        return {
            "collections": _with_cover(collections.filter(name_normalized__contains=query)),
            "record": record,
            "groups": TechnicalGroup.objects.all(),
            "related": related,
        }

    actions = {
        "create": (
            lambda post, pk: services.create_collection(
                post.get("name"), post.get("technical_group_id"), post.get("description", "")
            ),
            "create",
        ),
        "update": (
            lambda post, pk: services.update_collection(
                pk, post.get("name"), post.get("technical_group_id"), post.get("description", "")
            ),
            "edit",
        ),
        "unlink_collection": (
            lambda post, pk: services.unlink_collection(_int(post.get("group_id")), pk),
            "view",
        ),
        "delete": (lambda post, pk: services.delete_collection(pk), "delete"),
    }
    return _admin(request, "Коллекции", "library/_admin_collections.html", load, actions)
