from django.contrib.staticfiles import finders
from django.test import TestCase
from django.urls import reverse

from library.models import Collection, TechnicalGroup

from .test_models import make_model, make_component, make_product


class NavigationTests(TestCase):
    def test_home_links_to_catalog(self):
        response = self.client.get(reverse("library:home"))
        self.assertContains(response, reverse("library:catalog"))
        self.assertNotContains(response, "Настройки")
        self.assertEqual(self.client.get("/admin/").status_code, 404)
        self.assertContains(response, "<li>В разработке</li>")

    def test_tab_icon_is_served(self):
        page = self.client.get(reverse("library:home"))
        self.assertContains(page, '<link rel="icon" type="image/svg+xml" href="/static/library/favicon.svg">')
        self.assertIsNotNone(finders.find("library/favicon.svg"))

    def test_catalog_home_lists_sections_and_menu_shows_them(self):
        response = self.client.get(reverse("library:catalog"))
        for name in ("admin_groups", "admin_collections"):
            self.assertContains(response, f'class="module" href="{reverse(f"library:{name}")}"')
        self.assertContains(response, f'<a href="{reverse("library:admin_groups")}">')
        self.assertNotContains(response, "Пользователи")
        self.assertEqual(self.client.get("/admin/users/").status_code, 404)
        self.assertContains(response, "?type=models")

    def test_section_tiles_show_counts(self):
        group = TechnicalGroup.objects.create(name="Стандарт")
        make_product("Плита")
        make_model("Основа")
        make_component("Люк", cutter=make_model("Вырез люка"))
        home = self.client.get(reverse("library:home"))
        for text in ("Изделий: 1", "Моделей: 4", "Компонентов: 1", "Групп: 1", "Коллекций: 0"):
            self.assertContains(home, text)
        for text in ("Шаблонов", "Вырезов", "Готовых моделей"):
            self.assertNotContains(home, text)
        self.assertContains(home, 'class="nav"')

    def test_admin_sections_open_and_show_records(self):
        group = TechnicalGroup.objects.create(name="Стандарт")
        Collection.objects.create(name="Катакомбы", technical_group=group)
        expected = {
            "admin_collections": "Катакомбы",
            "admin_groups": "Стандарт",
        }
        for name, text in expected.items():
            with self.subTest(name):
                response = self.client.get(reverse(f"library:{name}"))
                self.assertContains(response, text)
                self.assertNotContains(response, "Настройки")
                self.assertContains(response, "?type=models")
                url = reverse(f"library:{name}")
                self.assertContains(response, f'href="{url}" class="on"')
