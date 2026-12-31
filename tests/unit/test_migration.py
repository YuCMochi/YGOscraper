"""
tests/unit/test_migration.py - 舊版 data/ 搬到使用者資料夾
"""
import json
import shutil

import pytest

from app.services import migration, storage
from app.services.migration import migrate_legacy_data


@pytest.fixture
def dirs(tmp_dir, monkeypatch):
    legacy, new = tmp_dir / "old" / "data", tmp_dir / "home" / "data"
    monkeypatch.setattr(storage, "DATA_DIR", str(new))
    monkeypatch.setattr(storage, "GLOBAL_SETTINGS_PATH", str(new / "global_settings.json"))
    monkeypatch.setattr(storage, "TRASH_DIR", str(tmp_dir / "home" / "trash"))
    write_project(legacy, "20260101_120000", "青眼白龍")
    (legacy / "global_settings.json").write_text('{"default_shipping_cost": 45}')
    return legacy, new, tmp_dir / "home" / "migrated.json"


def write_project(directory, name, card):
    (directory / name).mkdir(parents=True)
    cart = {"shopping_cart": [{"card_name_zh": card, "required_amount": 3}]}
    (directory / name / "cart.json").write_text(json.dumps(cart), encoding="utf-8")
    (directory / name / "plan.json").write_text('{"summary": {"grand_total": 500}}')


def migrate(dirs):
    return migrate_legacy_data(str(dirs[0]), str(dirs[1]), str(dirs[2]))


def names(project_id):
    return [item["card_name_zh"] for item in storage.get_cart(project_id)["shopping_cart"]]


def test_old_projects_and_settings_open_in_new_location(dirs):
    migrate(dirs)

    assert [p["id"] for p in storage.list_projects()] == ["20260101_120000"]
    assert storage.get_cart("20260101_120000")["shopping_cart"][0]["required_amount"] == 3
    assert storage.get_plan("20260101_120000")["summary"]["grand_total"] == 500
    assert storage.get_global_settings()["default_shipping_cost"] == 45
    assert (dirs[0] / "20260101_120000" / "cart.json").exists()  # 舊檔案保留


def test_same_name_keeps_both_versions(dirs):
    write_project(dirs[1], "20260101_120000", "黑魔導")
    storage.save_global_settings({"default_shipping_cost": 80})

    migrate(dirs)

    assert names("20260101_120000") == ["黑魔導"]
    assert names("20260101_120000_old") == ["青眼白龍"]
    assert storage.get_global_settings()["default_shipping_cost"] == 80


def test_deleted_or_edited_projects_are_not_restored(dirs):
    write_project(dirs[0], "20260102_120000", "黑魔導")
    migrate(dirs)
    storage.delete_project("20260101_120000")
    storage.save_cart("20260102_120000", {"shopping_cart": []})

    assert migrate(dirs) == []
    assert [p["id"] for p in storage.list_projects()] == ["20260102_120000"]
    assert names("20260102_120000") == []


def test_failed_copy_leaves_no_partial_project_and_is_retried(dirs, monkeypatch):
    def fail_halfway(source, target):
        shutil.copytree(source, target, ignore=shutil.ignore_patterns("cart.json"))
        raise OSError("disk full")

    # 換掉 migration 看到的 shutil，fail_halfway 裡用的仍是真正的 copytree
    fake_shutil = type("S", (), {**vars(shutil), "copytree": staticmethod(fail_halfway)})
    with monkeypatch.context() as m:
        m.setattr(migration, "shutil", fake_shutil)
        migrate(dirs)
    assert storage.list_projects() == []

    migrate(dirs)
    assert names("20260101_120000") == ["青眼白龍"]


def test_unreadable_record_does_not_duplicate_projects(dirs):
    migrate(dirs)
    dirs[2].write_text("{broken")
    migrate(dirs)
    assert [p["id"] for p in storage.list_projects()] == ["20260101_120000"]


def test_unrelated_files_stay_put(dirs):
    (dirs[0] / "photos").mkdir()
    (dirs[0] / "photos" / "a.jpg").write_text("x")
    migrate(dirs)
    assert not (dirs[1] / "photos").exists()
