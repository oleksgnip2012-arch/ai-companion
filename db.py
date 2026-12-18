"""
db.py — локальное хранилище приложения.

* SQLite  — история чата, лор-память («выдуманная жизнь» ИИ), стикеры, статистика близости.
* JSON    — настройки профиля, API-ключ и кастомизация (settings.json).

Всё лежит в папке данных приложения (на Android — приватная папка приложения,
на ПК — ~/.ai_companion), поэтому переживает перезапуски.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

# ----------------------------------------------------------------------------
# Пути
# ----------------------------------------------------------------------------
# Flet на мобильных платформах кладёт путь к постоянному хранилищу в эту переменную.
DATA_DIR = Path(os.getenv("FLET_APP_STORAGE_DATA") or (Path.home() / ".ai_companion"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

# Папка assets_dir для Flet: всё, что пользователь загружает (аватарки, шрифт,
# стикеры, обои, медиа из чата), копируется сюда, и UI ссылается на файлы
# по относительному пути, например "stickers/abc.png".
ASSETS_DIR = DATA_DIR / "assets"
for _sub in ("avatars", "fonts", "stickers", "wallpapers", "media"):
    (ASSETS_DIR / _sub).mkdir(parents=True, exist_ok=True)

DB_PATH = DATA_DIR / "chat.db"
SETTINGS_PATH = DATA_DIR / "settings.json"

_lock = threading.RLock()

# ----------------------------------------------------------------------------
# Настройки по умолчанию
# ----------------------------------------------------------------------------
DEFAULT_SETTINGS: dict[str, Any] = {
    # --- профиль ---
    "api_key": "",
    "model": "gemini-3.5-flash-lite",   # лёгкая модель: реже «занята», выше лимиты
    "settings_ver": 2,
    "ai_name": "Лика",
    "user_name": "",
    "ai_avatar": "",       # относительный путь внутри assets
    "user_avatar": "",
    "font": "",            # относительный путь к .ttf внутри assets
    "wallpaper": {"type": "gradient", "idx": 0, "src": ""},
    "bubble_style": "decor",   # decor | neon
    # --- личность ---
    "psychotype": "Обычная",
    "flirt": 20,           # 0..100
    "humor": "Средний",    # Сильный / Средний / Нету
    "sass": 30,            # 0..100
    "age": 20,             # 14..30
    "relationship": "Друзья",  # Друзья / Симпатия / Парочка
    "adaptive": True,
    "lore_enabled": True,
    # --- служебное ---
    "disclaimer_accepted": False,
}


def load_settings() -> dict[str, Any]:
    """Читает settings.json и дополняет его значениями по умолчанию."""
    data: dict[str, Any] = {}
    with _lock:
        if SETTINGS_PATH.exists():
            try:
                data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                data = {}
    merged = {**DEFAULT_SETTINGS, **data}
    if not isinstance(merged.get("wallpaper"), dict):
        merged["wallpaper"] = dict(DEFAULT_SETTINGS["wallpaper"])
    # Миграция v2: переводим старую тяжёлую модель по умолчанию на лёгкую.
    if int(data.get("settings_ver", 1)) < 2:
        if data.get("model") in (None, "", "gemini-3.8-flash", "gemini-2.5-flash"):
            merged["model"] = DEFAULT_SETTINGS["model"]
        merged["settings_ver"] = 2
        if data:
            save_settings(merged)
    return merged


def save_settings(settings: dict[str, Any]) -> None:
    """Атомарно сохраняет настройки (через временный файл)."""
    with _lock:
        tmp = SETTINGS_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(SETTINGS_PATH)


# ----------------------------------------------------------------------------
# SQLite
# ----------------------------------------------------------------------------
def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """Создаёт таблицы, если их ещё нет."""
    with _lock, _conn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS messages(
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                role      TEXT NOT NULL,              -- 'user' | 'ai'
                kind      TEXT NOT NULL DEFAULT 'text', -- text | image | video | sticker
                content   TEXT NOT NULL DEFAULT '',
                media     TEXT NOT NULL DEFAULT '',   -- относительный путь в assets
                reaction  TEXT NOT NULL DEFAULT '',
                edited    INTEGER NOT NULL DEFAULT 0,
                ts        REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS lore(
                id   INTEGER PRIMARY KEY AUTOINCREMENT,
                fact TEXT NOT NULL UNIQUE,
                ts   REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS stickers(
                id   INTEGER PRIMARY KEY AUTOINCREMENT,
                path TEXT NOT NULL,
                tag  TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS stats(
                key   TEXT PRIMARY KEY,
                value REAL NOT NULL
            );
            """
        )
        c.execute("INSERT OR IGNORE INTO stats(key,value) VALUES('closeness', 10)")
        c.execute("INSERT OR IGNORE INTO stats(key,value) VALUES('msg_count', 0)")


