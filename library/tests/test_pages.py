from django.test import TestCase
from django.urls import reverse

from library.models import Collection, Resource, Tag, TagGroup, TechnicalGroup

from .test_models import make_resource


class NavigationTests(TestCase):
    def test_home_links_to_library_and_admin(self):
        response = self.client.get(reverse("library:home"))
        self.assertContains(response, reverse("library:catalog"))
        self.assertContains(response, reverse("library:assets"))
        self.assertContains(response, reverse("library:admin_groups"))
        self.assertContains(response, "В планах")

    def test_admin_sections_open_and_show_records(self):
        group = TechnicalGroup.objects.create(name="Стандарт")
        Collection.objects.create(name="Катакомбы", technical_group=group)
        Tag.objects.create(name="Металл", group=TagGroup.objects.create(name="Материал"))
        expected = {
            "admin_collections": "Катакомбы",
            "admin_groups": "Стандарт",
            "admin_tags": "Металл",
            "admin_users": "появится позже",
        }
        for name, text in expected.items():
            with self.subTest(name):
                response = self.client.get(reverse(f"library:{name}"))
                self.assertContains(response, text)
                self.assertContains(response, "Администрирование")


class AssetTabsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        group = TechnicalGroup.objects.create(name="Стандарт")
        make_resource(name="Каменная кладка", technical_group=group, is_template=True)
        make_resource(name="Ревизионный люк", kind=Resource.Kind.ELEMENT)

    def open(self, tab):
        return self.client.get(reverse("library:assets"), {"type": tab})

    def test_tabs_split_resources_by_kind(self):
        everything = self.open("all")
        self.assertContains(everything, "Каменная кладка")
        self.assertContains(everything, "Ревизионный люк")
        self.assertContains(everything, "Шаблон")

        tiles = self.open("templates")
        self.assertContains(tiles, "Каменная кладка")
        self.assertNotContains(tiles, "Ревизионный люк")

        elements = self.open("elements")
        self.assertContains(elements, "Ревизионный люк")
        self.assertNotContains(elements, "Каменная кладка")

    def test_unknown_tab_falls_back_to_all(self):
        self.assertContains(self.open("nonsense"), "Ревизионный люк")

    def test_effects_tab_is_a_placeholder(self):
        """Сценарий приёмки: заглушка без карточек, поиска, фильтров и импорта."""
        response = self.open("effects")
        self.assertContains(response, "Эффекты появятся вместе с редактором.")
        self.assertNotContains(response, 'class="card"')
        self.assertNotContains(response, "<input")
        self.assertNotContains(response, "<form")
        self.assertNotContains(response, "Импорт")
