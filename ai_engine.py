"""
ai_engine.py — общение с Gemini через актуальный SDK `google-genai`.

Все функции синхронные (блокирующие) — UI вызывает их через asyncio.to_thread,
поэтому интерфейс не зависает. Любые сетевые/API-ошибки превращаются в
AIError с понятным пользователю текстом, чтобы приложение не вылетало.
"""
from __future__ import annotations

import mimetypes
import os
import random
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# На Android в собранном APK у Python нет системных SSL-сертификатов — подсовываем пакет certifi.
try:
    import certifi

    os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    os.environ.setdefault("REQUESTS_CA_BUNDLE", certifi.where())
except Exception:  # noqa: BLE001
    pass

from google import genai
from google.genai import types

import db
from prompt_builder import build_idea_prompt, build_system_prompt

# Если выбранная модель недоступна (404/не найдена) — пробуем эти по очереди.
FALLBACK_MODELS = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.6-flash", "gemini-3.8-flash"]

MAX_INLINE_IMAGE = 15 * 1024 * 1024     # 15 МБ — фото отправляем «inline»
MAX_VIDEO = 100 * 1024 * 1024           # 100 МБ — лимит приложения для видео
HISTORY_LIMIT = 40                      # сколько последних сообщений уходит в модель

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".gif", ".bmp"}
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".3gp", ".mpeg", ".mpg"}


class AIError(Exception):
    """Ошибка с готовым для показа пользователю сообщением."""


# ----------------------------------------------------------------------------
# Разбор ответа модели
# ----------------------------------------------------------------------------
_RE_STICKER = re.compile(r"\[STICKER\s*:\s*([^\]]+)\]", re.I)
_RE_LORE = re.compile(r"\[LORE\s*:\s*([^\]]+)\]", re.I)
_RE_REL = re.compile(r"\[REL\s*:\s*([+-]?\d+)\s*\]", re.I)
_RE_MODE = re.compile(r"\[MODE\s*:\s*([^\]]+)\]", re.I)


@dataclass
class ParsedReply:
    text: str = ""
    stickers: list[str] = field(default_factory=list)   # теги эмоций
    lore: list[str] = field(default_factory=list)
    rel_delta: int = 0
    mode: str = ""


def parse_reply(raw: str) -> ParsedReply:
    """Вырезает служебные теги из ответа и возвращает чистый текст + данные из тегов."""
    out = ParsedReply()
    out.stickers = [m.strip().lower() for m in _RE_STICKER.findall(raw)]
    out.lore = [m.strip() for m in _RE_LORE.findall(raw)]
    rel = _RE_REL.findall(raw)
    if rel:
        out.rel_delta = max(-5, min(3, int(rel[-1])))
    mode = _RE_MODE.findall(raw)
    if mode:
        out.mode = mode[-1].strip()
    text = raw
    for rx in (_RE_STICKER, _RE_LORE, _RE_REL, _RE_MODE):
        text = rx.sub("", text)
    # убираем лишние пустые строки/пробелы после вырезания
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    out.text = text
    return out


def pick_sticker(tag: str) -> dict | None:
    """Выбирает случайный стикер с нужным тегом (с мягким сравнением по подстроке)."""
    stickers = db.get_stickers()
    exact = [s for s in stickers if s["tag"] == tag]
    if exact:
        return random.choice(exact)
    loose = [s for s in stickers if tag in s["tag"] or s["tag"] in tag]
    return random.choice(loose) if loose else None


# ----------------------------------------------------------------------------
# Клиент
# ----------------------------------------------------------------------------
def _client(api_key: str) -> genai.Client:
    if not api_key:
        raise AIError("Сначала введи API-ключ Gemini во вкладке «Профиль».")
    return genai.Client(api_key=api_key)


def _humanize(e: Exception) -> str:
    """Переводит исключения SDK в понятные русские сообщения (+ технические детали для диагностики)."""
    msg = str(e)
    low = msg.lower()
    tech = f" [{type(e).__name__}: {msg[:160]}]"
    if "api key not valid" in low or "api_key_invalid" in low or "401" in low or "unauthenticated" in low:
        return "API-ключ не подходит. Проверь его во вкладке «Профиль»." + tech
    if "429" in low or "quota" in low or "resource_exhausted" in low:
        return "Превышен лимит запросов Gemini. Подожди минуту и попробуй снова." + tech
    if _is_busy_error(low) and "api key" not in low:
        return "Модель сейчас перегружена. Попробуй ещё раз через минуту." + tech
    if "location is not supported" in low or "user location" in low:
        return "Gemini API недоступен в твоём регионе (попробуй VPN)." + tech
    if "permission" in low or "403" in low:
        return "Нет доступа к API Gemini: проверь ключ и его права." + tech
    if "404" in low or "not found" in low:
        return "Модель не найдена. Измени модель во вкладке «Профиль»." + tech
    if "certificate" in low or "ssl" in low:
        return "Ошибка SSL-сертификата при соединении с Google." + tech
    if "timeout" in low or "timed out" in low:
        return "Сервер долго не отвечает. Попробуй ещё раз." + tech
    if any(w in low for w in ("connect", "network", "name or service", "unreachable", "resolution")):
        return "Не удалось соединиться с серверами Google." + tech
    if "safety" in low or "blocked" in low:
        return "Gemini отклонил запрос из-за ограничений безопасности." + tech
    return "Ошибка ИИ." + tech


