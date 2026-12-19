from pathlib import PurePath

from django.core.exceptions import ObjectDoesNotExist
from django.db.models import Count, Prefetch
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
from django.views.decorators.http import require_POST

import geometry

from . import services
from .models import CatalogType, Collection, Resource, Tag, TagGroup, TechnicalGroup
from .services import DuplicateSTL, LibraryError

NO_COLLECTION = "none"

ADMIN_SECTIONS = [
    ("library:admin_groups", "Группы"),
    ("library:admin_collections", "Коллекции"),
    ("library:admin_tags", "Теги"),
    ("library:admin_users", "Пользователи"),
]


def home(request):
    return render(request, "library/home.html", {"summary": services.library_summary()})


def _ids(values):
    return sorted({int(value) for value in values if value.isdecimal()})


def _catalog_nav(chosen_type=""):
    """Пункт «Каталог» в меню и список типов под ним, общий для всех страниц каталога."""
    return {"crumb": "Каталог", "types": CatalogType.choices, "chosen_type": chosen_type}


def _catalog_context(request, chosen_type, params):
    """Список ресурсов одного типа с поиском и отметками фильтров из params."""
    query = params.get("q", "").strip()
    group_ids = _ids(params.getlist("group"))
    tag_ids = _ids(params.getlist("tag"))
    # Коллекции относятся к плиткам: без плиток в выдаче их нет в панели и в запросе.
    tile_filters = chosen_type in (CatalogType.MODELS, CatalogType.TEMPLATES)
    collection_ids = _ids(params.getlist("collection")) if tile_filters else []
    without_collection = tile_filters and NO_COLLECTION in params.getlist("collection")

    resources = services.find_resources(
        catalog_type=chosen_type,
        query=query,
        technical_group_ids=group_ids,
        collection_ids=collection_ids,
        without_collection=without_collection,
        tag_ids=tag_ids,
    )
    page_url = reverse("library:catalog")
    return {
        **_catalog_nav(chosen_type),
        "title": CatalogType(chosen_type).label,
        "page_url": page_url,
        "import_kind": IMPORT_KIND[chosen_type],
        "preset_template": chosen_type == CatalogType.TEMPLATES,
        "reset_url": f"{page_url}?type={chosen_type}",
        "resources": resources.select_related("technical_group").prefetch_related("tags"),
        "query": query,
        "tile_filters": tile_filters,
        "chosen_groups": set(group_ids),
        "chosen_collections": set(collection_ids),
        "chosen_tags": set(tag_ids),
        "without_collection": without_collection,
        "counts": {
            "group": len(group_ids),
            "collection": len(collection_ids) + without_collection,
            "tag": len(tag_ids),
        },
        "filtered": bool(query or group_ids or tag_ids or collection_ids or without_collection),
    }


