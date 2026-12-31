"""
tests/unit/test_migration.py - 舊版 data/ 搬到使用者資料夾
"""
import json
import os
import subprocess
import sys
from pathlib import Path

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

    assert migrate(dirs) is None
    assert [p["id"] for p in storage.list_projects()] == ["20260102_120000"]
    assert names("20260102_120000") == []


def test_failed_copy_leaves_no_partial_project_and_is_retried(dirs, monkeypatch):
    real_copy = migration.shutil.copyfile

    def disk_full_on_plan(source, target):
        if source.endswith("plan.json"):
            raise OSError("disk full")
        real_copy(source, target)

    with monkeypatch.context() as m:
        m.setattr(migration.shutil, "copyfile", disk_full_on_plan)
        error = migrate(dirs)
    assert "20260101_120000" in error and str(dirs[0]) in error
    assert storage.list_projects() == []

    assert migrate(dirs) is None
    assert names("20260101_120000") == ["青眼白龍"]


def test_read_only_legacy_data_is_writable_after_migration(dirs):
    """直接檢查權限，用 root 執行測試時也有效（root 會略過唯讀）"""
    leftover = dirs[2].parent / "migrating.tmp"
    write_project(dirs[2].parent, "migrating.tmp", "上次中斷的暫存")
    for root in (dirs[0], leftover):
        for path in [*root.rglob("*"), root]:
            path.chmod(0o555 if path.is_dir() else 0o444)
    try:
        assert migrate(dirs) is None
        copied = [dirs[1], *dirs[1].rglob("*")]
        assert len(copied) == 5
        assert [p for p in copied if not p.stat().st_mode & 0o200] == []
        assert names("20260101_120000") == ["青眼白龍"]
        storage.save_cart("20260101_120000", {"shopping_cart": []})
        assert not leftover.exists()
    finally:
        for path in [dirs[0], *dirs[0].rglob("*")]:
            path.chmod(0o755)


def test_two_programs_starting_together_migrate_everything_once(dirs):
    for i in range(30):
        write_project(dirs[0], f"20260102_1200{i:02d}", f"卡 {i}")
    code = (
        "import sys; from app.services.migration import migrate_legacy_data as m;"
        "print('ready', flush=True); sys.stdin.readline(); assert m(*sys.argv[1:]) is None"
    )
    programs = [
        subprocess.Popen(
            [sys.executable, "-c", code, *map(str, dirs)],
            cwd=Path(__file__).parents[2], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        )
        for _ in range(3)
    ]
    for p in programs:
        p.stdout.readline()
    for p in programs:  # 全部準備好才一起開始
        p.stdin.write(b"go\n")
        p.stdin.flush()
    for p in programs:
        p.communicate(timeout=60)
    assert [p.returncode for p in programs] == [0, 0, 0]

    def contents(root):
        return {
            os.path.relpath(p, root): p.read_bytes() for p in root.rglob("*") if p.is_file()
        }

    assert contents(dirs[1]) == contents(dirs[0])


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
