from django.test import TestCase
from django.urls import reverse

from library import services
from library.models import Collection, Resource, Tag, TagGroup, TechnicalGroup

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

        cls.masonry = cls.tile("Каменная кладка", cls.standard, [cls.fantasy], [cls.catacombs], True)
        cls.armor = cls.tile("Бронеплита", cls.compact, [cls.scifi, cls.metal], [cls.station])
        cls.planks = cls.tile("Дощатый настил", cls.standard, [cls.fantasy, cls.wood], [], True)
        cls.smooth = cls.tile("Гладкая плита", cls.large, [cls.universal], [])
        cls.hatch = cls.element("Ревизионный люк", [cls.scifi, cls.metal])
        cls.ring = cls.element("Кольцо с проушиной", [cls.fantasy, cls.metal, cls.wood])

    @staticmethod
    def tile(name, group, tags, collections, is_template=False):
        resource = make_resource(name=name, technical_group=group, is_template=is_template)
        resource.tags.set(tags)
        resource.collections.set(collections)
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
        """Сценарии приёмки: фэнтези с универсальным; элемент с двумя выбранными тегами."""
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
        """Сценарий приёмки: группы ограничивают плитки, для элементов — только тег и поиск."""
        self.assertFound(
            [self.masonry, self.ring],
            technical_group_ids=[self.standard.pk, self.compact.pk],
            tag_ids=[self.fantasy.pk],
            query="к",
        )

    def test_group_change_keeps_elements(self):
        """Сценарий приёмки: смена технической группы не меняет список элементов с тегом Sci-Fi."""
        for group, tiles in ((self.standard, []), (self.compact, [self.armor])):
            with self.subTest(group.name):
                self.assertFound(
                    [*tiles, self.hatch], technical_group_ids=[group.pk], tag_ids=[self.scifi.pk]
                )

    def test_collections_and_without_collection(self):
        self.assertFound([self.masonry], collection_ids=[self.catacombs.pk])
        self.assertFound(
            [self.masonry, self.armor], collection_ids=[self.catacombs.pk, self.station.pk]
        )
        self.assertFound([self.planks, self.smooth], without_collection=True)
        self.assertFound(
            [self.masonry, self.planks, self.smooth],
            collection_ids=[self.catacombs.pk],
            without_collection=True,
        )

    def test_tile_in_two_collections_is_listed_once(self):
        second = Collection.objects.create(name="Подземелье", technical_group=self.standard)
        self.masonry.collections.add(second)
        found = services.find_resources(collection_ids=[self.catacombs.pk, second.pk])
        self.assertEqual([r.pk for r in found], [self.masonry.pk])

    def test_sections_split_ready_models_from_assets(self):
        """Сценарии приёмки: каталог без шаблонов и элементов, шаблон без коллекции в ассетах."""
        self.assertFound([self.armor, self.smooth], section=services.MODELS)
        self.assertFound(
            [self.masonry, self.planks, self.hatch, self.ring], section=services.ASSETS
        )
        self.assertFound(
            [self.masonry, self.planks], section=services.ASSETS, kind=Resource.Kind.TILE
        )
        self.assertFound([self.planks], section=services.ASSETS, without_collection=True)
        self.assertFound([self.smooth], section=services.MODELS, without_collection=True)


class ListingPage(CatalogData):
    page = "library:assets"

    def open(self, **params):
        return self.client.get(reverse(self.page), params)

    def names(self, response):
        return sorted(r.name for r in response.context["resources"])


class CatalogPageTests(ListingPage):
    page = "library:catalog"

    def test_shows_only_ready_models_without_tabs(self):
        response = self.open()
        self.assertEqual(self.names(response), ["Бронеплита", "Гладкая плита"])
        self.assertNotContains(response, 'id="tabs"')
        self.assertNotContains(response, "Шаблон")
        self.assertNotContains(response, 'name="type"')

    def test_type_from_old_links_is_ignored(self):
        response = self.open(type="elements")
        self.assertEqual(self.names(response), ["Бронеплита", "Гладкая плита"])

    def test_filters_come_from_address(self):
        response = self.open(q="плит", group=[self.compact.pk, self.standard.pk])
        self.assertEqual(self.names(response), ["Бронеплита"])
        self.assertContains(response, "Найдено 1")

    def test_reset_and_import_links(self):
        response = self.open(q="нет такого")
        self.assertContains(response, "Ничего не найдено")
        self.assertContains(response, f'href="{reverse("library:catalog")}"')
        self.assertContains(response, f'href="{reverse("library:resource_import")}"')

    def test_htmx_gets_results_with_counters_and_no_tabs(self):
        response = self.open_htmx(collection=["none"])
        self.assertContains(response, "Гладкая плита")
        self.assertContains(response, "hx-swap-oob")
        self.assertNotContains(response, 'id="tabs"')

    def open_htmx(self, **params):
        return self.client.get(reverse(self.page), params, headers={"HX-Request": "true"})


