from pathlib import PurePath

from django.core.exceptions import ObjectDoesNotExist
from django.db.models import Count, Prefetch
from django.http import FileResponse, Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

import geometry

from . import services
from .models import Collection, Resource, Tag, TagGroup, TechnicalGroup
from .services import LibraryError

CATALOG_TABS = [
    ("all", "Все"),
    ("tiles", "Модели"),
    ("elements", "Элементы"),
    ("effects", "Эффекты"),
]
TAB_KINDS = {"tiles": Resource.Kind.TILE, "elements": Resource.Kind.ELEMENT}

ADMIN_SECTIONS = [
    ("library:admin_collections", "Коллекции"),
    ("library:admin_groups", "Технические группы"),
    ("library:admin_tags", "Теги"),
    ("library:admin_users", "Пользователи"),
]


def home(request):
    return render(request, "library/home.html")


def catalog(request):
    tab = request.GET.get("type", "all")
    if tab not in dict(CATALOG_TABS):
        tab = "all"
    context = {"tabs": CATALOG_TABS, "tab": tab, "crumb": "Библиотека"}
    if tab != "effects":
        resources = Resource.objects.select_related("technical_group").prefetch_related("tags")
        if tab in TAB_KINDS:
            resources = resources.filter(kind=TAB_KINDS[tab])
        context["resources"] = resources
    return render(request, "library/catalog.html", context)


def _uploaded_stl(request):
    upload = request.FILES.get("stl")
    if upload is None:
        raise LibraryError("Выберите файл STL.")
    return upload.name, upload.read()


def _import_details(request, check=None, error=None, name=None):
    """Часть формы импорта под выбором файла: итог проверки и поля ресурса."""
    post = request.POST
    context = {"check": check, "error": error, "values": post}
    if check:
        context.update(
            name=post.get("name", "") if name is None else name,
            warnings=[geometry.warning_text(w.code, w.count) for w in check.report.warnings],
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
    return _import_details(request, check, name=PurePath(file_name).stem)


def resource_import(request):
    """Импорт идёт через HTMX: файл остаётся в поле формы, пока сервер отвечает частями."""
    if request.method != "POST":
        kind = request.GET.get("kind")
        if kind not in Resource.Kind.values:
            kind = Resource.Kind.TILE
        context = {"kinds": Resource.Kind.choices, "kind": kind, "crumb": "Библиотека"}
        return render(request, "library/import.html", context)
    try:
        file_name, stl_bytes = _uploaded_stl(request)
        check = services.check_stl(stl_bytes)
    except LibraryError as error:
        return _import_details(request, error=error)
    post = request.POST
    preview = request.FILES.get("preview")
    try:
        resource = services.import_resource(
            check,
            kind=post.get("kind"),
            stl_name=file_name,
            preview_png=preview.read() if preview else b"",
            name=post.get("name"),
            description=post.get("description", ""),
            tag_ids=post.getlist("tags"),
            technical_group_id=post.get("technical_group_id"),
            collection_ids=post.getlist("collections"),
            is_template=post.get("is_template") == "1",
            allow_duplicate=post.get("allow_duplicate") == "1",
        )
    except LibraryError as error:
        return _import_details(request, check, error)
    response = HttpResponse()
    response["HX-Redirect"] = reverse("library:resource_detail", args=[resource.pk])
    return response


def resource_detail(request, pk):
    resource = get_object_or_404(
        Resource.objects.select_related("technical_group").prefetch_related("tags__group", "collections"),
        pk=pk,
    )
    return render(request, "library/resource.html", {"resource": resource, "crumb": "Библиотека"})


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