# ----------------------------------------------------------------------------
# Сообщения
# ----------------------------------------------------------------------------
def add_message(role: str, content: str = "", kind: str = "text", media: str = "") -> dict:
    ts = time.time()
    with _lock, _conn() as c:
        cur = c.execute(
            "INSERT INTO messages(role,kind,content,media,ts) VALUES(?,?,?,?,?)",
            (role, kind, content, media, ts),
        )
        mid = cur.lastrowid
        if role == "user":
            c.execute("UPDATE stats SET value=value+1 WHERE key='msg_count'")
    return get_message(mid)  # type: ignore[arg-type]


def get_message(mid: int) -> dict | None:
    with _lock, _conn() as c:
        row = c.execute("SELECT * FROM messages WHERE id=?", (mid,)).fetchone()
    return dict(row) if row else None


def get_messages(limit: int | None = None) -> list[dict]:
    """Возвращает сообщения в хронологическом порядке (последние `limit`)."""
    with _lock, _conn() as c:
        if limit:
            rows = c.execute(
                "SELECT * FROM (SELECT * FROM messages ORDER BY id DESC LIMIT ?) ORDER BY id ASC",
                (limit,),
            ).fetchall()
        else:
            rows = c.execute("SELECT * FROM messages ORDER BY id ASC").fetchall()
    return [dict(r) for r in rows]


def update_message(mid: int, **fields: Any) -> None:
    allowed = {"content", "reaction", "edited", "media", "kind"}
    cols = [k for k in fields if k in allowed]
    if not cols:
        return
    sql = "UPDATE messages SET " + ",".join(f"{k}=?" for k in cols) + " WHERE id=?"
    with _lock, _conn() as c:
        c.execute(sql, [fields[k] for k in cols] + [mid])


def delete_message(mid: int) -> None:
    with _lock, _conn() as c:
        c.execute("DELETE FROM messages WHERE id=?", (mid,))


def delete_messages(ids: list[int]) -> None:
    if not ids:
        return
    with _lock, _conn() as c:
        c.executemany("DELETE FROM messages WHERE id=?", [(i,) for i in ids])


def delete_messages_after(mid: int, only_role: str | None = None) -> None:
    """Удаляет все сообщения новее `mid` (опционально только указанной роли)."""
    with _lock, _conn() as c:
        if only_role:
            c.execute("DELETE FROM messages WHERE id>? AND role=?", (mid, only_role))
        else:
            c.execute("DELETE FROM messages WHERE id>?", (mid,))


def clear_messages() -> None:
    with _lock, _conn() as c:
        c.execute("DELETE FROM messages")


# ----------------------------------------------------------------------------
# Лор-память (выдуманная жизнь ИИ)
# ----------------------------------------------------------------------------
def add_lore(fact: str) -> bool:
    fact = fact.strip()
    if not fact:
        return False
    try:
        with _lock, _conn() as c:
            c.execute("INSERT INTO lore(fact,ts) VALUES(?,?)", (fact[:300], time.time()))
        return True
    except sqlite3.IntegrityError:
        return False


