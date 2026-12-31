"""
app/services/migration.py - 把舊版的 data/ 搬到使用者資料夾
=============================================================
只複製，不刪除舊檔，也不覆蓋新資料夾裡已有的內容。
遇到同名但內容不同的項目，會改名後一起保留。

搬過的項目記在 migrated.json，使用者之後在新版刪掉的專案才不會又跑回來。
"""
import filecmp
import json
import logging
import os
import shutil
import stat

from filelock import FileLock, Timeout

from app.paths import DATA_DIR, LEGACY_DATA_DIR, MIGRATION_RECORD, write_atomic

logger = logging.getLogger(__name__)

_LEGACY_FILES = ("global_settings.json", "cart.json")

# 等另一個程式搬完的秒數上限
LOCK_TIMEOUT = 60


def _is_legacy_item(path: str) -> bool:
    """只搬本程式產生的東西：專案資料夾、全域設定、購物車範本"""
    if os.path.isdir(path):
        return any(os.path.exists(os.path.join(path, f)) for f in ("cart.json", "plan.json"))
    return os.path.basename(path) in _LEGACY_FILES


def _same_content(a: str, b: str) -> bool:
    if os.path.isdir(a) != os.path.isdir(b):
        return False
    if not os.path.isdir(a):
        return filecmp.cmp(a, b, shallow=False)
    names = sorted(os.listdir(a))
    return names == sorted(os.listdir(b)) and all(
        _same_content(os.path.join(a, n), os.path.join(b, n)) for n in names
    )


def _free_name(directory: str, name: str) -> str:
    """name 已被使用時，回傳 name_old、name_old2……中第一個沒人用的"""
    stem, ext = os.path.splitext(name)
    candidate, n = name, 1
    while os.path.exists(os.path.join(directory, candidate)):
        candidate = f"{stem}_old{'' if n == 1 else n}{ext}"
        n += 1
    return candidate


def _copy(source: str, target: str) -> None:
    """只複製內容，不複製權限。舊資料是唯讀時，搬過去的專案才能修改。"""
    if not os.path.isdir(source):
        shutil.copyfile(source, target)
        return
    os.makedirs(target)
    for name in os.listdir(source):
        _copy(os.path.join(source, name), os.path.join(target, name))


def _remove(path: str) -> None:
    """刪除上次中斷留下的暫存，唯讀的也要能刪。"""
    if not os.path.isdir(path):
        if os.path.exists(path):
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            os.remove(path)
        return
    os.chmod(path, stat.S_IRWXU)
    for name in os.listdir(path):
        _remove(os.path.join(path, name))
    os.rmdir(path)


def _read_record(record_path: str) -> dict:
    try:
        with open(record_path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        # 不知道搬過哪些就重新比對，內容相同的會略過，不同的會改名保留
        logger.warning(f"讀取搬移紀錄失敗，重新比對: {e}")
        return {}


def migrate_legacy_data(
    legacy_dir: str = LEGACY_DATA_DIR,
    data_dir: str = DATA_DIR,
    record_path: str = MIGRATION_RECORD,
) -> str | None:
    """
    把 legacy_dir 裡還沒搬過的項目複製到 data_dir。

    單一項目失敗時繼續搬其他項目，下次啟動會再試。
    同時啟動兩個程式時，後啟動的會等先啟動的搬完。

    Returns:
        給使用者看的失敗說明，全部成功時是 None
    """
    if not os.path.isdir(legacy_dir) or os.path.realpath(legacy_dir) == os.path.realpath(data_dir):
        return None

    try:
        os.makedirs(data_dir, exist_ok=True)
        with FileLock(f"{record_path}.lock", timeout=LOCK_TIMEOUT):
            failed = _migrate(legacy_dir, data_dir, record_path)
    except (OSError, Timeout) as e:
        logger.error(f"無法搬移 {legacy_dir}: {e}")
        return f"舊版的資料還沒搬過來，仍保留在 {legacy_dir}。重新啟動程式會再試一次。"
    if failed:
        return (
            f"有 {len(failed)} 個舊版的項目搬移失敗（{'、'.join(failed)}），"
            f"仍保留在 {legacy_dir}。重新啟動程式會再試一次。"
        )
    return None


def _migrate(legacy_dir: str, data_dir: str, record_path: str) -> list[str]:
    """搬移並回傳失敗的項目名稱。呼叫前必須先取得鎖。"""
    record = _read_record(record_path)
    done = record.setdefault(os.path.realpath(legacy_dir), [])
    # 暫存位置在 data_dir 外面，複製到一半時不會被當成專案
    temp = os.path.join(os.path.dirname(record_path), "migrating.tmp")
    moved, failed = 0, []

    for name in sorted(os.listdir(legacy_dir)):
        source = os.path.join(legacy_dir, name)
        if name in done or not _is_legacy_item(source):
            continue
        try:
            target = os.path.join(data_dir, name)
            if not (os.path.exists(target) and _same_content(source, target)):
                _remove(temp)
                _copy(source, temp)
                os.rename(temp, os.path.join(data_dir, _free_name(data_dir, name)))
            done.append(name)
            moved += 1
            write_atomic(record_path, json.dumps(record, ensure_ascii=False).encode("utf-8"))
        except OSError as e:
            logger.error(f"搬移 {source} 失敗: {e}")
            failed.append(name)

    if moved:
        logger.info(f"已把 {moved} 個舊項目複製到 {data_dir}")
    return failed
