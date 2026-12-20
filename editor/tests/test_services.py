from django.test import TestCase

from editor import services
from editor.models import Flow
from library.services import LibraryError


class FlowTests(TestCase):
    def test_flow_is_created_by_name(self):
        flow = services.create_flow("  Каменный   пол ")
        self.assertEqual(flow.name, "Каменный пол")
        self.assertEqual(list(Flow.objects.all()), [flow])

    def test_name_follows_library_rules(self):
        flow = services.create_flow("Пол")
        for name in ("   ", "я" * 201):
            with self.subTest(name=name[:3]):
                with self.assertRaises(LibraryError):
                    services.create_flow(name)
                with self.assertRaises(LibraryError):
                    services.rename_flow(flow.pk, name)
        self.assertEqual([f.name for f in Flow.objects.all()], ["Пол"])

    def test_flow_is_renamed(self):
        flow = services.create_flow("Пол")
        services.rename_flow(flow.pk, " Стена ")
        flow.refresh_from_db()
        self.assertEqual(flow.name, "Стена")

    def test_flow_is_deleted(self):
        flow = services.create_flow("Пол")
        other = services.create_flow("Стена")
        services.delete_flow(flow.pk)
        self.assertEqual(list(Flow.objects.all()), [other])

    def test_missing_flow_is_reported(self):
        with self.assertRaises(Flow.DoesNotExist):
            services.rename_flow(404, "Пол")
        with self.assertRaises(Flow.DoesNotExist):
            services.delete_flow(404)
