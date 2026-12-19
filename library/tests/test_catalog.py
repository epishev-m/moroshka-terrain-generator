from django.test import TestCase
from django.urls import reverse

from library import services
from library.models import CatalogType, Collection, Resource, Tag, TagGroup, TechnicalGroup

from .test_models import make_resource


class CatalogData(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.standard = TechnicalGroup.objects.create(name="Стандарт")
        cls.compact = TechnicalGroup.objects.create(name="Компакт")
        cls.large = TechnicalGroup.objects.create(name="Крупный")
        cls.catacombs = Collection.objects.create(name="Катакомбы", technical_group=cls.standard)
        cls.station = Collection.objects.create(name="Станция", technical_group=cls.compact)

        setting = TagGroup.objects.create(name="Сеттинг")
        material = TagGroup.objects.create(name="Материал")
        cls.fantasy = Tag.objects.create(name="Фэнтези", group=setting)
        cls.scifi = Tag.objects.create(name="Sci-Fi", group=setting)
        cls.universal = Tag.objects.create(name="Универсальный", group=setting)
        cls.metal = Tag.objects.create(name="Металл", group=material)
        cls.wood = Tag.objects.create(name="Дерево", group=material)

        cls.masonry = cls.template("Каменная кладка", [cls.fantasy])
        cls.armor = cls.tile("Бронеплита", cls.compact, [cls.scifi, cls.metal], [cls.station])
        cls.planks = cls.template("Дощатый настил", [cls.fantasy, cls.wood])
        cls.smooth = cls.tile("Гладкая плита", cls.large, [cls.universal], [])
        cls.hatch = cls.element("Ревизионный люк", [cls.scifi, cls.metal])
        cls.ring = cls.element("Кольцо с проушиной", [cls.fantasy, cls.metal, cls.wood])

    @staticmethod
    def tile(name, group, tags, collections):
        resource = make_resource(name=name, technical_group=group)
        resource.tags.set(tags)
        resource.collections.set(collections)
        return resource

    @staticmethod
    def template(name, tags):
        resource = make_resource(name=name, kind=Resource.Kind.TEMPLATE)
        resource.tags.set(tags)
        return resource

    @staticmethod
    def element(name, tags):
        resource = make_resource(name=name, kind=Resource.Kind.ELEMENT)
        resource.tags.set(tags)
        return resource

    def assertFound(self, expected, **filters):
        found = services.find_resources(**filters)
        self.assertEqual(sorted(r.name for r in found), sorted(r.name for r in expected))


class FindResourcesTests(CatalogData):
    def test_no_filters_return_everything(self):
        self.assertEqual(services.find_resources().count(), 6)

    def test_kind_limits_to_tab(self):
        self.assertFound([self.hatch, self.ring], kind=Resource.Kind.ELEMENT)

    def test_search_ignores_case_and_extra_spaces_in_cyrillic(self):
        self.assertFound([self.masonry], query="  КАМЕННАЯ   кл ")
        self.assertFound([self.armor, self.smooth], query="плит")

    def test_any_selected_tag_matches_and_resource_is_listed_once(self):
        """Сценарии приёмки: фэнтези с универсальным; модуль с двумя выбранными тегами."""
        self.assertFound(
            [self.masonry, self.planks, self.smooth, self.ring],
            tag_ids=[self.fantasy.pk, self.universal.pk],
        )
        self.assertFound([self.ring], kind=Resource.Kind.ELEMENT, tag_ids=[self.wood.pk])
        found = services.find_resources(
            kind=Resource.Kind.ELEMENT, tag_ids=[self.metal.pk, self.wood.pk]
        )
        self.assertEqual([r.name for r in found], ["Кольцо с проушиной", "Ревизионный люк"])

    def test_two_groups_tag_and_name_part(self):
        """Сценарий приёмки: группы ограничивают плитки, для модулей — только тег и поиск."""
        self.assertFound(
            [self.masonry, self.ring],
            technical_group_ids=[self.standard.pk, self.compact.pk],
            tag_ids=[self.fantasy.pk],
            query="к",
        )

    def test_group_change_keeps_elements(self):
        """Сценарий приёмки: смена группы не меняет список модулей с тегом Sci-Fi."""
        for group, tiles in ((self.standard, []), (self.compact, [self.armor])):
            with self.subTest(group.name):
                self.assertFound(
                    [*tiles, self.hatch], technical_group_ids=[group.pk], tag_ids=[self.scifi.pk]
                )

    def test_collections_and_without_collection(self):
        """Коллекции есть только у плиток: шаблоны и модули с ними в выдачу не попадают."""
        self.assertFound([], collection_ids=[self.catacombs.pk])
        self.assertFound([self.armor], collection_ids=[self.catacombs.pk, self.station.pk])
        self.assertFound([self.smooth], without_collection=True)
        self.assertFound(
            [self.armor, self.smooth], collection_ids=[self.station.pk], without_collection=True
        )

    def test_tile_in_two_collections_is_listed_once(self):
        second = Collection.objects.create(name="Орбита", technical_group=self.compact)
        self.armor.collections.add(second)
        found = services.find_resources(collection_ids=[self.station.pk, second.pk])
        self.assertEqual([r.pk for r in found], [self.armor.pk])

    def test_catalog_types_split_models_templates_and_modules(self):
        """Сценарий приёмки: типы каталога."""
        self.assertFound([self.armor, self.smooth], catalog_type=CatalogType.MODELS)
        self.assertFound([self.masonry, self.planks], catalog_type=CatalogType.TEMPLATES)
        self.assertFound([self.hatch, self.ring], catalog_type=CatalogType.MODULES)
        self.assertFound([self.smooth], catalog_type=CatalogType.MODELS, without_collection=True)


class CatalogPageTests(CatalogData):
    def open(self, **params):
        return self.client.get(reverse("library:catalog"), params)

    def names(self, response):
        return sorted(r.name for r in response.context["resources"])

    def test_without_type_shows_type_tiles(self):
        """Сценарий приёмки: каталог без выбранного типа."""
        url = reverse("library:catalog")
        for response in (self.open(), self.open(type="nonsense")):
            for key in ("models", "templates", "modules", "cutters"):
                self.assertContains(response, f'class="module" href="{url}?type={key}"')
            for text in ("Готовых моделей: 2", "Шаблонов: 2", "Модулей: 2", "Вырезов: 0"):
                self.assertContains(response, text)
            self.assertNotContains(response, 'class="card"')

    def test_type_limits_listing(self):
        """Сценарий приёмки: готовые модели без шаблонов и модулей."""
        modules = self.open(type="models")
        self.assertEqual(self.names(modules), ["Бронеплита", "Гладкая плита"])
        self.assertNotContains(modules, "◇ Шаблон")
        self.assertEqual(
            self.names(self.open(type="templates")), ["Дощатый настил", "Каменная кладка"]
        )
        self.assertEqual(self.names(self.open(type="models", collection=["none"])), ["Гладкая плита"])

    def test_types_are_links_in_navigation(self):
        url = reverse("library:catalog")
        everything = self.open()
        for key in ("models", "templates", "modules", "cutters"):
            self.assertContains(everything, f'<a href="{url}?type={key}">')
        self.assertNotContains(everything, "Заготовки")
        self.assertNotContains(everything, "Эффекты")

        elements = self.open(type="modules")
        self.assertContains(
            elements, f'<a href="{url}?type=modules" class="on" aria-current="page">'
        )
        self.assertContains(elements, '<input type="hidden" name="type" value="modules">')

    def test_filters_come_from_address(self):
        response = self.open(
            type="models",
            q="пли",
            group=[self.standard.pk, self.compact.pk],
            tag=[self.scifi.pk, self.universal.pk],
        )
        self.assertEqual(self.names(response), ["Бронеплита"])
        self.assertContains(response, "Найдено 1")
        elements = self.open(type="modules", q="к", tag=[self.fantasy.pk])
        self.assertEqual(self.names(elements), ["Кольцо с проушиной"])

    def test_malformed_values_are_ignored(self):
        response = self.open(type="models", group=["abc", ""], tag=["-1x"], collection=["?"])
        self.assertEqual(len(response.context["resources"]), 2)

    def test_import_window_takes_kind_from_type(self):
        kinds = {"models": "tile", "templates": "template", "modules": "element", "cutters": "cutter"}
        for catalog_type, kind in kinds.items():
            with self.subTest(catalog_type):
                page = self.open(type=catalog_type)
                self.assertContains(page, '<dialog id="import-dialog"')
                self.assertContains(page, f'name="kind" id="import-kind" value="{kind}"')
                self.assertContains(page, f'hx-post="{reverse("library:resource_import")}"')
                self.assertContains(page, "three.module.min.js")
                self.assertNotContains(page, "<select")
        self.assertEqual(self.client.get(reverse("library:resource_import")).status_code, 405)

    def test_panel_lists_filters_and_marks_selection(self):
        response = self.open(
            type="models", group=[self.standard.pk], collection=["none", self.station.pk]
        )
        for text in ("Группы", "Катакомбы", "Без коллекции", "Sci-Fi"):
            self.assertContains(response, text)
        self.assertNotContains(response, "Только шаблоны")
        self.assertContains(
            response, f'name="group" value="{self.standard.pk}" checked', html=False
        )
        self.assertEqual(response.context["counts"], {"group": 1, "collection": 2, "tag": 0})

    def test_templates_disable_and_ignore_tile_filters(self):
        response = self.open(type="templates", group=[self.large.pk], collection=["none"])
        self.assertEqual(self.names(response), ["Дощатый настил", "Каменная кладка"])
        self.assertContains(response, 'name="collection" value="none" disabled')
        self.assertContains(response, f'name="group" value="{self.large.pk}" disabled')
        self.assertEqual(response.context["counts"], {"group": 0, "collection": 0, "tag": 0})

    def test_elements_disable_and_ignore_tile_filters(self):
        response = self.open(type="modules", collection=[self.catacombs.pk])
        self.assertEqual(self.names(response), ["Кольцо с проушиной", "Ревизионный люк"])
        self.assertContains(response, 'name="collection" value="none" disabled')
        self.assertContains(response, f'name="group" value="{self.standard.pk}" disabled')
        self.assertContains(response, f'name="tag" value="{self.metal.pk}">')

    def test_reset_keeps_type(self):
        response = self.open(type="templates", q="нет такого")
        self.assertEqual(self.names(response), [])
        self.assertContains(response, "Ничего не найдено")
        self.assertContains(response, f'href="{reverse("library:catalog")}?type=templates"')

    def test_htmx_gets_results_with_counters(self):
        response = self.client.get(
            reverse("library:catalog"),
            {"type": "templates", "tag": [self.wood.pk]},
            headers={"HX-Request": "true"}
        )
        self.assertContains(response, "Дощатый настил")
        self.assertContains(response, "hx-swap-oob")
        self.assertContains(response, 'id="results-summary" class="muted summary" role="status" hx-swap-oob="true">Найдено 1<')
        self.assertNotContains(response, "<html")
        self.assertIn("HX-Request", response["Vary"])


class EmptyCatalogTests(TestCase):
    def test_empty_library_is_not_reported_as_failed_search(self):
        response = self.client.get(reverse("library:catalog"), {"type": "models"})
        self.assertContains(response, "В разделе «Готовые модели» пока нет ресурсов.")
        self.assertNotContains(response, "Ничего не найдено")
        self.assertContains(response, "data-import-open", count=2)
        self.assertContains(response, "Без коллекции")
