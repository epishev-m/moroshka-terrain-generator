from pathlib import PurePath

from django.core.exceptions import ObjectDoesNotExist
from django.db.models import Count, Prefetch
from django.http import FileResponse, Http404, HttpResponse, HttpResponseBadRequest, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.cache import patch_vary_headers
from django.views.decorators.http import require_POST

import geometry

from . import services
from .models import Collection, Resource, Tag, TagGroup, TechnicalGroup
from .services import DuplicateSTL, LibraryError

ASSET_TABS = [
    ("all", "Все"),
    ("templates", "Шаблоны"),
    ("elements", "Элементы"),
    ("effects", "Эффекты"),
]
TAB_KINDS = {"templates": Resource.Kind.TILE, "elements": Resource.Kind.ELEMENT}
# Вкладки, где в панели есть коллекции. У каталога вкладок нет, его вкладка — пустая строка.
TILE_FILTER_TABS = ("", "all", "templates")
NO_COLLECTION = "none"

ADMIN_SECTIONS = [
    ("library:admin_groups", "Технические группы"),
    ("library:admin_collections", "Коллекции"),
    ("library:admin_tags", "Теги"),
    ("library:admin_users", "Пользователи"),
]


def home(request):
    return render(request, "library/home.html")


def _ids(values):
    return sorted({int(value) for value in values if value.isdecimal()})


def catalog(request):
    return _listing(request, services.MODELS, "Каталог", "Библиотека", [])


def assets(request):
    return _listing(request, services.ASSETS, "Список ассетов", "Список ассетов", ASSET_TABS)


def _listing(request, section, title, crumb, section_tabs):
    """Состояние списка целиком лежит в адресе: вкладка, поиск и отметки фильтров."""
    params = request.GET
    tab = ""
    if section_tabs:
        tab = params.get("type", "all")
        if tab not in dict(section_tabs):
            tab = "all"
    query = params.get("q", "").strip()
    group_ids = _ids(params.getlist("group"))
    tag_ids = _ids(params.getlist("tag"))
    # Коллекции относятся к плиткам: на остальных вкладках их нет в панели и в ссылках.
    tile_filters = tab in TILE_FILTER_TABS
    collection_ids = _ids(params.getlist("collection")) if tile_filters else []
    without_collection = tile_filters and NO_COLLECTION in params.getlist("collection")

    kept = QueryDict(mutable=True)
    if query:
        kept["q"] = query
    kept.setlist("group", group_ids)
    kept.setlist("tag", tag_ids)
    tile_kept = QueryDict(mutable=True)
    tile_kept.setlist("collection", [*collection_ids, *([NO_COLLECTION] if without_collection else [])])
    tabs = []
    for key, label in section_tabs:
        link = QueryDict(mutable=True)
        link["type"] = key
        link.update(kept)
        if key in TILE_FILTER_TABS:
            link.update(tile_kept)
        tabs.append((key, label, f"{request.path}?{link.urlencode()}"))

    context = {
        "tabs": tabs,
        "tab": tab,
        "title": title,
        "crumb": crumb,
        "page_url": request.path,
        "import_url": reverse("library:resource_import") + _import_query(section, tab),
        "reset_url": f"{request.path}?type={tab}" if tab else request.path,
    }
    htmx = request.headers.get("HX-Request") == "true"
    if tab != "effects":
        resources = services.find_resources(
            section=section,
            kind=TAB_KINDS.get(tab),
            query=query,
            technical_group_ids=group_ids,
            collection_ids=collection_ids,
            without_collection=without_collection,
            tag_ids=tag_ids,
        )
        context.update(
            resources=resources.select_related("technical_group").prefetch_related("tags"),
            query=query,
            tile_filters=tile_filters,
            chosen_groups=set(group_ids),
            chosen_collections=set(collection_ids),
            chosen_tags=set(tag_ids),
            without_collection=without_collection,
            counts={
                "group": len(group_ids),
                "collection": len(collection_ids) + without_collection,
                "tag": len(tag_ids),
            },
            filtered=bool(query or group_ids or tag_ids or collection_ids or without_collection),
        )
        if not htmx:
            context.update(
                groups=TechnicalGroup.objects.all(),
                collections=Collection.objects.select_related("technical_group"),
                tag_groups=TagGroup.objects.prefetch_related("tags"),
            )
    template = "library/_catalog_update.html" if htmx else "library/catalog.html"
    response = render(request, template, context)
    # Один адрес отдаёт и страницу, и её часть для HTMX: кэш браузера должен их различать.
    patch_vary_headers(response, ["HX-Request"])
    return response