def _filter_lists():
    return {
        "groups": TechnicalGroup.objects.prefetch_related("collections"),
        "collections": Collection.objects.select_related("technical_group"),
        "tag_groups": TagGroup.objects.prefetch_related("tags"),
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


# Окно импорта открывается из списка одного типа, поэтому вид ресурса в нём не выбирают.
IMPORT_KIND = {
    CatalogType.MODELS: Resource.Kind.TILE,
    CatalogType.TEMPLATES: Resource.Kind.TILE,
    CatalogType.MODULES: Resource.Kind.ELEMENT,
    CatalogType.CUTTERS: Resource.Kind.CUTTER,
}


def _uploaded_stl(request):
    upload = request.FILES.get("stl")
    if upload is None:
        raise LibraryError("Выберите файл STL.")
    return upload.name, upload.read()


def _uploaded_cutter(request):
    """Имя и проверка выреза из формы импорта. Вырез прикладывают только к модулю."""
    upload = request.FILES.get("cutter")
    if upload is None or request.POST.get("kind") != Resource.Kind.ELEMENT:
        return "", None
    return upload.name, services.check_cutter(upload.read())


def _shown_name(request, field):
    upload = request.FILES.get(field)
    return upload.name if upload else ""


def _warning_texts(check):
    return [geometry.warning_text(w.code, w.count) for w in check.report.warnings]


def _import_details(request, check=None, error=None, name=None, cutter=None, cutter_title=None):
    """Часть формы импорта под выбором файла: итог проверки и поля ресурса."""
    post = request.POST
    if name is not None and post.get("preset_template") == "1":
        # Импорт открыт из заготовок: при первом показе полей шаблон уже отмечен.
        post = post.copy()
        post["is_template"] = "1"
    context = {"check": check, "error": error, "values": post}
    if check:
        context.update(
            name=post.get("name", "") if name is None else name,
            file_name=_shown_name(request, "stl"),
            cutter_file_name=_shown_name(request, "cutter"),
            warnings=_warning_texts(check),
            passed=geometry.passed_checks(check.report.warnings),
            cutter_passed=geometry.passed_checks(cutter.report.warnings) if cutter else [],
            cutter=cutter,
            cutter_title=post.get("cutter_title", "") if cutter_title is None else cutter_title,
            cutter_warnings=_warning_texts(cutter) if cutter else [],
            tag_groups=TagGroup.objects.prefetch_related("tags"),
            groups=TechnicalGroup.objects.prefetch_related("collections"),
            chosen_tags=set(post.getlist("tags")),
            chosen_collections=set(post.getlist("collections")),
        )
    return render(request, "library/_import_details.html", context)


@require_POST
def resource_import_check(request):
    try:
        file_name, stl_bytes = _uploaded_stl(request)
        check = services.check_stl(stl_bytes)
    except LibraryError as error:
        return _import_details(request, error=error)
    # Проверку запускает и выбор выреза. Тогда название уже могли поправить, его не трогаем.
    cutter_chosen = request.headers.get("HX-Trigger") == "import-cutter"
    name = None if cutter_chosen else PurePath(file_name).stem
    try:
        cutter_file, cutter = _uploaded_cutter(request)
    except LibraryError as error:
        return _import_details(request, check, error, name=name)
    # Название выреза берётся из имени его файла только при выборе этого файла.
    cutter_title = PurePath(cutter_file).stem if cutter_chosen else None
    return _import_details(request, check, name=name, cutter=cutter, cutter_title=cutter_title)


def _import_from_request(request, check, file_name, name, cutter=None, cutter_name=""):
    post = request.POST
    preview = request.FILES.get("preview")
    cutter_preview = request.FILES.get("cutter_preview")
    return services.import_resource(
        check,
        kind=post.get("kind"),
        stl_name=file_name,
        preview_png=preview.read() if preview else b"",
        name=name,
        description=post.get("description", ""),
        tag_ids=post.getlist("tags"),
        technical_group_id=post.get("technical_group_id"),
        collection_ids=post.getlist("collections"),
        is_template=post.get("is_template") == "1",
        allow_duplicate=post.get("allow_duplicate") == "1",
        cutter_check=cutter,
        cutter_name=cutter_name,
        cutter_preview_png=cutter_preview.read() if cutter_preview else b"",
        cutter_title=post.get("cutter_title", ""),
        cutter_description=post.get("cutter_description", ""),
    )


@require_POST
def resource_import(request):
    """Импорт идёт через HTMX: файл остаётся в поле формы, пока сервер отвечает частями.

    Сама форма — окно на странице каталога.
    """
    try:
        file_name, stl_bytes = _uploaded_stl(request)
        check = services.check_stl(stl_bytes)
    except LibraryError as error:
        return _import_details(request, error=error)
    cutter = None
    try:
        cutter_name, cutter = _uploaded_cutter(request)
        resource = _import_from_request(
            request, check, file_name, request.POST.get("name"), cutter, cutter_name
        )
    except LibraryError as error:
        return _import_details(request, check, error, cutter=cutter)
    response = HttpResponse()
    response["HX-Redirect"] = reverse("library:resource_detail", args=[resource.pk])
    return response


def resource_import_batch(request):
    """Общие свойства для нескольких файлов. Сами файлы браузер отправляет по одному."""
    context = {
        "tag_groups": TagGroup.objects.prefetch_related("tags"),
        "groups": TechnicalGroup.objects.prefetch_related("collections"),
    }
    return render(request, "library/_import_batch.html", context)


@require_POST
def resource_import_item(request):
    """Один файл из нескольких. Ответ — итог для его строки в списке файлов."""
    context = {}
    check = None
    try:
        file_name, stl_bytes = _uploaded_stl(request)
        check = services.check_stl(stl_bytes)
        resource = _import_from_request(request, check, file_name, PurePath(file_name).stem)
    except DuplicateSTL:
        context["duplicates"] = check.duplicates
    except LibraryError as error:
        context["error"] = error
    else:
        context.update(
            resource=resource,
            warnings=[geometry.warning_text(w.code, w.count) for w in check.report.warnings],
        )
    return render(request, "library/_import_item.html", context)


def _edit_fields(resource, post=None):
    """Поля формы правки: из отклонённой отправки или из самого ресурса."""
    if post is not None:
        return {
            "name": post.get("name", ""),
            "values": post,
            "chosen_tags": set(post.getlist("tags")),
            "chosen_collections": set(post.getlist("collections")),
        }
    return {
        "name": resource.name,
        "values": {
            "description": resource.description,
            "technical_group_id": str(resource.technical_group_id or ""),
            "is_template": resource.is_template,
            "cutter_title": resource.cutter.name if resource.cutter else "",
            "cutter_description": resource.cutter.description if resource.cutter else "",
        },
        "chosen_tags": {str(tag.pk) for tag in resource.tags.all()},
        "chosen_collections": {str(collection.pk) for collection in resource.collections.all()},
    }


def resource_detail(request, pk):
    """Карточка ресурса — окно поверх списка его типа, устроенное как окно импорта.

    Свойства правятся прямо в окне. Новый файл, выбранный в окне, заменяет STL
    тем же сохранением. Режим из адреса открывает подтверждение
    удаления или выбор выреза.
    """
    resources = Resource.objects.select_related("technical_group", "cutter").prefetch_related(
        "tags__group", "collections", "modules"
    )
    resource = get_object_or_404(resources, pk=pk)
    mode = request.GET.get("mode", "")
    draft = error = cutter_error = None
    if request.method == "POST":
        post = request.POST
        action = post.get("action")
        if action not in ("update", "delete", "set_cutter", "remove_cutter", "delete_cutter", "detach_module"):
            return HttpResponseBadRequest("Неизвестное действие.")
        try:
            if action == "delete":
                services.delete_resource(pk)
                return redirect(f"{reverse('library:catalog')}?type={resource.catalog_type}")
            if action == "set_cutter":
                services.set_cutter(pk, post.get("cutter_id"))
            elif action == "remove_cutter":
                services.remove_cutter(pk)
            elif action == "delete_cutter":
                services.delete_module_cutter(pk)
            elif action == "detach_module":
                services.detach_module(pk, post.get("module_id"))
            else:
                properties = dict(
                    name=post.get("name"),
                    description=post.get("description", ""),
                    tag_ids=post.getlist("tags"),
                    technical_group_id=post.get("technical_group_id"),
                    collection_ids=post.getlist("collections"),
                    is_template=post.get("is_template") == "1",
                    cutter_title=post.get("cutter_title"),
                    cutter_description=post.get("cutter_description", ""),
                )
                upload = request.FILES.get("stl")
                if upload:
                    preview = request.FILES.get("preview")
                    services.replace_stl(
                        pk,
                        services.check_stl(upload.read()),
                        stl_name=upload.name,
                        preview_png=preview.read() if preview else b"",
                        properties=properties,
                    )
                else:
                    services.update_resource(pk, **properties)
        except Resource.DoesNotExist:
            raise Http404("Ресурс не найден.") from None
        except LibraryError as failure:
            if action == "update":
                mode, draft, error = "", post, failure
            else:
                mode, cutter_error = ("set_cutter" if action == "set_cutter" else ""), failure
        else:
            if post.get("then") == "close":
                # Сохранение по вопросу при закрытии окна: дальше список, а не карточка.
                saved_type = Resource.objects.get(pk=pk).catalog_type
                return redirect(f"{reverse('library:catalog')}?type={saved_type}")
            return redirect("library:resource_detail", pk=pk)
    context = {
        # Под окном лежит список без фильтров: закрытие окна ведёт на него же.
        **_catalog_context(request, resource.catalog_type, QueryDict()),
        **_filter_lists(),
        **_file_facts(request, resource),
        # Поля окна лежат отдельно: у фильтров списка свои отметки тегов и коллекций.
        "form": _edit_fields(resource, draft),
        "mode": mode,
        "error": error,
        "cutter_error": cutter_error,
    }
    if mode == "set_cutter":
        context["cutters"] = services.find_resources(catalog_type=CatalogType.CUTTERS)
    return render(request, "library/catalog.html", context)


def _file_facts(request, resource, check=None, file_error=None):
    """Данные файла для карточки: текущего или проверенного на замену."""
    if check:
        facts = {
            "file_name": _shown_name(request, "stl"),
            "size_mm": check.report.size_mm,
            "triangle_count": check.report.triangle_count,
            "passed": geometry.passed_checks(check.report.warnings),
            "warnings": _warning_texts(check),
            "same_file": check.sha256 == resource.stl_sha256,
            "duplicates": [d for d in check.duplicates if d.pk != resource.pk],
        }
    else:
        facts = {
            "file_name": resource.stl_original_name,
            "size_mm": (resource.size_x_mm, resource.size_y_mm, resource.size_z_mm),
            "triangle_count": resource.geometry_report.get("triangle_count"),
            "passed": resource.geometry_passed,
            "warnings": resource.geometry_warnings,
        }
    return {"resource": resource, "check": check, "file_error": file_error, **facts}


@require_POST
def resource_replace_check(request, pk):
    """Проверка файла, выбранного в карточке на замену. Ресурс не меняется."""
    resource = get_object_or_404(Resource, pk=pk)
    check = error = None
    try:
        _, stl_bytes = _uploaded_stl(request)
        check = services.check_stl(stl_bytes)
    except LibraryError as failure:
        error = failure
    return render(request, "library/_resource_file_check.html", _file_facts(request, resource, check, error))


def resource_model(request, pk):
    """Модель для 3D-просмотра. Скачивание исходного файла идёт по своему адресу."""
    resource = get_object_or_404(Resource, pk=pk)
    return FileResponse(resource.stl.open("rb"), content_type="model/stl")


def resource_preview(request, pk):
    """Превью ресурса. POST принимает превью от карточки, если его ещё нет."""
    resource = get_object_or_404(Resource, pk=pk)
    if request.method == "POST":
        upload = request.FILES.get("preview")
        try:
            services.add_missing_preview(pk, upload.read() if upload else b"")
        except LibraryError as error:
            return HttpResponseBadRequest(error.message)
        return HttpResponse(status=204)
    if not resource.preview:
        raise Http404("У ресурса нет превью.")
    return FileResponse(resource.preview.open("rb"), content_type="image/png")


def resource_download(request, pk):
    resource = get_object_or_404(Resource, pk=pk)
    return FileResponse(
        resource.stl.open("rb"),
        as_attachment=True,
        filename=resource.stl_original_name,
        content_type="model/stl",
    )


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _admin(request, title, body, load, actions=None):
    """Страница справочника.

    Состояние страницы задают mode и mode_id: какая запись открыта и в каком
    виде (правка, подтверждение удаления, связанные ресурсы). GET берёт их из
    адреса. POST вызывает сервис по полю action. При отказе сервиса та же
    форма открывается снова с введёнными значениями и текстом ошибки.

    actions: имя действия → (функция от POST и id записи, режим формы при отказе).
    load: функция от mode и mode_id, возвращает данные для шаблона.
    HTMX получает только тело страницы, обычный запрос — страницу целиком.
    """
    htmx = request.headers.get("HX-Request") == "true"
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
            mode, draft, error = error_mode, request.POST, failure
        else:
            if not htmx:
                return redirect(request.path)
    context = {
        "sections": ADMIN_SECTIONS,
        "title": title,
        "crumb": "Настройки",
        "body": body,
        "mode": mode,
        "mode_id": mode_id,
        "draft": draft,
        "error": error,
        **load(mode, mode_id),
    }
    return render(request, body if htmx else "library/admin_page.html", context)


def admin_home(request):
    context = {
        "sections": ADMIN_SECTIONS,
        "crumb": "Настройки",
        "summary": services.library_summary(),
    }
    return render(request, "library/admin_home.html", context)


def admin_groups(request):
    def load(mode, mode_id):
        groups = TechnicalGroup.objects.annotate(
            collection_count=Count("collections", distinct=True),
            tile_count=Count("tiles", distinct=True),
        )
        related = []
        record = None
        if mode in ("view", "edit", "delete"):
            record = groups.filter(pk=mode_id).first()
            related = services.technical_group_dependencies(mode_id)
        return {"groups": groups, "record": record, "related": related}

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
        "delete": (lambda post, pk: services.delete_technical_group(pk), "delete"),
    }
    return _admin(request, "Группы", "library/_admin_groups.html", load, actions)


