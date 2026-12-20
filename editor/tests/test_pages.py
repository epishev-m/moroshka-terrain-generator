from django.test import TestCase
from django.urls import reverse

from editor import services
from editor.models import Flow


class SectionTests(TestCase):
    def test_navigation_leads_to_editor(self):
        url = reverse("editor:home")
        home = self.client.get(reverse("library:home"))
        self.assertContains(home, f'<a href="{url}" title="Редактор">')
        self.assertContains(home, f'class="module" href="{url}"')
        self.assertNotContains(home, "Конструктор")

    def test_section_lists_generation_tool(self):
        page = self.client.get(reverse("editor:home"))
        self.assertContains(page, "<h1>Редактор</h1>")
        self.assertContains(page, f'class="module" href="{reverse("editor:flows")}"')
        self.assertContains(page, "<h2>Генерация</h2>")
        self.assertContains(page, 'title="Редактор" class="on"')


class FlowListTests(TestCase):
    def test_empty_list_explains_how_to_create_first_flow(self):
        page = self.client.get(reverse("editor:flows"))
        self.assertContains(page, "Флоу пока нет.")
        self.assertContains(page, "Создать флоу")

    def test_list_shows_name_and_thumbnail_of_each_flow(self):
        floor = services.create_flow("Каменный пол")
        wall = services.create_flow("Стена <1>")
        page = self.client.get(reverse("editor:flows"))
        self.assertNotContains(page, "Флоу пока нет.")
        self.assertContains(page, "<b>Каменный пол</b>")
        self.assertContains(page, "<b>Стена &lt;1&gt;</b>")
        self.assertContains(page, 'class="art"', count=2)
        for flow in (floor, wall):
            self.assertContains(page, f'href="{reverse("editor:flow", args=[flow.pk])}"')

    def test_created_flow_opens_canvas_page(self):
        created = self.client.post(reverse("editor:flows"), {"name": " Каменный пол "})
        flow = Flow.objects.get()
        self.assertEqual(flow.name, "Каменный пол")
        self.assertRedirects(created, reverse("editor:flow", args=[flow.pk]))
        canvas = self.client.get(created.url)
        self.assertContains(canvas, "Каменный пол")
        self.assertContains(canvas, 'id="board"')
        self.assertContains(canvas, f'href="{reverse("editor:flows")}"')

    def test_invalid_name_reopens_create_form_with_error(self):
        page = self.client.post(reverse("editor:flows"), {"name": "  "})
        self.assertContains(page, "Укажите название.")
        self.assertContains(page, 'id="create-dialog" class="window small" aria-labelledby="create-title" data-open')
        self.assertFalse(Flow.objects.exists())

    def test_flow_is_renamed_from_list(self):
        flow = services.create_flow("Пол")
        url = reverse("editor:flow_rename", args=[flow.pk])
        self.assertContains(self.client.get(reverse("editor:flows")), f'action="{url}"')
        self.assertRedirects(self.client.post(url, {"name": "Стена"}), reverse("editor:flows"))
        flow.refresh_from_db()
        self.assertEqual(flow.name, "Стена")

    def test_invalid_rename_keeps_name_and_shows_error(self):
        flow = services.create_flow("Пол")
        page = self.client.post(reverse("editor:flow_rename", args=[flow.pk]), {"name": "я" * 201})
        self.assertContains(page, "Название длиннее 200 символов.")
        self.assertContains(page, f'id="rename-{flow.pk}-dialog" class="window small" aria-labelledby="rename-{flow.pk}-title" data-open')
        flow.refresh_from_db()
        self.assertEqual(flow.name, "Пол")

    def test_delete_asks_for_confirmation_and_removes_flow(self):
        flow = services.create_flow("Пол")
        url = reverse("editor:flow_delete", args=[flow.pk])
        page = self.client.get(reverse("editor:flows"))
        self.assertContains(page, "Удалить флоу «Пол»?")
        self.assertContains(page, f'data-dialog="delete-{flow.pk}-dialog"')
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertTrue(Flow.objects.exists())
        self.assertRedirects(self.client.post(url), reverse("editor:flows"))
        self.assertFalse(Flow.objects.exists())

    def test_missing_flow_gives_404(self):
        for name in ("flow_rename", "flow_delete"):
            with self.subTest(name):
                response = self.client.post(reverse(f"editor:{name}", args=[404]), {"name": "Пол"})
                self.assertEqual(response.status_code, 404)
        self.assertEqual(self.client.get(reverse("editor:flow", args=[404])).status_code, 404)