def _import_query(section, tab):
    if section == services.MODELS:
        return ""
    return "?kind=element" if tab == "elements" else "?template=1"


def _uploaded_stl(request):
    upload = request.FILES.get("stl")
    if upload is None:
        raise LibraryError("Выберите файл STL.")
    return upload.name, upload.read()


def _uploaded_cutter(request):
    """Имя и проверка выреза из формы импорта. У плитки выреза нет, файл отбрасываем."""
    upload = request.FILES.get("cutter")
    if upload is None or request.POST.get("kind") != Resource.Kind.ELEMENT:
        return "", None
    return upload.name, services.check_cutter(upload.read())


def _warning_texts(check):
    return [geometry.warning_text(w.code, w.count) for w in check.report.warnings]


def _import_details(request, check=None, error=None, name=None, cutter=None):
    """Часть формы импорта под выбором файла: итог проверки и поля ресурса."""
    post = request.POST
    if name is not None and post.get("preset_template") == "1":
        # Импорт открыт из списка ассетов: при первом показе полей шаблон уже отмечен.
        post = post.copy()
        post["is_template"] = "1"
    context = {"check": check, "error": error, "values": post}
    if check:
        context.update(
            name=post.get("name", "") if name is None else name,
            warnings=_warning_texts(check),
            cutter=cutter,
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
    name = None if request.headers.get("HX-Trigger") == "import-cutter" else PurePath(file_name).stem
    try:
        _, cutter = _uploaded_cutter(request)
    except LibraryError as error:
        return _import_details(request, check, error, name=name)
    return _import_details(request, check, name=name, cutter=cutter)


def _import_from_request(request, check, file_name, name, cutter=None, cutter_name=""):
    post = request.POST
    preview = request.FILES.get("preview")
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
    )


def resource_import(request):
    """Импорт идёт через HTMX: файл остаётся в поле формы, пока сервер отвечает частями."""
    if request.method != "POST":
        kind = request.GET.get("kind")
        if kind not in Resource.Kind.values:
            kind = Resource.Kind.TILE
        preset_template = kind == Resource.Kind.TILE and request.GET.get("template") == "1"
        to_assets = preset_template or kind == Resource.Kind.ELEMENT
        context = {
            "kinds": Resource.Kind.choices,
            "kind": kind,
            "preset_template": preset_template,
            "to_assets": to_assets,
            "crumb": "Список ассетов" if to_assets else "Библиотека",
        }
        return render(request, "library/import.html", context)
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
        "batch": True,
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


def _crumb(resource):
    return "Список ассетов" if resource.is_asset else "Библиотека"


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
        },
        "chosen_tags": {str(tag.pk) for tag in resource.tags.all()},
        "chosen_collections": {str(collection.pk) for collection in resource.collections.all()},
    }


def resource_detail(request, pk):
    """Карточка ресурса. Режим из адреса открывает форму правки или подтверждение удаления."""
    resources = Resource.objects.select_related("technical_group").prefetch_related(
        "tags__group", "collections"
    )
    resource = get_object_or_404(resources, pk=pk)
    mode = request.GET.get("mode", "")
    draft = error = cutter_error = None
    if request.method == "POST":
        post = request.POST
        action = post.get("action")
        if action not in ("update", "delete", "set_cutter", "delete_cutter"):
            return HttpResponseBadRequest("Неизвестное действие.")
        try:
            if action == "delete":
                services.delete_resource(pk)
                return redirect("library:assets" if resource.is_asset else "library:catalog")
            if action == "set_cutter":
                upload = request.FILES.get("cutter")
                if upload is None:
                    raise LibraryError("Выберите файл выреза.")
                services.set_cutter(pk, services.check_cutter(upload.read()), stl_name=upload.name)
            elif action == "delete_cutter":
                services.remove_cutter(pk)
            else:
                services.update_resource(
                    pk,
                    name=post.get("name"),
                    description=post.get("description", ""),
                    tag_ids=post.getlist("tags"),
                    technical_group_id=post.get("technical_group_id"),
                    collection_ids=post.getlist("collections"),
                    is_template=post.get("is_template") == "1",
                )
        except Resource.DoesNotExist:
            raise Http404("Ресурс не найден.") from None
        except LibraryError as failure:
            if action == "update":
                mode, draft, error = "edit", post, failure
            else:
                mode, cutter_error = "", failure
        else:
            return redirect("library:resource_detail", pk=pk)
    context = {
        "resource": resource,
        "crumb": _crumb(resource),
        "mode": mode,
        "error": error,
        "cutter_error": cutter_error,
    }
    if mode == "edit":
        context.update(
            _edit_fields(resource, draft),
            tag_groups=TagGroup.objects.prefetch_related("tags"),
            groups=TechnicalGroup.objects.prefetch_related("collections"),
        )
    return render(request, "library/resource.html", context)


