from django.core.exceptions import ObjectDoesNotExist
from django.db.models import Count, Prefetch
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import redirect, render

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