def check_key(api_key: str, model: str) -> tuple[bool, str]:
    """Проверка ключа лёгким запросом. Возвращает (успех, сообщение)."""
    try:
        client = _client(api_key.strip())
        client.models.generate_content(
            model=model or FALLBACK_MODELS[0],
            contents="Ответь одним словом: ок",
            config=types.GenerateContentConfig(max_output_tokens=16),
        )
        return True, "Ключ работает ✅"
    except AIError as e:
        return False, str(e)
    except Exception as e:  # noqa: BLE001
        return False, _humanize(e)


# ----------------------------------------------------------------------------
# История -> contents
# ----------------------------------------------------------------------------
def _msg_to_text(m: dict) -> str:
    """Текстовое представление сообщения для истории (медиа из прошлого — как пометка)."""
    kind = m["kind"]
    txt = m["content"] or ""
    if kind == "image":
        txt = f"[пользователь отправил фото] {txt}".strip()
    elif kind == "video":
        txt = f"[пользователь отправил видео] {txt}".strip()
    elif kind == "sticker":
        txt = f"[ты отправила стикер: {txt}]"
    if m.get("reaction"):
        if m["role"] == "ai":
            txt += f"\n(собеседник поставил реакцию на это твоё сообщение: {m['reaction']})"
    return txt


def build_contents(history: list[dict]) -> list[types.Content]:
    """Преобразует историю в список Content, склеивая подряд идущие сообщения одной роли."""
    contents: list[types.Content] = []
    for m in history:
        text = _msg_to_text(m)
        if not text:
            continue
        role = "user" if m["role"] == "user" else "model"
        if contents and contents[-1].role == role:
            contents[-1].parts[0].text += "\n" + text  # type: ignore[index]
        else:
            contents.append(types.Content(role=role, parts=[types.Part.from_text(text=text)]))
    # Gemini требует, чтобы диалог начинался с user.
    while contents and contents[0].role != "user":
        contents.pop(0)
    return contents


# ----------------------------------------------------------------------------
# Работа с медиа
# ----------------------------------------------------------------------------
def media_kind(path: str) -> str:
    ext = Path(path).suffix.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    return ""


def _prepare_media_part(client: genai.Client, abs_path: Path, kind: str) -> Any:
    """Готовит Part для фото (inline) или видео (Files API, ждём обработки)."""
    size = abs_path.stat().st_size
    mime = mimetypes.guess_type(abs_path.name)[0] or ("image/jpeg" if kind == "image" else "video/mp4")

    if kind == "image":
        if size > MAX_INLINE_IMAGE:
            raise AIError("Фото слишком большое (больше 15 МБ). Выбери другое.")
        return types.Part.from_bytes(data=abs_path.read_bytes(), mime_type=mime)

    # --- видео ---
    if size > MAX_VIDEO:
        raise AIError("Видео слишком большое (больше 100 МБ). Выбери ролик покороче.")
    try:
        uploaded = client.files.upload(file=str(abs_path), config=types.UploadFileConfig(mime_type=mime))
        # Видео обрабатывается на стороне Google — ждём до ~90 секунд.
        for _ in range(45):
            state = getattr(uploaded.state, "name", str(uploaded.state))
            if state == "ACTIVE":
                break
            if state == "FAILED":
                raise AIError("Gemini не смог обработать это видео. Попробуй другой формат (mp4).")
            time.sleep(2)
            uploaded = client.files.get(name=uploaded.name)
        else:
            raise AIError("Видео слишком долго обрабатывается. Попробуй ролик покороче.")
        return types.Part.from_uri(file_uri=uploaded.uri, mime_type=uploaded.mime_type or mime)
    except AIError:
        raise
    except Exception as e:  # noqa: BLE001
        low = str(e).lower()
        if "permission" in low or "403" in low or "not supported" in low or "unimplemented" in low:
            raise AIError("Твой API-ключ не поддерживает загрузку видео (Files API). "
                          "Попробуй отправить фото или другой ключ.") from e
        raise AIError(_humanize(e)) from e


# ----------------------------------------------------------------------------
# Основной вызов
# ----------------------------------------------------------------------------
def _is_busy_error(low: str) -> bool:
    return any(w in low for w in ("503", "unavailable", "overloaded", "high demand", "try again later", "500", "internal"))


