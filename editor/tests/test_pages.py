import json
import re

from django.test import TestCase
from django.urls import reverse

from editor import services
from editor.models import Flow
from library import services as library
from library.tests.test_models import make_component, make_model
from library.models import Collection, Component, Product, StlModel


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
        self.assertContains(page, "<h2>Мастерская</h2>")
        self.assertContains(page, 'title="Редактор" class="on"')


class FlowListTests(TestCase):
    def test_empty_list_explains_how_to_create_first_flow(self):
        page = self.client.get(reverse("editor:flows"))
        self.assertContains(page, "Схем пока нет.")
        self.assertContains(page, "Создать схему")

    def test_list_shows_name_and_thumbnail_of_each_flow(self):
        floor = services.create_flow("Каменный пол")
        wall = services.create_flow("Стена <1>")
        page = self.client.get(reverse("editor:flows"))
        self.assertNotContains(page, "Схем пока нет.")
        self.assertNotContains(page, "Переименовать")
        self.assertNotContains(page, "Удалить")
        self.assertContains(page, "<b>Каменный пол</b>")
        self.assertContains(page, "<b>Стена &lt;1&gt;</b>")
        self.assertContains(page, 'class="art"', count=2)
        self.assertContains(page, "<h1>Мастерская</h1>")
        self.assertContains(page, '<span class="chip">Нод: 1</span>', count=2)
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

    def test_flow_is_renamed_from_its_page(self):
        flow = services.create_flow("Пол")
        url = reverse("editor:flow_rename", args=[flow.pk])
        page = reverse("editor:flow", args=[flow.pk])
        self.assertContains(self.client.get(page), f'action="{url}" data-autosave')
        self.assertNotContains(self.client.get(page), "rename-dialog")
        self.assertEqual(self.client.post(url, {"name": "Стена"}, headers={"X-Autosave": "1"}).status_code, 204)
        flow.refresh_from_db()
        self.assertEqual(flow.name, "Стена")

    def test_invalid_rename_keeps_name_and_shows_error(self):
        flow = services.create_flow("Пол")
        page = self.client.post(reverse("editor:flow_rename", args=[flow.pk]), {"name": "я" * 201})
        self.assertContains(page, "Название длиннее 200 символов.", status_code=422)
        flow.refresh_from_db()
        self.assertEqual(flow.name, "Пол")

    def test_delete_asks_for_confirmation_and_removes_flow(self):
        flow = services.create_flow("Пол")
        url = reverse("editor:flow_delete", args=[flow.pk])
        page = self.client.get(reverse("editor:flow", args=[flow.pk]))
        self.assertContains(page, "Удалить схему «Пол»?")
        self.assertContains(page, 'data-dialog="delete-dialog"')
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertTrue(Flow.objects.exists())
        self.assertRedirects(self.client.post(url), reverse("editor:flows"))
        self.assertFalse(Flow.objects.exists())

    def test_search_filters_flows_by_name(self):
        services.create_flow("Каменный пол")
        services.create_flow("Стена")
        page = self.client.get(reverse("editor:flows"), {"q": "  КАМЕННЫЙ "})
        self.assertContains(page, "<b>Каменный пол</b>")
        self.assertNotContains(page, "<b>Стена</b>")
        self.assertContains(page, "Найдено 1")
        self.assertContains(page, 'value="КАМЕННЫЙ"')

    def test_search_without_matches_says_so(self):
        services.create_flow("Пол")
        page = self.client.get(reverse("editor:flows"), {"q": "стена"}, headers={"HX-Request": "true"})
        self.assertContains(page, "По этому запросу ничего не найдено.")
        self.assertContains(page, 'hx-swap-oob="true">Ничего не найдено')
        self.assertNotContains(page, "<h1>")

    def test_missing_flow_gives_404(self):
        for name in ("flow_rename", "flow_delete"):
            with self.subTest(name):
                response = self.client.post(reverse(f"editor:{name}", args=[404]), {"name": "Пол"})
                self.assertEqual(response.status_code, 404)
        self.assertEqual(self.client.get(reverse("editor:flow", args=[404])).status_code, 404)


