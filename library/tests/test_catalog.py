from django.test import TestCase
from django.urls import reverse

from library import services
from library.models import CatalogType, Collection, TechnicalGroup

from .test_models import make_model, make_component, make_product

PRODUCTS, MODELS, COMPONENTS = CatalogType.PRODUCTS, CatalogType.MODELS, CatalogType.COMPONENTS


class CatalogData(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.standard = TechnicalGroup.objects.create(name="Стандарт")
        cls.compact = TechnicalGroup.objects.create(name="Компакт")
        cls.large = TechnicalGroup.objects.create(name="Крупный")
        cls.catacombs = Collection.objects.create(name="Катакомбы", technical_group=cls.standard)
        cls.station = Collection.objects.create(name="Станция", technical_group=cls.compact)

        # Модель без ссылок, модель изделия, модели детали и выреза одного компонента.
        cls.blank = make_model("Заготовка пола")
        cls.floor_model = make_model("Пол, файл")
        cls.part_model = make_model("Люк, деталь")
        cls.cutter_model = make_model("Люк, вырез")

        cls.masonry = make_product(
            "Каменная кладка", cls.floor_model, [cls.catacombs]
        )
        cls.armor = make_product(
            "Бронеплита", cls.floor_model, [cls.station]
        )
        cls.smooth = make_product("Гладкая плита", cls.floor_model)
        cls.hatch = make_component("Ревизионный люк", cls.part_model, cls.cutter_model)
        cls.ring = make_component("Кольцо с проушиной", cls.part_model, None)

    def assertFound(self, expected, catalog_type, **filters):
        found = services.find_resources(catalog_type, **filters)
        self.assertEqual(sorted(r.name for r in found), sorted(r.name for r in expected))


class FindResourcesTests(CatalogData):
    def test_types_split_products_models_and_components(self):
        """Сценарии: вкладка «Изделия» без моделей и компонентов, на «Моделях» видны все модели."""
        self.assertFound([self.masonry, self.armor, self.smooth], PRODUCTS)
        self.assertFound([self.hatch, self.ring], COMPONENTS)
        self.assertFound([self.blank, self.floor_model, self.part_model, self.cutter_model], MODELS)

    def test_search_ignores_case_and_extra_spaces_in_cyrillic(self):
        self.assertFound([self.masonry], PRODUCTS, query="  КАМЕННАЯ   кл ")
        self.assertFound([self.armor, self.smooth], PRODUCTS, query="плит")

    def test_two_groups_and_name_part(self):
        """Сценарий: группы ограничивают изделия, для моделей и компонентов — только поиск."""
        filters = dict(
            technical_group_ids=[self.standard.pk, self.compact.pk],
            query="к",
        )
        self.assertFound([self.masonry], PRODUCTS, **filters)
        self.assertFound([self.ring, self.hatch], COMPONENTS, **filters)
        self.assertFound([self.blank, self.part_model, self.cutter_model], MODELS, **filters)
        self.assertFound(
            [self.armor], PRODUCTS, technical_group_ids=[self.compact.pk, self.large.pk], query="бро"
        )

    def test_group_change_keeps_components(self):
        """Сценарий: смена группы не меняет список компонентов."""
        for group in (self.standard, self.compact):
            with self.subTest(group.name):
                self.assertFound(
                    [self.hatch, self.ring], COMPONENTS, technical_group_ids=[group.pk]
                )

    def test_collections_and_without_collection(self):
        self.assertFound([self.masonry], PRODUCTS, collection_ids=[self.catacombs.pk])
        self.assertFound([self.smooth], PRODUCTS, without_collection=True)
        self.assertFound(
            [self.armor, self.smooth], PRODUCTS, collection_ids=[self.station.pk], without_collection=True
        )
        self.assertFound([self.hatch, self.ring], COMPONENTS, without_collection=True)

    def test_product_in_two_collections_is_listed_once(self):
        second = Collection.objects.create(name="Орбита", technical_group=self.compact)
        self.armor.collections.add(second)
        found = services.find_resources(PRODUCTS, collection_ids=[self.station.pk, second.pk])
        self.assertEqual([r.pk for r in found], [self.armor.pk])

    def test_model_name_does_not_match_product(self):
        """Сценарий: поиск изделия учитывает его собственное название."""
        bare = make_product("Голая плита", self.blank)
        self.assertFound([bare], PRODUCTS, query="голая")
        self.assertFound([], PRODUCTS, query="заготовка")


class CatalogPageTests(CatalogData):
    def open(self, **params):
        return self.client.get(reverse("library:catalog"), params)

    def names(self, response):
        return sorted(r.name for r in response.context["resources"])

    def test_without_type_shows_type_tiles(self):
        """Сценарий: каталог без выбранного типа."""
        url = reverse("library:catalog")
        for response in (self.open(), self.open(type="nonsense"), self.open(type="cutters")):
            for key in ("products", "models", "components"):
                self.assertContains(response, f'class="module" href="{url}?type={key}"')
            for text in ("Изделий: 3", "Моделей: 4", "Компонентов: 2"):
                self.assertContains(response, text)
            for text in ("Шаблон", "Вырез", "Готовые модели", 'class="card"'):
                self.assertNotContains(response, text)

    def test_type_limits_listing(self):
        """Сценарии: вкладка «Изделия» и вкладка «Модели» со всеми четырьмя моделями."""
        products = self.open(type="products")
        self.assertEqual(self.names(products), ["Бронеплита", "Гладкая плита", "Каменная кладка"])
        for name in ("Ревизионный люк", "Заготовка пола", "Люк, деталь"):
            self.assertNotContains(products, name)
        self.assertEqual(
            self.names(self.open(type="models")),
            ["Заготовка пола", "Люк, вырез", "Люк, деталь", "Пол, файл"],
        )
        self.assertEqual(self.names(self.open(type="products", collection=["none"])), ["Гладкая плита"])

    def test_cards_link_to_typed_addresses_and_show_preview_of_the_model(self):
        products = self.open(type="products")
        self.assertContains(products, f'href="{reverse("library:product_detail", args=[self.armor.pk])}"')
        self.assertContains(products, self.floor_model.preview_url)
        components = self.open(type="components")
        self.assertContains(components, f'href="{reverse("library:component_detail", args=[self.hatch.pk])}"')
        self.assertContains(components, self.part_model.preview_url)
        self.assertNotContains(components, self.cutter_model.preview_url)
        models = self.open(type="models")
        self.assertContains(models, f'href="{reverse("library:model_detail", args=[self.blank.pk])}"')

    def test_types_are_links_in_navigation(self):
        url = reverse("library:catalog")
        everything = self.open()
        for key in ("products", "models", "components"):
            self.assertContains(everything, f'<a href="{url}?type={key}">')
        for text in ("templates", "cutters", "Заготовки", "Эффекты"):
            self.assertNotContains(everything, text)

        components = self.open(type="components")
        self.assertContains(components, f'<a href="{url}?type=components" class="on" aria-current="page">')
        self.assertContains(components, '<input type="hidden" name="type" value="components">')

    def test_filters_come_from_address(self):
        response = self.open(
            type="products",
            q="пли",
            group=[self.standard.pk, self.compact.pk],
        )
        self.assertEqual(self.names(response), ["Бронеплита"])
        self.assertContains(response, "Найдено 1")
        components = self.open(type="components", q="кольцо")
        self.assertEqual(self.names(components), ["Кольцо с проушиной"])

    def test_malformed_values_are_ignored(self):
        response = self.open(type="products", group=["abc", ""], collection=["?"])
        self.assertEqual(len(response.context["resources"]), 3)

    def test_import_window_takes_type_from_the_tab(self):
        titles = {"products": "Новое изделие", "models": "Новая модель", "components": "Новый компонент"}
        for catalog_type, title in titles.items():
            with self.subTest(catalog_type):
                page = self.open(type=catalog_type)
                self.assertContains(page, '<dialog id="import-dialog"')
                self.assertContains(page, title)
                self.assertContains(page, f'name="type" id="import-type" value="{catalog_type}"')
                self.assertContains(page, f'hx-post="{reverse("library:resource_import")}"')
                self.assertContains(page, "three.module.min.js")
                self.assertNotContains(page, "<select")
                # Модель из каталога выбирают для изделия и компонента, вырез — только для компонента.
                picker = catalog_type != "models"
                self.assertContains(page, 'id="picker-dialog"', count=int(picker))
                self.assertContains(page, 'data-pick-open="model"', count=int(picker))
                self.assertContains(page, 'name="cutter"', count=int(catalog_type == "components"))
        self.assertEqual(self.client.get(reverse("library:resource_import")).status_code, 405)

    def test_picker_lists_models_by_search(self):
        picker = reverse("library:model_picker")
        everything = self.client.get(picker)
        for model in (self.blank, self.floor_model, self.part_model, self.cutter_model):
            self.assertContains(everything, f'data-pick-model="{model.pk}"')
        self.assertNotContains(everything, "Бронеплита")
        found = self.client.get(picker, {"q": "нет совпадений"})
        self.assertContains(found, "не подходит ни одна модель")

    def test_panel_lists_filters_and_marks_selection(self):
        response = self.open(
            type="products", group=[self.standard.pk], collection=["none", self.station.pk]
        )
        for text in ("Группы", "Катакомбы", "Без коллекции"):
            self.assertContains(response, text)
        self.assertContains(
            response, f'name="group" value="{self.standard.pk}" checked', html=False
        )
        self.assertEqual(response.context["counts"], {"group": 1, "collection": 2})

    def test_models_and_components_disable_and_ignore_product_filters(self):
        expected = {
            "models": ["Заготовка пола", "Люк, вырез", "Люк, деталь", "Пол, файл"],
            "components": ["Кольцо с проушиной", "Ревизионный люк"],
        }
        for catalog_type, names in expected.items():
            with self.subTest(catalog_type):
                response = self.open(
                    type=catalog_type, group=[self.large.pk], collection=["none", self.catacombs.pk]
                )
                self.assertEqual(self.names(response), names)
                self.assertContains(response, 'name="collection" value="none" disabled')
                self.assertContains(response, f'name="group" value="{self.large.pk}" disabled')
                self.assertEqual(response.context["counts"], {"group": 0, "collection": 0})

    def test_reset_keeps_type(self):
        response = self.open(type="models", q="нет такого")
        self.assertEqual(self.names(response), [])
        self.assertContains(response, "Ничего не найдено")
        self.assertContains(response, f'href="{reverse("library:catalog")}?type=models"')

    def test_htmx_gets_results_with_counters(self):
        response = self.client.get(
            reverse("library:catalog"),
            {"type": "components", "q": "кольцо"},
            headers={"HX-Request": "true"}
        )
        self.assertContains(response, "Кольцо с проушиной")
        self.assertContains(response, "hx-swap-oob")
        self.assertContains(response, 'id="results-summary" class="muted summary" role="status" hx-swap-oob="true">Найдено 1<')
        self.assertNotContains(response, "<html")
        self.assertIn("HX-Request", response["Vary"])


class EmptyCatalogTests(TestCase):
    def test_empty_library_is_not_reported_as_failed_search(self):
        response = self.client.get(reverse("library:catalog"), {"type": "products"})
        self.assertContains(response, "В разделе «Изделия» пока нет ресурсов.")
        self.assertNotContains(response, "Ничего не найдено")
        self.assertContains(response, "data-import-open", count=2)
        self.assertContains(response, "Без коллекции")