def _replace_details(request, resource, check=None, error=None):
    context = {"resource": resource, "check": check, "error": error}
    if check:
        context.update(
            warnings=[geometry.warning_text(w.code, w.count) for w in check.report.warnings],
            same_file=check.sha256 == resource.stl_sha256,
            duplicates=[d for d in check.duplicates if d.pk != resource.pk],
        )
    return render(request, "library/_replace_details.html", context)


@require_POST
def resource_replace_check(request, pk):
    resource = get_object_or_404(Resource, pk=pk)
    try:
        _, stl_bytes = _uploaded_stl(request)
        check = services.check_stl(stl_bytes)
    except LibraryError as error:
        return _replace_details(request, resource, error=error)
    return _replace_details(request, resource, check)


def resource_replace(request, pk):
    """Замена STL устроена как импорт: проверка при выборе файла, сохранение через HTMX."""
    resource = get_object_or_404(Resource, pk=pk)
    if request.method != "POST":
        context = {"resource": resource, "crumb": _crumb(resource)}
        return render(request, "library/replace.html", context)
    try:
        file_name, stl_bytes = _uploaded_stl(request)
        check = services.check_stl(stl_bytes)
    except LibraryError as error:
        return _replace_details(request, resource, error=error)
    preview = request.FILES.get("preview")
    try:
        services.replace_stl(
            pk, check, stl_name=file_name, preview_png=preview.read() if preview else b""
        )
    except Resource.DoesNotExist:
        raise Http404("Ресурс не найден.") from None
    except LibraryError as error:
        return _replace_details(request, resource, check, error)
    response = HttpResponse()
    response["HX-Redirect"] = reverse("library:resource_detail", args=[pk])
    return response


def resource_model(request, pk):
    """Модель для 3D-просмотра. Скачивание исходного файла идёт по своему адресу."""
    resource = get_object_or_404(Resource, pk=pk)
    return FileResponse(resource.stl.open("rb"), content_type="model/stl")


def resource_cutter(request, pk):
    """Вырез элемента: для 3D-просмотра, а с параметром download — для скачивания."""
    resource = get_object_or_404(Resource, pk=pk)
    if not resource.cutter:
        raise Http404("У ресурса нет выреза.")
    return FileResponse(
        resource.cutter.open("rb"),
        as_attachment="download" in request.GET,
        filename=resource.cutter_original_name,
        content_type="model/stl",
    )


def resource_preview(request, pk):
    resource = get_object_or_404(Resource, pk=pk)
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
    mode = request.GET.get("mode", "") if mode_id else ""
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
        "crumb": "Администрирование",
        "body": body,
        "mode": mode,
        "mode_id": mode_id,
        "draft": draft,
        "error": error,
        **load(mode, mode_id),
    }
    return render(request, body if htmx else "library/admin_page.html", context)


def admin_groups(request):
    def load(mode, mode_id):
        groups = TechnicalGroup.objects.annotate(
            collection_count=Count("collections", distinct=True),
            tile_count=Count("tiles", distinct=True),
        )
        related = []
        if mode in ("view", "delete"):
            related = services.technical_group_dependencies(mode_id)
        return {"groups": groups, "related": related}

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
    return _admin(request, "Технические группы", "library/_admin_groups.html", load, actions)


def admin_collections(request):
    def load(mode, mode_id):
        collections = Collection.objects.select_related("technical_group").annotate(
            tile_count=Count("tiles")
        )
        related = []
        if mode == "view":
            related = [f"Плитка «{tile.name}»" for tile in Resource.objects.filter(collections=mode_id)]
        return {
            "collections": collections,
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