class AutosaveTests(TestCase):
    def setUp(self):
        self.flow = services.create_flow("Пол")
        self.url = reverse("editor:flow_graph", args=[self.flow.pk])
        self.start = self.flow.graph["nodes"][0]

    def send(self, graph, url=None):
        return self.client.post(url or self.url, json.dumps(graph), content_type="application/json")

    def result(self, source):
        return {"id": "r", "type": "result", "x": 300, "y": 40, "input": source, "params": {}}

    def test_valid_graph_is_saved_and_restored_on_reopen(self):
        start = self.start | {"x": 55, "params": {"name": "Варианты <1>"}}
        sent = {"view": {"x": 120, "y": -35.5, "scale": 0.75}, "nodes": [start, self.result(start["id"])]}
        self.assertEqual(self.send(sent).status_code, 200)
        page = self.client.get(reverse("editor:flow", args=[self.flow.pk]))
        self.assertEqual(json.loads(parse_graph(page)), sent)
        self.assertContains(page, f'data-save-url="{self.url}"')

    def test_collapsed_state_and_block_visibility_survive_reopen(self):
        folded = self.result(self.start["id"]) | {"collapsed": True, "hidden": ["rot"], "open": ["pos"]}
        sent = {"view": None, "nodes": [self.start, folded]}
        self.assertEqual(self.send(sent).status_code, 200)
        page = self.client.get(reverse("editor:flow", args=[self.flow.pk]))
        self.assertEqual(json.loads(parse_graph(page))["nodes"][1], folded)

    def test_canvas_page_offers_undo_and_redo(self):
        page = self.client.get(reverse("editor:flow", args=[self.flow.pk]))
        self.assertContains(page, 'id="undo"')
        self.assertContains(page, 'id="redo"')
        self.assertContains(page, "Отменить")
        self.assertContains(page, "Повторить")

    def test_invalid_graph_is_refused_with_reason(self):
        before = self.flow.graph
        loop = {"view": None, "nodes": [self.start, self.result("r")]}
        response = self.send(loop)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"error": "Связи образуют цикл."})
        broken = self.client.post(self.url, "{", content_type="application/json")
        self.assertEqual(broken.status_code, 400)
        self.flow.refresh_from_db()
        self.assertEqual(self.flow.graph, before)

    def test_autosave_publishes_nothing_to_catalog(self):
        self.send({"view": None, "nodes": [self.start, self.result(self.start["id"])]})
        for model in (StlModel, Component, Product, Collection):
            self.assertFalse(model.objects.exists())

    def test_autosave_needs_post_and_existing_flow(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        missing = self.send(self.flow.graph, reverse("editor:flow_graph", args=[404]))
        self.assertEqual(missing.status_code, 404)


def parse_graph(page):
    return re.search(r'<script id="flow-graph" type="application/json">(.*?)</script>', page.content.decode(), re.S).group(1)


class ModelNodePageTests(TestCase):
    def setUp(self):
        self.flow = services.create_flow("Пол")
        self.start = self.flow.graph["nodes"][0]
        self.page_url = reverse("editor:flow", args=[self.flow.pk])

    def save(self, *model_ids):
        nodes = [self.start]
        for model_id in model_ids:
            params = {"model_id": model_id, "position": [5, 0, -1.5], "rotation": [0, 90, 0]}
            nodes.append({"id": f"m{len(nodes)}", "type": "model", "x": 0, "y": 0, "input": nodes[-1]["id"], "params": params})
        graph = {"view": None, "nodes": nodes}
        url = reverse("editor:flow_graph", args=[self.flow.pk])
        self.assertEqual(self.client.post(url, json.dumps(graph), content_type="application/json").status_code, 200)
        return graph

    def catalog(self):
        page = self.client.get(self.page_url).content.decode()
        return json.loads(re.search(r'<script id="flow-catalog" type="application/json">(.*?)</script>', page, re.S).group(1))

    def test_model_choice_and_placement_are_restored_on_reopen(self):
        plate = make_model("Плита")
        sent = self.save(plate.pk, None)
        self.assertEqual(json.loads(parse_graph(self.client.get(self.page_url))), sent)
        self.assertEqual(self.catalog(), {"models": {str(plate.pk): {"name": "Плита", "url": plate.viewer_url}}, "components": {}})

    def test_flow_with_deleted_model_still_opens_with_its_graph(self):
        plate = make_model("Плита")
        sent = self.save(plate.pk)
        library.delete_model(plate.pk)
        self.assertEqual(json.loads(parse_graph(self.client.get(self.page_url))), sent)
        self.assertEqual(self.catalog(), {"models": {}, "components": {}})

    def test_step_view_opens_without_comparison_controls(self):
        page = self.client.get(self.page_url)
        self.assertContains(page, 'id="step-dialog"')
        self.assertNotContains(page, 'data-mode="before"')
        self.assertNotContains(page, 'data-mode="after"')

    def test_canvas_page_offers_catalog_search_for_models(self):
        make_model("Плита бетонная")
        make_model("Стена")
        picker = reverse("library:model_picker")
        self.assertContains(self.client.get(self.page_url), f'hx-get="{picker}"')
        found = self.client.get(picker, {"q": "плита"})
        self.assertContains(found, 'data-model-name="Плита бетонная"')
        self.assertNotContains(found, "Стена")

    def test_invalid_model_params_are_refused_by_autosave(self):
        node = {"id": "m", "type": "model", "x": 0, "y": 0, "input": None, "params": {"model_id": None, "position": [0, 0], "rotation": [0, 0, 0]}}
        url = reverse("editor:flow_graph", args=[self.flow.pk])
        response = self.client.post(url, json.dumps({"view": None, "nodes": [self.start, node]}), content_type="application/json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("Положение", response.json()["error"])


class ComponentNodePageTests(TestCase):
    def setUp(self):
        self.flow = services.create_flow("Пол")
        self.start = self.flow.graph["nodes"][0]
        self.page_url = reverse("editor:flow", args=[self.flow.pk])
        self.instance_url = reverse("editor:instance")

    def test_instance_params_are_restored_on_reopen_with_their_catalog_resources(self):
        opening = make_model("Проём")
        hatch = make_component("Люк", cutter=opening)
        params = {"component_id": hatch.pk, "cut": "none", "cut_model_id": None, "position": [5, 0, -1.5], "rotation": [0, 90, 0]}
        node = {"id": "c", "type": "component", "x": 0, "y": 0, "input": self.start["id"], "params": params}
        sent = {"view": None, "nodes": [self.start, node]}
        url = reverse("editor:flow_graph", args=[self.flow.pk])
        self.assertEqual(self.client.post(url, json.dumps(sent), content_type="application/json").status_code, 200)
        page = self.client.get(self.page_url)
        self.assertEqual(json.loads(parse_graph(page)), sent)
        catalog = json.loads(re.search(r'<script id="flow-catalog" type="application/json">(.*?)</script>', page.content.decode(), re.S).group(1))
        self.assertEqual(
            catalog["components"],
            {str(hatch.pk): {"name": "Люк", "url": hatch.get_absolute_url(), "base": hatch.model_id, "cutter": opening.pk}},
        )
        self.assertEqual(set(catalog["models"]), {str(hatch.model_id), str(opening.pk)})

    def test_component_choice_searches_by_name_and_allows_components_without_base(self):
        hatch = make_component("Люк")
        empty = Component.objects.create(name="Заготовка люка")
        only_cutout = Component.objects.create(name="Люк без детали", cutter=make_model("Проём"))
        make_component("Решётка")
        picker = reverse("editor:component_picker")
        self.assertContains(self.client.get(self.page_url), f'hx-get="{picker}"')
        found = self.client.get(picker, {"q": "люк"}).content.decode()
        self.assertNotIn("Решётка", found)
        self.assertRegex(found, rf'data-pick-component="{hatch.pk}">')
        for bare in (empty, only_cutout):
            self.assertRegex(found, rf'data-pick-component="{bare.pk}">')
        self.assertEqual(found.count("Нет основы"), 2)
        self.assertContains(self.client.get(picker), "Решётка")
        self.assertContains(self.client.get(picker, {"q": "нет такого"}), "не подходит ни один компонент")

    def test_chosen_instance_is_described_for_preview(self):
        circle = make_model("Круг")
        hatch = make_component("Люк")
        response = self.client.get(self.instance_url, {"component_id": hatch.pk, "cut": "model", "cut_model_id": circle.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.json()["models"]), {str(hatch.model_id), str(circle.pk)})
        self.assertEqual(response.json()["components"][str(hatch.pk)]["base"], hatch.model_id)

    def test_base_as_cutout_is_refused_with_advice(self):
        hatch = make_component("Люк")
        response = self.client.get(self.instance_url, {"component_id": hatch.pk, "cut": "model", "cut_model_id": hatch.model_id})
        self.assertEqual(response.status_code, 400)
        self.assertIn("Смените или отключите вырез", response.json()["error"])

    def test_component_without_base_and_malformed_choice_are_refused(self):
        bare = Component.objects.create(name="Заготовка люка")
        refused = self.client.get(self.instance_url, {"component_id": bare.pk, "cut": "component"})
        self.assertEqual(refused.status_code, 200)
        for query in ({"component_id": "abc", "cut": "none"}, {"cut": "none"}, {"component_id": bare.pk}):
            with self.subTest(query):
                self.assertEqual(self.client.get(self.instance_url, query).status_code, 400)