class AssetsPageTests(ListingPage):
    def test_filters_come_from_address(self):
        response = self.open(
            type="all",
            q="к",
            group=[self.standard.pk, self.compact.pk],
            tag=[self.fantasy.pk],
        )
        self.assertEqual(self.names(response), ["Каменная кладка", "Кольцо с проушиной"])
        self.assertContains(response, "Найдено 2")
        self.assertContains(response, "Список ассетов")

    def test_templates_tab_and_without_collection(self):
        response = self.open(type="templates")
        self.assertEqual(self.names(response), ["Дощатый настил", "Каменная кладка"])
        response = self.open(type="templates", collection=["none"])
        self.assertEqual(self.names(response), ["Дощатый настил"])

    def test_malformed_values_are_ignored(self):
        response = self.open(group=["abc", ""], tag=["-1x"], collection=["?"])
        self.assertEqual(len(response.context["resources"]), 4)

    def test_import_link_follows_tab(self):
        url = reverse("library:resource_import")
        self.assertContains(self.open(type="templates"), f'href="{url}?template=1"')
        self.assertContains(self.open(type="elements"), f'href="{url}?kind=element"')

    def test_panel_lists_filters_and_marks_selection(self):
        response = self.open(group=[self.standard.pk], collection=["none", self.station.pk])
        for text in ("Технические группы", "Катакомбы", "Без коллекции", "Sci-Fi"):
            self.assertContains(response, text)
        self.assertNotContains(response, "Только шаблоны")
        self.assertContains(
            response, f'name="group" value="{self.standard.pk}" checked', html=False
        )
        self.assertEqual(
            response.context["counts"], {"group": 1, "collection": 2, "tag": 0}
        )

    def test_elements_tab_hides_and_ignores_tile_filters(self):
        response = self.open(type="elements", collection=[self.catacombs.pk])
        self.assertEqual(self.names(response), ["Кольцо с проушиной", "Ревизионный люк"])
        self.assertNotContains(response, "Без коллекции")
        self.assertContains(response, "Технические группы")

    def test_tab_links_keep_filters_and_drop_tile_filters_for_elements(self):
        response = self.open(q="плит", tag=[self.metal.pk], collection=["none"])
        links = {key: url for key, _, url in response.context["tabs"]}
        self.assertIn("q=%D0%BF%D0%BB%D0%B8%D1%82", links["templates"])
        self.assertIn("collection=none", links["templates"])
        self.assertIn(f"tag={self.metal.pk}", links["elements"])
        self.assertNotIn("collection", links["elements"])

    def test_reset_keeps_tab(self):
        response = self.open(type="templates", q="нет такого")
        self.assertEqual(self.names(response), [])
        self.assertContains(response, "Ничего не найдено")
        self.assertContains(response, f'href="{reverse("library:assets")}?type=templates"')

    def test_htmx_gets_results_with_tabs_and_counters(self):
        response = self.client.get(
            reverse("library:assets"), {"tag": [self.wood.pk]}, headers={"HX-Request": "true"}
        )
        self.assertContains(response, "Дощатый настил")
        self.assertContains(response, 'id="tabs"')
        self.assertNotContains(response, "<html")
        self.assertIn("HX-Request", response["Vary"])


class EmptyCatalogTests(TestCase):
    def test_empty_library_is_not_reported_as_failed_search(self):
        for page in ("library:catalog", "library:assets"):
            with self.subTest(page):
                response = self.client.get(reverse(page))
                self.assertContains(response, "В библиотеке пока нет ресурсов.")
                self.assertNotContains(response, "Ничего не найдено")
                self.assertContains(response, "Без коллекции")
