from django.contrib.staticfiles import finders
from django.test import TestCase
from django.urls import reverse

from library.models import Collection, Resource, Tag, TagGroup, TechnicalGroup

from .test_models import make_resource


class NavigationTests(TestCase):
    def test_home_links_to_library_and_admin(self):
        response = self.client.get(reverse("library:home"))
        self.assertContains(response, reverse("library:catalog"))
        self.assertContains(response, reverse("library:admin_home"))
        self.assertContains(response, "<li>В разработке</li>")

    def test_tab_icon_is_served(self):
        page = self.client.get(reverse("library:home"))
        self.assertContains(page, '<link rel="icon" type="image/svg+xml" href="/static/library/favicon.svg">')
        self.assertIsNotNone(finders.find("library/favicon.svg"))

    def test_admin_home_lists_sections_and_menu_shows_them(self):
        response = self.client.get(reverse("library:admin_home"))
        for name in ("admin_groups", "admin_collections", "admin_tags", "admin_users"):
            self.assertContains(response, f'class="module" href="{reverse(f"library:{name}")}"')
        self.assertContains(response, f'<a href="{reverse("library:admin_groups")}">')
        self.assertNotContains(response, "?type=models")
        catalog = self.client.get(reverse("library:catalog"))
        self.assertNotContains(catalog, reverse("library:admin_groups"))

    def test_section_tiles_show_counts(self):
        group = TechnicalGroup.objects.create(name="Стандарт")
        make_resource(name="Плита", technical_group=group)
        make_resource(name="Основа", technical_group=group, is_template=True)
        make_resource(name="Люк", kind=Resource.Kind.ELEMENT)
        make_resource(name="Вырез люка", kind=Resource.Kind.CUTTER)
        home = self.client.get(reverse("library:home"))
        for text in ("Готовых моделей: 1", "Шаблонов: 1", "Модулей: 1", "Вырезов: 1", "Групп: 1", "Коллекций: 0"):
            self.assertContains(home, text)
        self.assertContains(home, 'class="nav"')
        self.assertContains(self.client.get(reverse("library:admin_home")), "Групп тегов: 0")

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
                self.assertContains(response, "Настройки")