def get_lore(limit: int = 60) -> list[dict]:
    with _lock, _conn() as c:
        rows = c.execute(
            "SELECT * FROM (SELECT * FROM lore ORDER BY id DESC LIMIT ?) ORDER BY id ASC", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def delete_lore(lid: int) -> None:
    with _lock, _conn() as c:
        c.execute("DELETE FROM lore WHERE id=?", (lid,))


def clear_lore() -> None:
    with _lock, _conn() as c:
        c.execute("DELETE FROM lore")


# ----------------------------------------------------------------------------
# Стикеры
# ----------------------------------------------------------------------------
def add_sticker(path: str, tag: str) -> None:
    with _lock, _conn() as c:
        c.execute("INSERT INTO stickers(path,tag) VALUES(?,?)", (path, tag.strip().lower()))


def get_stickers() -> list[dict]:
    with _lock, _conn() as c:
        rows = c.execute("SELECT * FROM stickers ORDER BY id").fetchall()
    return [dict(r) for r in rows]


def update_sticker_tag(sid: int, tag: str) -> None:
    with _lock, _conn() as c:
        c.execute("UPDATE stickers SET tag=? WHERE id=?", (tag.strip().lower(), sid))


def delete_sticker(sid: int) -> None:
    with _lock, _conn() as c:
        row = c.execute("SELECT path FROM stickers WHERE id=?", (sid,)).fetchone()
        c.execute("DELETE FROM stickers WHERE id=?", (sid,))
    if row:
        try:
            (ASSETS_DIR / row["path"]).unlink(missing_ok=True)
        except OSError:
            pass


# ----------------------------------------------------------------------------
# Статистика отношений
# ----------------------------------------------------------------------------
def get_stat(key: str, default: float = 0.0) -> float:
    with _lock, _conn() as c:
        row = c.execute("SELECT value FROM stats WHERE key=?", (key,)).fetchone()
    return float(row["value"]) if row else default


def set_stat(key: str, value: float) -> None:
    with _lock, _conn() as c:
        c.execute("INSERT OR REPLACE INTO stats(key,value) VALUES(?,?)", (key, value))


def get_closeness() -> int:
    return int(round(get_stat("closeness", 10)))


def change_closeness(delta: float) -> int:
    """Изменяет шкалу близости, ограничивая её диапазоном 0..100."""
    value = max(0.0, min(100.0, get_stat("closeness", 10) + delta))
    set_stat("closeness", value)
    return int(round(value))


def set_closeness(value: float) -> None:
    set_stat("closeness", max(0.0, min(100.0, value)))


# ----------------------------------------------------------------------------
# Файлы пользователя
# ----------------------------------------------------------------------------
_MAX_SIDE = {"avatars": 512, "stickers": 512, "wallpapers": 1600, "media": 1600}


def _copy_shrunk(src: Path, dst: Path, subdir: str) -> None:
    """Копирует файл; картинки по возможности уменьшает (если в сборке есть Pillow)."""
    ext = src.suffix.lower()
    if ext in (".jpg", ".jpeg", ".png", ".webp") and subdir in _MAX_SIDE:
        try:
            from PIL import Image, ImageOps  # необязательная зависимость

            with Image.open(src) as im:
                im = ImageOps.exif_transpose(im)
                im.thumbnail((_MAX_SIDE[subdir], _MAX_SIDE[subdir]))
                if ext == ".png":
                    im.save(dst, "PNG", optimize=True)
                elif ext == ".webp":
                    im.save(dst, "WEBP", quality=88)
                else:
                    im.convert("RGB").save(dst, "JPEG", quality=88)
            return
        except Exception:  # noqa: BLE001 — любая проблема: просто копируем как есть
            pass
    shutil.copyfile(src, dst)


def import_file(src_path: str, subdir: str, prefix: str = "") -> str:
    """
    Копирует файл пользователя в assets/<subdir>/ под уникальным именем и
    возвращает относительный путь («subdir/имя»).
    Уникальное имя нужно, чтобы не показывалась старая картинка из кэша.
    """
    src = Path(src_path)
    ext = src.suffix.lower() or ".bin"
    name = f"{prefix}{int(time.time() * 1000)}{ext}"
    dst = ASSETS_DIR / subdir / name
    _copy_shrunk(src, dst, subdir)
    return f"{subdir}/{name}"


def import_bytes(data: bytes, subdir: str, ext: str, prefix: str = "") -> str:
    name = f"{prefix}{int(time.time() * 1000)}{ext}"
    (ASSETS_DIR / subdir / name).write_bytes(data)
    return f"{subdir}/{name}"


def remove_asset(rel_path: str) -> None:
    if not rel_path:
        return
    try:
        (ASSETS_DIR / rel_path).unlink(missing_ok=True)
    except OSError:
        pass


# ----------------------------------------------------------------------------
# Экспорт / импорт чата
# ----------------------------------------------------------------------------
def export_chat_json() -> str:
    """Сериализует чат, память и близость (без API-ключа!) в JSON-строку."""
    s = load_settings()
    safe_settings = {k: v for k, v in s.items() if k not in ("api_key",)}
    payload = {
        "version": 1,
        "exported_at": time.time(),
        "settings": safe_settings,
        "closeness": get_closeness(),
        "messages": [
            {k: m[k] for k in ("role", "kind", "content", "reaction", "edited", "ts")}
            | {"media": m["media"]}
            for m in get_messages()
        ],
        "lore": [l["fact"] for l in get_lore(1000)],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def import_chat_json(text: str) -> int:
    """
    Заменяет текущий чат содержимым JSON. Возвращает число импортированных сообщений.
    Бросает ValueError при неверном формате.
    """
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"Файл повреждён: {e}") from e
    if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
        raise ValueError("Это не файл экспорта чата.")

    with _lock, _conn() as c:
        c.execute("DELETE FROM messages")
        for m in data["messages"]:
            if not isinstance(m, dict) or m.get("role") not in ("user", "ai"):
                continue
            media = str(m.get("media", ""))
            # Медиа-файлы в экспорт не входят — если файла нет, превращаем в текстовую заметку.
            kind = m.get("kind", "text")
            content = str(m.get("content", ""))
            if media and not (ASSETS_DIR / media).exists():
                if kind in ("image", "video", "sticker"):
                    content = content or f"[{kind}: файл не сохранён]"
                    kind, media = "text", ""
            c.execute(
                "INSERT INTO messages(role,kind,content,media,reaction,edited,ts) VALUES(?,?,?,?,?,?,?)",
                (
                    m["role"], kind, content, media,
                    str(m.get("reaction", "")), int(m.get("edited", 0)),
                    float(m.get("ts", time.time())),
                ),
            )
        c.execute("DELETE FROM lore")
        for fact in data.get("lore", []) or []:
            c.execute("INSERT OR IGNORE INTO lore(fact,ts) VALUES(?,?)", (str(fact)[:300], time.time()))
    set_closeness(float(data.get("closeness", 10)))

    # Переносим безопасные настройки личности (но не ключ и не пути к файлам).
    imported = data.get("settings") or {}
    if isinstance(imported, dict):
        s = load_settings()
        for k in ("ai_name", "user_name", "psychotype", "flirt", "humor", "sass", "age",
                  "relationship", "adaptive", "lore_enabled"):
            if k in imported:
                s[k] = imported[k]
        save_settings(s)
    return len(data["messages"])


def reset_character() -> None:
    """Полный сброс чата, памяти и близости (настройки личности и ключ остаются)."""
    clear_messages()
    clear_lore()
    set_closeness(10)
    set_stat("msg_count", 0)