def admin_collections(request):
    def load(mode, mode_id):
        collections = Collection.objects.select_related("technical_group").annotate(
            tile_count=Count("tiles")
        )
        related = []
        record = None
        if mode in ("view", "edit", "delete"):
            record = collections.filter(pk=mode_id).first()
            related = [f"Плитка «{tile.name}»" for tile in Resource.objects.filter(collections=mode_id)]
        return {
            "collections": collections,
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
        "delete": (lambda post, pk: services.delete_collection(pk), "delete"),
    }
    return _admin(request, "Коллекции", "library/_admin_collections.html", load, actions)


def admin_tags(request):
    def load(mode, mode_id):
        tags = Tag.objects.annotate(resource_count=Count("resources"))
        related = []
        if mode == "view_tag":
            related = [
                f"{resource.get_kind_display()} «{resource.name}»"
                for resource in Resource.objects.filter(tags=mode_id)
            ]
        return {
            "tag_groups": TagGroup.objects.prefetch_related(Prefetch("tags", queryset=tags)),
            "related": related,
        }

    actions = {
        "create_group": (lambda post, pk: services.create_tag_group(post.get("name")), "create_group"),
        "update_group": (
            lambda post, pk: services.rename_tag_group(pk, post.get("name")),
            "edit_group",
        ),
        "delete_group": (lambda post, pk: services.delete_tag_group(pk), "delete_group"),
        # У нового тега id — это группа, в которую его добавляют.
        "create_tag": (lambda post, pk: services.create_tag(post.get("name"), pk), "create_tag"),
        "update_tag": (
            lambda post, pk: services.update_tag(pk, post.get("name"), post.get("group_id")),
            "edit_tag",
        ),
        "delete_tag": (lambda post, pk: services.delete_tag(pk), "delete_tag"),
    }
    return _admin(request, "Теги", "library/_admin_tags.html", load, actions)


def admin_users(request):
    return _admin(request, "Пользователи", "library/_admin_users.html", lambda mode, mode_id: {})
