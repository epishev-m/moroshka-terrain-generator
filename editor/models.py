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

    @property
    def node_count(self):
        return len(self.graph.get("nodes", []))


class NodeState(models.Model):
    """Состояние расчёта ноды. Хранится отдельно от графа: автосохранение его не трогает."""

    RUNNING = "running"
    DONE = "done"
    ERROR = "error"
    BLOCKED = "blocked"
    INTERRUPTED = "interrupted"
    STATES = [
        (RUNNING, "расчёт"),
        (DONE, "рассчитано"),
        (ERROR, "ошибка"),
        (BLOCKED, "ошибка входа"),
        (INTERRUPTED, "расчёт прерван"),
    ]

    flow = models.ForeignKey(Flow, on_delete=models.CASCADE, related_name="node_states")
    node_id = models.CharField("нода", max_length=64)
    state = models.CharField("состояние", max_length=16, choices=STATES)
    # Ключ кэша, для которого записано состояние. Нода устарела, если текущий ключ другой.
    key = models.CharField("ключ кэша", max_length=64)
    # Ключ файла с рабочей копией после ноды. Пусто: копия пуста или расчёта не было.
    output = models.CharField("результат", max_length=64, blank=True, db_index=True)
    error = models.TextField("ошибка", blank=True)
    report = models.JSONField("результаты проверки", default=dict)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["flow", "node_id"], name="editor_node_state_unique")]
        verbose_name = "состояние ноды"
        verbose_name_plural = "состояния нод"
