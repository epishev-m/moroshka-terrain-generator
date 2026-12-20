from django.contrib.staticfiles import finders
from django.test import TestCase
from django.urls import reverse

from library.models import Collection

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
        url = reverse("library:admin_collections")
        self.assertContains(response, f'class="module" href="{url}"')
        self.assertContains(response, f'<a href="{url}">')
        self.assertNotContains(response, "Группы")
        self.assertEqual(self.client.get("/admin/groups/").status_code, 404)
        self.assertNotContains(response, "Пользователи")
        self.assertEqual(self.client.get("/admin/users/").status_code, 404)
        self.assertContains(response, "?type=models")

    def test_section_tiles_show_counts(self):
        make_product("Плита")
        make_model("Основа")
        make_component("Люк", cutter=make_model("Вырез люка"))
        home = self.client.get(reverse("library:home"))
        for text in ("Изделий: 1", "Моделей: 4", "Компонентов: 1", "Коллекций: 0"):
            self.assertContains(home, text)
        for text in ("Шаблонов", "Вырезов", "Готовых моделей"):
            self.assertNotContains(home, text)
        self.assertContains(home, 'class="nav"')

    def test_admin_sections_open_and_show_records(self):
        Collection.objects.create(name="Катакомбы")
        expected = {
            "admin_collections": "Катакомбы",
        }
        for name, text in expected.items():
            with self.subTest(name):
                response = self.client.get(reverse(f"library:{name}"))
                self.assertContains(response, text)
                self.assertNotContains(response, "Настройки")
                self.assertContains(response, "?type=models")
                url = reverse(f"library:{name}")
                self.assertContains(response, f'href="{url}" class="on"')