def _generate(client: genai.Client, model: str, contents: list, system: str,
              temperature: float = 1.0, max_tokens: int = 700) -> str:
    """
    generate_content с автоматическим запасным планом: если модель «занята» (503/429) или не найдена (404),
    сначала пробуем ещё раз, затем переходим к следующей модели из списка.
    """
    models = [model] + [m for m in FALLBACK_MODELS if m != model]
    last: Exception | None = None
    for mdl in models:
        for attempt in range(2):
            try:
                resp = client.models.generate_content(
                    model=mdl,
                    contents=contents,
                    config=types.GenerateContentConfig(
                        system_instruction=system,
                        temperature=temperature,
                        max_output_tokens=max_tokens,
                    ),
                )
                text = (resp.text or "").strip()
                if not text:
                    fb = getattr(resp, "prompt_feedback", None)
                    if fb and getattr(fb, "block_reason", None):
                        raise AIError("Это сообщение отклонено фильтрами безопасности Gemini. "
                                      "Попробуй перефразировать.")
                    raise AIError("Модель вернула пустой ответ. Попробуй ещё раз.")
                return text
            except AIError:
                raise
            except Exception as e:  # noqa: BLE001
                last = e
                low = str(e).lower()
                if "404" in low or "not found" in low:
                    break                      # модели нет — сразу следующая
                if "429" in low or "quota" in low or "resource_exhausted" in low:
                    break                      # лимит этой модели — следующая
                if _is_busy_error(low):
                    if attempt == 0:
                        time.sleep(1.5)        # модель занята — одна быстрая повторная попытка
                        continue
                    break
                raise AIError(_humanize(e)) from e
    raise AIError(_humanize(last) if last else "Не удалось получить ответ.")


def reply(settings: dict, attachment: dict | None = None, edited: bool = False) -> ParsedReply:
    """
    Генерирует ответ ИИ на текущее состояние чата.

    `attachment` — {"path": абсолютный путь, "kind": "image"|"video"} для ТОЛЬКО ЧТО
    отправленного медиа (оно добавляется к последнему сообщению пользователя).
    """
    client = _client(settings.get("api_key", "").strip())
    history = db.get_messages(HISTORY_LIMIT)
    contents = build_contents(history)
    if not contents:
        contents = [types.Content(role="user", parts=[types.Part.from_text(text="Привет!")])]

    if edited and contents and contents[-1].role == "user":
        contents[-1].parts[0].text += (  # type: ignore[index]
            "\n[системная пометка: собеседник только что отредактировал это своё сообщение. "
            "Ответь на новую версию так, будто прежнего ответа не было, и не упоминай правку.]")

    if attachment:
        part = _prepare_media_part(client, Path(attachment["path"]), attachment["kind"])
        last = contents[-1]
        if last.role != "user":
            contents.append(types.Content(role="user", parts=[]))
            last = contents[-1]
        last.parts.append(part)  # type: ignore[union-attr]

    tags = [s["tag"] for s in db.get_stickers()]
    lore = [l["fact"] for l in db.get_lore()]
    system = build_system_prompt(settings, db.get_closeness(), lore, tags)

    raw = _generate(client, settings.get("model") or FALLBACK_MODELS[0], contents, system)
    return parse_reply(raw)


def checkin(settings: dict, hours_away: float) -> ParsedReply:
    """ИИ сама пишет первой, если собеседник давно молчит (адаптация: «спрашивает, как дела»)."""
    client = _client(settings.get("api_key", "").strip())
    contents = build_contents(db.get_messages(HISTORY_LIMIT))
    note = (f"[системная пометка: собеседник не писал около {int(hours_away)} ч. "
            f"Напиши ему первой короткое тёплое сообщение — поинтересуйся, как дела.]")
    if contents and contents[-1].role == "user":
        contents[-1].parts[0].text += "\n" + note  # type: ignore[index]
    else:
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=note)]))
    system = build_system_prompt(settings, db.get_closeness(),
                                 [l["fact"] for l in db.get_lore()],
                                 [s["tag"] for s in db.get_stickers()])
    return parse_reply(_generate(client, settings.get("model") or FALLBACK_MODELS[0], contents, system))


def ideas(settings: dict) -> list[str]:
    """Кнопка «Сгенерировать повод написать» — возвращает до 4 готовых реплик."""
    client = _client(settings.get("api_key", "").strip())
    history = db.get_messages(12)
    ctx = "\n".join(
        f"{'Пользователь' if m['role'] == 'user' else settings.get('ai_name', 'ИИ')}: {_msg_to_text(m)}"
        for m in history
    ) or "(переписка ещё не началась)"
    lore = "; ".join(l["fact"] for l in db.get_lore(10))
    prompt = f"Контекст переписки:\n{ctx}\n\nФакты из жизни {settings.get('ai_name', 'ИИ')}: {lore or 'нет'}"
    raw = _generate(
        client,
        settings.get("model") or FALLBACK_MODELS[0],
        [types.Content(role="user", parts=[types.Part.from_text(text=prompt)])],
        build_idea_prompt(settings.get("ai_name", "ИИ"), settings.get("user_name", "")),
        temperature=1.1,
        max_tokens=300,
    )
    lines = [re.sub(r"^[\-\*\d\.\)\s«\"]+|[»\"]+$", "", ln).strip() for ln in raw.splitlines()]
    return [ln for ln in lines if ln][:4]

