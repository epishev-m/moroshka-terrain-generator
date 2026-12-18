from django.db.models import Count
from django.shortcuts import render

from .models import Collection, Resource, TagGroup, TechnicalGroup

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


def _admin(request, template, title, **context):
    context.update(sections=ADMIN_SECTIONS, title=title, crumb="Администрирование")
    return render(request, template, context)


def admin_collections(request):
    collections = Collection.objects.select_related("technical_group").annotate(
        tile_count=Count("tiles")
    )
    return _admin(request, "library/admin_collections.html", "Коллекции", collections=collections)


def admin_groups(request):
    groups = TechnicalGroup.objects.annotate(
        collection_count=Count("collections", distinct=True),
        tile_count=Count("tiles", distinct=True),
    )
    return _admin(request, "library/admin_groups.html", "Технические группы", groups=groups)


def admin_tags(request):
    tag_groups = TagGroup.objects.prefetch_related("tags")
    return _admin(request, "library/admin_tags.html", "Теги", tag_groups=tag_groups)


def admin_users(request):
    return _admin(request, "library/admin_users.html", "Пользователи")
