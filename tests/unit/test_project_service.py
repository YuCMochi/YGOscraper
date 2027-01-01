"""
tests/unit/test_project_service.py - 建立專案
"""
import datetime
import json
import os
from types import SimpleNamespace

from app.services.project_service import ProjectService


def test_projects_created_in_the_same_second_are_separate(tmp_dir, monkeypatch):
    noon = datetime.datetime(2026, 1, 1, 12, 0, 0)
    clock = SimpleNamespace(datetime=SimpleNamespace(now=lambda: noon))
    monkeypatch.setattr("app.services.project_service.datetime", clock)
    service = ProjectService(str(tmp_dir))

    first = service.create_project()
    with open(os.path.join(first, "cart.json"), "w") as f:
        json.dump({"shopping_cart": [{"card_name_zh": "x"}]}, f)
    others = [service.create_project() for _ in range(2)]

    assert len({first, *others}) == 3
    with open(os.path.join(first, "cart.json")) as f:
        assert len(json.load(f)["shopping_cart"]) == 1
