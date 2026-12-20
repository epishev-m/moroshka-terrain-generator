from django.db import models
from django.urls import reverse

from library.models import NamedModel


class Flow(NamedModel):
    graph = models.JSONField("граф", default=dict)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-id"]
        verbose_name = "флоу"
        verbose_name_plural = "флоу"

    def get_absolute_url(self):
        return reverse("editor:flow", args=[self.pk])
