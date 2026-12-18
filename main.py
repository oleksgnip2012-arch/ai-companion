"""
main.py — AI Companion: мобильный чат с ИИ-персонажем на Flet + Google Gemini.

Экраны:
  1. Splash   — анимированная заставка (пульсирующее сердце, прогресс, статусы).
  2. Onboarding — ввод API-ключа при первом запуске.
  3. Чат      — мессенджер (бабблы, «печатает…», фото/видео, реакции, стикеры, дисклеймер).
  4. Профиль  — ключ, имена, аватарки, шрифт, обои, стикеры, экспорт/импорт.
  5. Настройки ИИ — характер, флирт, юмор, дерзость, возраст, отношения, лор.

Совместимо с Flet 1.x (ft.run, FilePicker как сервис, page.show_dialog).
"""
from __future__ import annotations

import asyncio
import functools
import json
import time
from datetime import datetime
from pathlib import Path

import flet as ft

import ai_engine
import db
from prompt_builder import HUMOR_LEVELS, PSYCHOTYPES, RELATIONSHIPS, is_minor

# ----------------------------------------------------------------------------
# Палитра (тёмная неоновая тема)
# ----------------------------------------------------------------------------
BG = "#0B0B14"
SURFACE = "#15152A"
SURFACE2 = "#1D1D38"
PINK = "#FF2E93"
CYAN = "#00E5FF"
PURPLE = "#9B5CFF"
TEXT = "#EDEDFF"
MUTED = "#8A8AAE"
DANGER = "#FF5470"

WALLPAPERS: list[tuple[str, list[str]]] = [
    ("Ночной неон", ["#0B0B14", "#1A0B2E", "#2B0B3F"]),
    ("Океан", ["#021B2B", "#033F63", "#0B6E8A"]),
    ("Закат", ["#2B0B1A", "#5C1A3A", "#B3446C"]),
    ("Лес", ["#07140F", "#0F3326", "#1C5C43"]),
    ("Киберпанк", ["#0B0B14", "#14084D", "#00A6B8"]),
    ("Графит", ["#0E0E10", "#1A1A22", "#26262F"]),
]

# Декор для пузырей (обычные эмодзи по углам): (верх-слева, верх-справа, низ-слева, низ-справа)
DECOR_AI = ("💣", "🌸☕", "", "✨")
DECOR_ME = ("⛓️", "⚙️🌼", "🥐", "")
BUBBLE_AI = ["#A56BFF", "#5B2BD6"]     # фиолетовый градиент (ответы ИИ)
BUBBLE_ME = ["#FFA23C", "#DE531A"]     # оранжевый градиент (твои сообщения)

PRESET_TAGS = ["смех", "грусть", "любовь", "злость", "флирт", "удивление", "обида", "радость"]
REACTIONS = ["❤️", "😂", "👍", "😢", "😡", "🔥"]

# Модели: лёгкие реже «заняты» и имеют более высокие лимиты.
MODEL_CHOICES = [
    ("gemini-3.5-flash-lite", "3.5 Flash-Lite — быстрая, редко занята (рекомендуется)"),
    ("gemini-3.1-flash-lite", "3.1 Flash-Lite — самая лёгкая"),
    ("gemini-3.6-flash", "3.6 Flash — умнее"),
    ("gemini-3.8-flash", "3.8 Flash — самая умная, но часто занята"),
]

PSY_LIST = list(PSYCHOTYPES.keys())
HUMOR_LIST = list(HUMOR_LEVELS.keys())
REL_LIST = list(RELATIONSHIPS.keys())

DISCLAIMER = (
    "Это ИИ-компаньон, созданный для общения и ролевой игры. Она не является реальным человеком, "
    "все её истории из жизни, эмоции и факты вымышлены. Не воспринимай её слова как реальные "
    "советы (медицинские, финансовые и т.д.)."
)


def hhmm(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M")


def initial(name: str) -> str:
    return (name or "?").strip()[:1].upper() or "?"


# ----------------------------------------------------------------------------
# Приложение
# ----------------------------------------------------------------------------
class App:
    def __init__(self, page: ft.Page):
        self.page = page
        self.s = db.load_settings()
        self.busy = False                 # идёт ответ ИИ
        self.pending: dict | None = None  # вложение, ожидающее отправки
        self.checked_in = False           # «как дела?» уже отправляли в этой сессии
        self.tab = 0
        self.picker = ft.FilePicker()
        self.clipboard = ft.Clipboard()
        page.services.append(self.picker)
        page.services.append(self.clipboard)
        self.selected: set[int] = set()                 # выбранные сообщения (режим выделения)
        self.sel_refs: dict[int, tuple] = {}            # id -> (обёртка баббла, кружок-галочка)
        self._img_cache: dict[str, bytes] = {}
        self.empty_ph: ft.Control | None = None

    # ------------------------------------------------------------------ утилиты
    def save(self) -> None:
        db.save_settings(self.s)

    def snack(self, text: str, error: bool = False) -> None:
        self.page.show_dialog(
            ft.SnackBar(ft.Text(text, color=TEXT), bgcolor=DANGER if error else SURFACE2, duration=3500)
        )

    def apply_theme(self) -> None:
        """Применяет тёмную тему и (если выбран) пользовательский шрифт ко всему интерфейсу."""
        p = self.page
        p.theme_mode = ft.ThemeMode.DARK
        p.bgcolor = BG
        p.padding = 0
        font = self.s.get("font") or ""
        family = None
        if font and (db.ASSETS_DIR / font).exists():
            p.fonts = {"UserFont": font}
            family = "UserFont"
        theme = ft.Theme(font_family=family, color_scheme_seed=PINK)
        p.theme = theme
        p.dark_theme = theme

    # ---- картинки: читаем файл и отдаём БАЙТАМИ (надёжно на любой платформе, без путей/assets) ----
    def img_data(self, rel: str) -> bytes | None:
        if not rel:
            return None
        if rel in self._img_cache:
            return self._img_cache[rel]
        try:
            data = (db.ASSETS_DIR / rel).read_bytes()
        except OSError:
            return None
        if len(self._img_cache) > 40:
            self._img_cache.clear()
        self._img_cache[rel] = data
        return data

    def pic(self, rel: str, **kw) -> ft.Image | None:
        data = self.img_data(rel)
        return ft.Image(src=data, **kw) if data else None

    def guarded(self, fn):
        """Оборачивает обработчик: ошибка показывается всплывашкой, а не теряется молча."""
        if asyncio.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def aw(*a, **k):
                try:
                    return await fn(*a, **k)
                except Exception as ex:  # noqa: BLE001
                    self.snack(f"Ошибка: {str(ex)[:140]}", True)
            return aw

        @functools.wraps(fn)
        def sw(*a, **k):
            try:
                return fn(*a, **k)
            except Exception as ex:  # noqa: BLE001
                self.snack(f"Ошибка: {str(ex)[:140]}", True)
        return sw

    async def import_picked(self, f, subdir: str, prefix: str) -> str:
        """Сохраняет выбранный в галерее файл в папку приложения (по пути или из байтов)."""
        if f.path and Path(f.path).exists():
            return await asyncio.to_thread(db.import_file, f.path, subdir, prefix)
        if f.bytes:
            ext = Path(f.name or "x.jpg").suffix.lower() or ".jpg"
            return await asyncio.to_thread(db.import_bytes, bytes(f.bytes), subdir, ext, prefix)
        raise RuntimeError("не удалось получить файл из галереи")

    def avatar(self, who: str, radius: int = 18) -> ft.Control:
        """Аватар ИИ или пользователя (картинка или буква на градиенте)."""
        src = self.s.get("ai_avatar" if who == "ai" else "user_avatar") or ""
        name = self.s.get("ai_name") if who == "ai" else (self.s.get("user_name") or "Я")
        data = self.img_data(src)
        d = radius * 2
        if data:
            return ft.Container(width=d, height=d, border_radius=radius, clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                                content=ft.Image(src=data, width=d, height=d, fit=ft.BoxFit.COVER))
        return ft.Container(
            width=d, height=d, border_radius=radius,
            alignment=ft.Alignment.CENTER,
            gradient=ft.LinearGradient(
                begin=ft.Alignment.TOP_LEFT, end=ft.Alignment.BOTTOM_RIGHT,
                colors=[PINK, PURPLE] if who == "ai" else [CYAN, PURPLE]),
            content=ft.Text(initial(name or ""), weight=ft.FontWeight.BOLD, color="#fff", size=radius * 0.9),
        )

    def card(self, title: str, controls: list[ft.Control], icon=None) -> ft.Container:
        head = ft.Row(
            [ft.Icon(icon, color=CYAN, size=18) if icon else ft.Container(),
             ft.Text(title, weight=ft.FontWeight.BOLD, size=15, color=TEXT)],
            spacing=8,
        )
        return ft.Container(
            bgcolor=SURFACE, border_radius=18, padding=16,
            border=ft.Border.all(1, ft.Colors.with_opacity(0.25, CYAN)),
            content=ft.Column([head, *controls], spacing=10, tight=True),
        )

    def neon_button(self, text: str, on_click, icon=None, color: str = PINK, expand: bool = False) -> ft.Control:
        return ft.Button(
            content=text, icon=icon, on_click=on_click, expand=expand,
            style=ft.ButtonStyle(bgcolor=color, color="#fff", shape=ft.RoundedRectangleBorder(radius=14),
                                 padding=ft.Padding.symmetric(horizontal=18, vertical=14)),
        )

    def field(self, label: str, value: str = "", **kw) -> ft.TextField:
        return ft.TextField(
            label=label, value=value, border_radius=12, filled=True, bgcolor=SURFACE2,
            border_color=ft.Colors.with_opacity(0.3, CYAN), focused_border_color=CYAN,
            label_style=ft.TextStyle(color=MUTED), color=TEXT, **kw,
        )

    # ------------------------------------------------------------------ SPLASH
    async def show_splash(self) -> None:
        p = self.page
        p.clean()
        heart = ft.Container(
            content=ft.Icon(ft.Icons.FAVORITE, size=84, color=PINK),
            shadow=ft.BoxShadow(blur_radius=60, spread_radius=8, color=ft.Colors.with_opacity(0.55, PINK)),
            border_radius=60, scale=1.0,
            animate_scale=ft.Animation(450, ft.AnimationCurve.EASE_IN_OUT),
        )
        bar = ft.ProgressBar(value=0, width=240, color=PINK, bgcolor=SURFACE2, bar_height=6, border_radius=6)
        status = ft.Text("", color=CYAN, size=14)
        p.add(ft.Container(
            expand=True, alignment=ft.Alignment.CENTER,
            gradient=ft.LinearGradient(begin=ft.Alignment.TOP_CENTER, end=ft.Alignment.BOTTOM_CENTER,
                                       colors=[BG, "#1A0B2E"]),
            content=ft.Column(
                [heart, ft.Container(height=18),
                 ft.Text("AI Companion", size=28, weight=ft.FontWeight.BOLD, color=TEXT),
                 ft.Container(height=20), bar, ft.Container(height=6), status],
                alignment=ft.MainAxisAlignment.CENTER, horizontal_alignment=ft.CrossAxisAlignment.CENTER),
        ))
        p.update()

        # Реальная инициализация (БД) идёт параллельно с анимацией.
        init_task = asyncio.create_task(asyncio.to_thread(db.init_db))
        phases = ["Инициализация нейросети...", "Загрузка памяти...", "Настройка характера..."]
        steps = 30  # ~1.8 сек
        for i in range(steps + 1):
            bar.value = i / steps
            status.value = phases[min(len(phases) - 1, i * len(phases) // (steps + 1))]
            if i % 8 == 0:
                heart.scale = 1.22 if heart.scale == 1.0 else 1.0
            p.update()
            await asyncio.sleep(0.06)
        await init_task

        # плавный уход: гасим заставку
        p.controls[0].animate_opacity = ft.Animation(350, ft.AnimationCurve.EASE_OUT)
        p.controls[0].opacity = 0
        p.update()
        await asyncio.sleep(0.4)

        self.s = db.load_settings()
        self.apply_theme()
        if not self.s.get("api_key"):
            self.show_onboarding()
        else:
            await self.show_main()

    # -------------------------------------------------------------- ONBOARDING
    def show_onboarding(self) -> None:
        p = self.page
        p.clean()
        key_field = self.field("API-ключ Gemini", password=True, can_reveal_password=True)
        result = ft.Text("", size=13)
        go_btn_holder = ft.Container()

        async def check(e):
            key = (key_field.value or "").strip()
            if not key:
                result.value, result.color = "Вставь ключ в поле выше.", DANGER
                p.update()
                return
            result.value, result.color = "Проверяю ключ…", MUTED
            p.update()
            ok, msg = await asyncio.to_thread(ai_engine.check_key, key, self.s.get("model", ""))
            result.value, result.color = msg, (CYAN if ok else DANGER)
            if ok:
                self.s["api_key"] = key
                self.save()
                await self.show_main()
                return
            p.update()

        p.add(ft.SafeArea(expand=True, content=ft.Container(
            expand=True, padding=24, bgcolor=BG,
            content=ft.Column([
                ft.Icon(ft.Icons.KEY, size=56, color=PINK),
                ft.Text("Добро пожаловать!", size=26, weight=ft.FontWeight.BOLD, color=TEXT),
                ft.Text("Для общения нужен твой личный API-ключ Google Gemini. Он хранится только "
                        "на этом телефоне и отправляется лишь в Google.", color=MUTED, size=14),
                ft.Text(spans=[ft.TextSpan("Получить бесплатный ключ: "),
                               ft.TextSpan("aistudio.google.com/apikey",
                                           url="https://aistudio.google.com/apikey",
                                           style=ft.TextStyle(color=CYAN, decoration=ft.TextDecoration.UNDERLINE))],
                        size=14, color=MUTED),
                key_field,
                self.neon_button("Проверить и продолжить", check, ft.Icons.CHECK_CIRCLE),
                result, go_btn_holder,
            ], spacing=14, scroll=ft.ScrollMode.AUTO, alignment=ft.MainAxisAlignment.CENTER),
        )))
        p.update()

    # -------------------------------------------------------------------- MAIN
    async def show_main(self) -> None:
        p = self.page
        p.clean()
        self.apply_theme()
        self.body = ft.Container(expand=True)
        self.nav = ft.NavigationBar(
            selected_index=0, bgcolor=SURFACE, indicator_color=ft.Colors.with_opacity(0.3, PINK),
            on_change=self.on_nav,
            destinations=[
                ft.NavigationBarDestination(icon=ft.Icons.CHAT_BUBBLE_OUTLINE, selected_icon=ft.Icons.CHAT_BUBBLE, label="Чат"),
                ft.NavigationBarDestination(icon=ft.Icons.PERSON_OUTLINE, selected_icon=ft.Icons.PERSON, label="Профиль"),
                ft.NavigationBarDestination(icon=ft.Icons.PSYCHOLOGY_OUTLINED, selected_icon=ft.Icons.PSYCHOLOGY, label="Настройки ИИ"),
            ],
        )
        p.add(ft.SafeArea(expand=True, content=ft.Column([self.body, self.nav], spacing=0, expand=True)))
        self.render_tab()
        if self.s.get("api_key"):
            p.run_task(self.maybe_checkin)

    async def on_nav(self, e) -> None:
        self.tab = int(e.control.selected_index)
        self.render_tab()

    def render_tab(self) -> None:
        self.body.content = [self.build_chat, self.build_profile, self.build_ai_settings][self.tab]()
        self.page.update()

    # ============================================================== ЧАТ
    def wallpaper_layer(self) -> ft.Control:
        """Обои. left/top/right/bottom=0 жёстко привязывают слой к краям области чата,
        поэтому он всегда занимает ровно её размер (в том числе при открытой клавиатуре)."""
        wp = self.s.get("wallpaper") or {}
        data = self.img_data(wp.get("src", "")) if wp.get("type") == "image" else None
        if data:
            return ft.Stack([
                ft.Image(src=data, fit=ft.BoxFit.COVER, left=0, top=0, right=0, bottom=0),
                ft.Container(bgcolor=ft.Colors.with_opacity(0.5, "#000000"), left=0, top=0, right=0, bottom=0),
            ], left=0, top=0, right=0, bottom=0)
        idx = int(wp.get("idx", 0)) % len(WALLPAPERS)
        return ft.Container(left=0, top=0, right=0, bottom=0, gradient=ft.LinearGradient(
            begin=ft.Alignment.TOP_CENTER, end=ft.Alignment.BOTTOM_CENTER, colors=WALLPAPERS[idx][1]))

    def build_chat(self) -> ft.Control:
        self.selected.clear()
        self.sel_refs.clear()
        self.msg_list = ft.ListView(expand=True, spacing=4, padding=ft.Padding.symmetric(horizontal=8, vertical=8),
                                    auto_scroll=True)
        self.status_text = ft.Text("в сети", size=12, color=CYAN)
        self.close_text = ft.Text("", size=12, color=PINK, weight=ft.FontWeight.BOLD)
        self.close_bar = ft.ProgressBar(value=0, width=60, color=PINK, bgcolor=SURFACE2, bar_height=4, border_radius=4)
        self.input = ft.TextField(
            hint_text="Напиши сообщение…", hint_style=ft.TextStyle(color=MUTED), color=TEXT,
            multiline=True, min_lines=1, max_lines=4, expand=True, filled=True, bgcolor=SURFACE2,
            border_radius=22, border_color="transparent", focused_border_color=CYAN,
            content_padding=ft.Padding.symmetric(horizontal=16, vertical=10), on_submit=self.on_send)
        self.attach_row = ft.Container(visible=False)

        # --- обычная шапка ---
        self.header = ft.Container(
            bgcolor=ft.Colors.with_opacity(0.92, SURFACE), padding=ft.Padding.symmetric(horizontal=12, vertical=8),
            content=ft.Row([
                self.avatar("ai", 20),
                ft.Column([ft.Text(self.s.get("ai_name", "ИИ"), weight=ft.FontWeight.BOLD, size=16, color=TEXT),
                           self.status_text], spacing=0, expand=True),
                ft.Container(on_click=self.show_closeness, content=ft.Column(
                    [ft.Row([ft.Icon(ft.Icons.FAVORITE, size=13, color=PINK), self.close_text], spacing=3, tight=True),
                     self.close_bar], spacing=2, horizontal_alignment=ft.CrossAxisAlignment.END)),
                ft.PopupMenuButton(icon=ft.Icons.MORE_VERT, icon_color=TEXT, items=[
                    ft.PopupMenuItem(content="Память ИИ (её жизнь)", icon=ft.Icons.AUTO_STORIES, on_click=self.show_lore),
                    ft.PopupMenuItem(content="Экспорт чата (JSON)", icon=ft.Icons.UPLOAD_FILE, on_click=self.export_chat),
                    ft.PopupMenuItem(content="Импорт чата (JSON)", icon=ft.Icons.DOWNLOAD, on_click=self.import_chat),
                    ft.PopupMenuItem(content="Очистить историю", icon=ft.Icons.DELETE_SWEEP, on_click=self.confirm_clear),
                    ft.PopupMenuItem(content="Новый персонаж (сброс)", icon=ft.Icons.RESTART_ALT, on_click=self.confirm_reset),
                ]),
            ], spacing=10),
        )

        # --- шапка режима выделения (как в Telegram) ---
        self.sel_count = ft.Text("", size=17, weight=ft.FontWeight.BOLD, color=TEXT, expand=True)
        self.btn_copy = ft.IconButton(ft.Icons.CONTENT_COPY, icon_color=TEXT, tooltip="Копировать", on_click=self.sel_copy)
        self.btn_edit = ft.IconButton(ft.Icons.EDIT, icon_color=CYAN, tooltip="Изменить", on_click=self.sel_edit)
        self.btn_del = ft.IconButton(ft.Icons.DELETE, icon_color=DANGER, tooltip="Удалить", on_click=self.sel_delete)
        self.sel_header = ft.Container(
            visible=False, bgcolor=SURFACE, padding=ft.Padding.symmetric(horizontal=6, vertical=6),
            content=ft.Row([ft.IconButton(ft.Icons.CLOSE, icon_color=TEXT, tooltip="Отмена", on_click=self.exit_selection),
                            self.sel_count, self.btn_copy, self.btn_edit, self.btn_del], spacing=0))

        # --- панель реакций (появляется, когда выбрано одно сообщение ИИ) ---
        self.react_row = ft.Row([], spacing=0, tight=True)
        self.react_bar = ft.Container(
            visible=False, alignment=ft.Alignment.CENTER, padding=ft.Padding.only(top=6, bottom=14),
            content=ft.Container(bgcolor=SURFACE2, border_radius=30, padding=ft.Padding.symmetric(horizontal=8, vertical=2),
                                 border=ft.Border.all(1, ft.Colors.with_opacity(0.4, CYAN)), content=self.react_row))

        self.input_bar = ft.Container(
            bgcolor=ft.Colors.with_opacity(0.92, SURFACE), padding=ft.Padding.only(left=6, right=6, top=6, bottom=8),
            content=ft.Column([
                self.attach_row,
                ft.Row([
                    ft.IconButton(ft.Icons.ATTACH_FILE, icon_color=CYAN, tooltip="Фото / видео", on_click=self.pick_attachment),
                    ft.IconButton(ft.Icons.LIGHTBULB_OUTLINE, icon_color=PURPLE, tooltip="Повод написать", on_click=self.show_ideas),
                    self.input,
                    ft.IconButton(ft.Icons.SEND_ROUNDED, icon_color="#fff", bgcolor=PINK, on_click=self.on_send),
                ], spacing=2, vertical_alignment=ft.CrossAxisAlignment.END),
            ], spacing=4, tight=True),
        )

        self.disclaimer = ft.Container(
            visible=not self.s.get("disclaimer_accepted"),
            left=0, top=0, right=0, bottom=0,
            bgcolor=ft.Colors.with_opacity(0.8, "#000000"), alignment=ft.Alignment.CENTER, padding=24,
            content=ft.Container(
                bgcolor=SURFACE, border_radius=22, padding=22,
                border=ft.Border.all(1.5, PINK),
                shadow=ft.BoxShadow(blur_radius=40, color=ft.Colors.with_opacity(0.45, PINK)),
                content=ft.Column([
                    ft.Icon(ft.Icons.INFO_OUTLINE, color=PINK, size=40),
                    ft.Text("Важно знать", size=20, weight=ft.FontWeight.BOLD, color=TEXT),
                    ft.Text(DISCLAIMER, color=TEXT, size=14, text_align=ft.TextAlign.CENTER),
                    self.neon_button("Понятно, начать общение", self.accept_disclaimer, ft.Icons.CHECK),
                ], tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=14),
            ),
        )

        self.refresh_closeness()
        self.reload_messages()
        return ft.Stack([
            self.wallpaper_layer(),
            ft.Column([self.header, self.sel_header, self.msg_list, self.react_bar, self.input_bar], spacing=0,
                      left=0, top=0, right=0, bottom=0),
            self.disclaimer,
        ], expand=True)

    def accept_disclaimer(self, e) -> None:
        self.s["disclaimer_accepted"] = True
        self.save()
        self.disclaimer.visible = False
        self.page.update()
        # Первое приветствие, если чат пуст.
        if not db.get_messages(1):
            self.page.run_task(self.greet)

    def refresh_closeness(self) -> None:
        c = db.get_closeness()
        self.close_text.value = str(c)
        self.close_bar.value = c / 100

    # ------------------------------------------------------------ сообщения
    def reload_messages(self) -> None:
        self.msg_list.controls.clear()
        self.sel_refs.clear()
        self.empty_ph = None
        msgs = db.get_messages(120)
        if not msgs:
            self.empty_ph = ft.Container(
                alignment=ft.Alignment.CENTER, padding=40,
                content=ft.Text("Здесь пока пусто. Напиши первое сообщение 💬", color=MUTED, text_align=ft.TextAlign.CENTER))
            self.msg_list.controls.append(self.empty_ph)
        for m in msgs:
            self.msg_list.controls.append(self.bubble(m))

    def bubble(self, m: dict) -> ft.Control:
        """Один баббл. Оборачивается в контейнер, который умеет подсвечиваться и показывать галочку."""
        mid = m["id"]
        mine = m["role"] == "user"
        kind = m["kind"]
        decor = self.s.get("bubble_style", "decor") == "decor" and kind != "sticker"
        inner: list[ft.Control] = []

        if kind == "sticker":
            im = self.pic(m["media"], width=140, height=140, fit=ft.BoxFit.CONTAIN)
            inner.append(im or ft.Text("🖼️ стикер недоступен", color=MUTED, size=12))
        elif kind == "image":
            im = self.pic(m["media"], width=220, border_radius=12, fit=ft.BoxFit.COVER)
            inner.append(im or ft.Text("📷 фото недоступно", color=MUTED, size=12))
        elif kind == "video":
            inner.append(ft.Container(
                width=220, height=70, border_radius=12, bgcolor=ft.Colors.with_opacity(0.25, "#000"),
                content=ft.Row([ft.Icon(ft.Icons.PLAY_CIRCLE_FILL, color="#fff", size=34),
                                ft.Text("Видео отправлено", color="#fff", size=13)],
                               alignment=ft.MainAxisAlignment.CENTER)))
        if m["content"] and kind != "sticker":
            # selectable=False: иначе длинное нажатие перехватывается выделением текста
            inner.append(ft.Text(m["content"], color="#fff" if mine else TEXT, size=15))

        foot = [ft.Text(hhmm(m["ts"]), size=10, color=ft.Colors.with_opacity(0.7, "#fff" if (mine or decor) else MUTED))]
        if m["edited"]:
            foot.insert(0, ft.Text("изм.", size=10, italic=True, color=ft.Colors.with_opacity(0.7, "#fff" if (mine or decor) else MUTED)))
        inner.append(ft.Row(foot, spacing=6, alignment=ft.MainAxisAlignment.END, tight=True))

        is_sticker = kind == "sticker"
        radius = ft.BorderRadius(18, 18, 4 if mine else 18, 18 if mine else 4)
        pad = 0 if is_sticker else ft.Padding.symmetric(horizontal=12, vertical=8)
        if decor:
            # «декоративный» пузырь: яркий градиент, светлая рамка, мягкое свечение и эмодзи по углам
            cols = BUBBLE_ME if mine else BUBBLE_AI
            box = ft.Container(
                content=ft.Column(inner, spacing=4, tight=True, horizontal_alignment=ft.CrossAxisAlignment.START),
                padding=pad, border_radius=radius,
                gradient=ft.LinearGradient(begin=ft.Alignment.TOP_LEFT, end=ft.Alignment.BOTTOM_RIGHT, colors=cols),
                border=ft.Border.all(1.2, ft.Colors.with_opacity(0.6, "#FFFFFF")),
                shadow=ft.BoxShadow(blur_radius=14, color=ft.Colors.with_opacity(0.35, cols[0])),
            )
            tl, tr, bl, br = DECOR_ME if mine else DECOR_AI
            kids: list[ft.Control] = [ft.Container(box, padding=ft.Padding.symmetric(horizontal=9, vertical=11))]
            if tl:
                kids.append(ft.Text(tl, size=18, left=0, top=0))
            if tr:
                kids.append(ft.Text(tr, size=18, right=0, top=0))
            if bl:
                kids.append(ft.Text(bl, size=18, left=0, bottom=0))
            if br:
                kids.append(ft.Text(br, size=16, right=0, bottom=0))
            body: ft.Control = ft.Stack(kids)
        else:
            body = ft.Container(
                content=ft.Column(inner, spacing=4, tight=True, horizontal_alignment=ft.CrossAxisAlignment.START),
                padding=pad, border_radius=radius,
                gradient=None if (is_sticker or not mine) else ft.LinearGradient(
                    begin=ft.Alignment.TOP_LEFT, end=ft.Alignment.BOTTOM_RIGHT, colors=[PINK, PURPLE]),
                bgcolor=None if (is_sticker or mine) else ft.Colors.with_opacity(0.92, SURFACE2),
                border=None if (is_sticker or mine) else ft.Border.all(1, ft.Colors.with_opacity(0.35, CYAN)),
            )
        box = ft.Container(content=body, margin=ft.Margin.only(left=0 if not mine else 30, right=30 if not mine else 0))
        parts: list[ft.Control] = [box]
        if m["reaction"]:  # реакция — маленькая «таблетка» под баббллом
            parts.append(ft.Container(
                content=ft.Text(m["reaction"], size=14), bgcolor=SURFACE2, border_radius=12,
                padding=ft.Padding.symmetric(horizontal=8, vertical=2),
                border=ft.Border.all(1, ft.Colors.with_opacity(0.4, CYAN)),
                margin=ft.Margin.only(left=10 if not mine else 0, right=10 if mine else 0)))
        core = ft.Column(parts, spacing=2, tight=True,
                         horizontal_alignment=ft.CrossAxisAlignment.END if mine else ft.CrossAxisAlignment.START)

        row: list[ft.Control] = [] if mine else [self.avatar("ai", 14)]
        # expand=True + alignment: контейнер занимает всю ширину, а сам баббл ужимается по тексту и переносит строки
        row.append(ft.Container(content=core, expand=True,
                                alignment=ft.Alignment.CENTER_RIGHT if mine else ft.Alignment.CENTER_LEFT))
        msg_row = ft.Row(row, alignment=ft.MainAxisAlignment.END if mine else ft.MainAxisAlignment.START,
                         vertical_alignment=ft.CrossAxisAlignment.END, spacing=6)

        check = ft.Container(width=24, height=24, border_radius=12, alignment=ft.Alignment.CENTER, visible=False,
                             border=ft.Border.all(2, MUTED))
        wrapper = ft.Container(
            content=ft.Row([check, ft.Container(msg_row, expand=True)], spacing=6,
                           vertical_alignment=ft.CrossAxisAlignment.CENTER),
            border_radius=12, padding=ft.Padding.symmetric(horizontal=2, vertical=2),
            on_click=lambda e, i=mid: self.on_msg_tap(i),
            on_long_press=lambda e, i=mid: self.on_msg_long(i),
        )
        self.sel_refs[mid] = (wrapper, check)
        self.paint(mid)
        return wrapper

    def replace_bubble(self, mid: int) -> None:
        """Перерисовывает один баббл на месте (без перезагрузки всей ленты)."""
        m = db.get_message(mid)
        old = self.sel_refs.get(mid)
        if not m or not old:
            return
        try:
            i = self.msg_list.controls.index(old[0])
        except ValueError:
            return
        self.msg_list.controls[i] = self.bubble(m)

    def note(self, text: str) -> None:
        """Системная заметка в ленте (не сохраняется и не уходит в модель)."""
        self.msg_list.controls.append(ft.Container(
            alignment=ft.Alignment.CENTER, padding=ft.Padding.symmetric(vertical=4),
            content=ft.Container(bgcolor=ft.Colors.with_opacity(0.85, "#3A0F1E"), border_radius=12,
                                 padding=ft.Padding.symmetric(horizontal=12, vertical=6),
                                 content=ft.Text(text, size=12, color="#FFB3C1", text_align=ft.TextAlign.CENTER))))
        self.page.update()

    def add_bubble(self, m: dict) -> None:
        if self.empty_ph is not None and self.empty_ph in self.msg_list.controls:
            self.msg_list.controls.remove(self.empty_ph)
            self.empty_ph = None
        self.msg_list.controls.append(self.bubble(m))
        self.page.update()

    # ----------------------------------------------- режим выделения (как в Telegram)
    def paint(self, mid: int) -> None:
        ref = self.sel_refs.get(mid)
        if not ref:
            return
        wrapper, check = ref
        on = mid in self.selected
        wrapper.bgcolor = ft.Colors.with_opacity(0.28, CYAN) if on else None
        check.visible = bool(self.selected)
        check.bgcolor = PINK if on else None
        check.border = ft.Border.all(2, PINK if on else MUTED)
        check.content = ft.Icon(ft.Icons.CHECK, size=15, color="#fff") if on else None

    def on_msg_long(self, mid: int) -> None:
        """Долгое нажатие: включает режим выделения (или переключает галочку, если он уже включён)."""
        self.toggle_sel(mid)

    def on_msg_tap(self, mid: int) -> None:
        if self.selected:
            self.toggle_sel(mid)

    def toggle_sel(self, mid: int) -> None:
        if mid in self.selected:
            self.selected.discard(mid)
        else:
            self.selected.add(mid)
        self.update_selection_ui()

    def update_selection_ui(self) -> None:
        n = len(self.selected)
        self.msg_list.auto_scroll = n == 0
        for mid in list(self.sel_refs):
            self.paint(mid)
        self.header.visible = n == 0
        self.sel_header.visible = n > 0
        self.input_bar.visible = n == 0
        self.sel_count.value = f"Выбрано: {n}"
        m = db.get_message(next(iter(self.selected))) if n == 1 else None
        self.btn_edit.visible = bool(m and m["kind"] != "sticker")
        self.btn_copy.visible = bool(m and m["content"] and m["kind"] != "sticker")
        show_react = bool(m and m["role"] == "ai")
        self.react_bar.visible = show_react
        if show_react and m:
            mid = m["id"]
            self.react_row.controls = [
                ft.TextButton(
                    r, on_click=lambda e, i=mid, r=r: self.set_reaction(i, r),
                    style=ft.ButtonStyle(
                        padding=ft.Padding.symmetric(horizontal=6, vertical=4),
                        bgcolor=ft.Colors.with_opacity(0.45, PINK) if m["reaction"] == r else None,
                        shape=ft.RoundedRectangleBorder(radius=20)))
                for r in REACTIONS]
        self.page.update()

    def exit_selection(self, e=None) -> None:
        self.selected.clear()
        self.update_selection_ui()

    def set_reaction(self, mid: int, emoji: str) -> None:
        m = db.get_message(mid)
        if not m:
            return
        db.update_message(mid, reaction="" if m["reaction"] == emoji else emoji)
        self.replace_bubble(mid)
        self.exit_selection()

    async def sel_copy(self, e) -> None:
        if len(self.selected) != 1:
            return
        m = db.get_message(next(iter(self.selected)))
        if m and m["content"]:
            await self.clipboard.set(m["content"])
            self.snack("Скопировано")
        self.exit_selection()

    def sel_delete(self, e) -> None:
        ids = list(self.selected)
        if not ids:
            return

        def do():
            db.delete_messages(ids)
            self.selected.clear()
            self.reload_messages()
            self.update_selection_ui()

        self.confirm(f"Удалить сообщений: {len(ids)}?", "Это действие нельзя отменить.", do)

    def sel_edit(self, e) -> None:
        if len(self.selected) != 1:
            return
        m = db.get_message(next(iter(self.selected)))
        if m:
            self.edit_message(m)

    # ----------------------------------------------- правка сообщения + перегенерация ответа
    def edit_message(self, m: dict) -> None:
        if self.busy:
            self.snack("Подожди, ИИ сейчас отвечает…", True)
            return
        tf = self.field("Текст сообщения", m["content"], multiline=True, max_lines=6)

        async def ask_regen(mid: int):
            async def only(e):
                self.page.pop_dialog()
                self.replace_bubble(mid)
                self.page.update()

            async def again(e):
                self.page.pop_dialog()
                db.delete_messages_after(mid)
                self.reload_messages()
                self.page.update()
                await self.regenerate(mid)

            self.page.show_dialog(ft.AlertDialog(
                bgcolor=SURFACE, title=ft.Text("Ответить заново?"),
                content=ft.Text("После этого сообщения в чате есть другие. Можно только исправить текст "
                                "или удалить всё после него, и ИИ ответит на новую версию.", color=TEXT),
                actions=[ft.TextButton("Только изменить", on_click=only),
                         ft.TextButton("Ответить заново", on_click=again)]))

        async def ok(e):
            text = (tf.value or "").strip()
            if not text:
                return
            self.page.pop_dialog()
            mid = m["id"]
            if text != m["content"]:
                db.update_message(mid, content=text, edited=1)
            self.selected.clear()
            self.update_selection_ui()
            if text == m["content"]:
                return
            if m["role"] != "user":              # правка ответа ИИ — просто меняем текст
                self.replace_bubble(mid)
                self.page.update()
                return
            later_user = any(x["role"] == "user" and x["id"] > mid for x in db.get_messages(120))
            if not later_user:                   # это последнее сообщение — ИИ перечитывает и отвечает заново
                db.delete_messages_after(mid)
                self.reload_messages()
                self.page.update()
                await self.regenerate(mid)
            else:
                await ask_regen(mid)

        def cancel(e):
            self.page.pop_dialog()
            self.exit_selection()

        self.page.show_dialog(ft.AlertDialog(
            bgcolor=SURFACE, title=ft.Text("Изменить сообщение"), content=ft.Container(tf, width=320),
            actions=[ft.TextButton("Отмена", on_click=cancel),
                     ft.TextButton("Сохранить", on_click=self.guarded(ok))]))

    async def regenerate(self, mid: int) -> None:
        """ИИ заново читает (изменённое) сообщение пользователя и отвечает на него."""
        m = db.get_message(mid)
        att = None
        if m and m["kind"] in ("image", "video") and m["media"]:
            p = db.ASSETS_DIR / m["media"]
            if p.exists():
                att = {"abs": str(p), "kind": m["kind"]}
        await self.ai_turn(attachment=att, edited=True)

    # --------------------------------------------------------- вложения
    async def pick_attachment(self, e) -> None:
        """Сначала выбираем тип — так система открывает именно галерею фото или видео, а не папки."""
        def choose(kind: str):
            async def h(ev):
                self.page.pop_dialog()
                await self.do_pick(kind)
            return self.guarded(h)

        self.page.show_dialog(ft.AlertDialog(
            bgcolor=SURFACE, title=ft.Text("Что отправить?"),
            content=ft.Column([
                ft.ListTile(leading=ft.Icon(ft.Icons.PHOTO, color=PINK), title=ft.Text("Фото из галереи"), on_click=choose("image")),
                ft.ListTile(leading=ft.Icon(ft.Icons.VIDEOCAM, color=CYAN), title=ft.Text("Видео из галереи"), on_click=choose("video")),
            ], tight=True, width=300),
            actions=[ft.TextButton("Отмена", on_click=lambda ev: self.page.pop_dialog())]))

    async def do_pick(self, kind: str) -> None:
        ftype = ft.FilePickerFileType.IMAGE if kind == "image" else ft.FilePickerFileType.VIDEO
        files = await self.picker.pick_files(
            dialog_title="Выбери фото" if kind == "image" else "Выбери видео",
            file_type=ftype, with_data=(kind == "image"))
        if not files:
            return
        rel = await self.import_picked(files[0], "media", "m_")
        self.pending = {"rel": rel, "abs": str(db.ASSETS_DIR / rel), "kind": kind}
        self.render_attachment()

    def render_attachment(self) -> None:
        if not self.pending:
            self.attach_row.visible = False
        else:
            kind = self.pending["kind"]
            preview = (self.pic(self.pending["rel"], width=48, height=48, border_radius=8, fit=ft.BoxFit.COVER)
                       if kind == "image" else None) or ft.Icon(
                ft.Icons.PHOTO if kind == "image" else ft.Icons.VIDEOCAM, color=CYAN, size=32)
            self.attach_row.content = ft.Container(
                bgcolor=SURFACE2, border_radius=12, padding=6,
                content=ft.Row([preview,
                                ft.Text("Фото готово к отправке" if kind == "image" else "Видео готово к отправке",
                                        color=TEXT, size=13, expand=True),
                                ft.IconButton(ft.Icons.CLOSE, icon_color=MUTED, on_click=self.clear_attachment)]))
            self.attach_row.visible = True
        self.page.update()

    def clear_attachment(self, e=None) -> None:
        if self.pending:
            db.remove_asset(self.pending["rel"])
        self.pending = None
        self.render_attachment()

    # ------------------------------------------------------------ отправка
    async def on_send(self, e) -> None:
        if self.busy:
            return
        text = (self.input.value or "").strip()
        att = self.pending
        if not text and not att:
            return
        if not self.s.get("api_key"):
            self.snack("Сначала введи API-ключ во вкладке «Профиль».", True)
            return
        self.input.value = ""
        self.pending = None
        self.attach_row.visible = False
        if att:
            m = db.add_message("user", text, att["kind"], att["rel"])
        else:
            m = db.add_message("user", text)
        self.add_bubble(m)
        await self.ai_turn(attachment=att)

    async def ai_turn(self, attachment: dict | None = None, checkin_hours: float | None = None,
                      edited: bool = False) -> None:
        """Один ход ИИ: «печатает…», запрос к Gemini, разбор ответа, сохранение в БД."""
        self.busy = True
        self.status_text.value = "печатает…"
        typing = ft.Row([self.avatar("ai", 14), ft.Container(
            bgcolor=ft.Colors.with_opacity(0.92, SURFACE2), border_radius=16,
            padding=ft.Padding.symmetric(horizontal=14, vertical=8),
            content=ft.Text("печатает…", italic=True, color=MUTED, size=13))], spacing=6)
        self.msg_list.controls.append(typing)
        self.page.update()
        t0 = time.time()
        try:
            if checkin_hours is not None:
                parsed = await asyncio.to_thread(ai_engine.checkin, self.s, checkin_hours)
            else:
                parsed = await asyncio.to_thread(
                    ai_engine.reply, self.s,
                    {"path": attachment["abs"], "kind": attachment["kind"]} if attachment else None, edited)
            # реалистичная задержка «печатает…» (зависит от длины ответа)
            target = min(3.5, 0.7 + 0.03 * len(parsed.text))
            await asyncio.sleep(max(0.0, target - (time.time() - t0)))
        except ai_engine.AIError as ex:
            self.remove_typing(typing)
            self.note(str(ex))
            self.finish_turn()
            return
        except Exception as ex:  # noqa: BLE001 — приложение не должно вылетать
            self.remove_typing(typing)
            self.note(f"Что-то пошло не так: {str(ex)[:150]}")
            self.finish_turn()
            return

        self.remove_typing(typing)
        if parsed.text:
            self.add_bubble(db.add_message("ai", parsed.text))
        for tag in parsed.stickers[:2]:
            st = ai_engine.pick_sticker(tag)
            if st:
                await asyncio.sleep(0.4)
                self.add_bubble(db.add_message("ai", tag, "sticker", st["path"]))
        if self.s.get("lore_enabled", True):
            for fact in parsed.lore:
                db.add_lore(fact)
        if parsed.rel_delta:
            db.change_closeness(parsed.rel_delta)
        if parsed.mode == "Парочка" and not is_minor(self.s) and db.get_closeness() >= 60:
            self.s["relationship"] = "Парочка"
            self.save()
            self.snack("Вы теперь пара 💞")
        self.finish_turn()

    def remove_typing(self, ctl: ft.Control) -> None:
        if ctl in self.msg_list.controls:
            self.msg_list.controls.remove(ctl)

    def finish_turn(self) -> None:
        self.busy = False
        self.status_text.value = "в сети"
        self.refresh_closeness()
        self.page.update()

    async def greet(self) -> None:
        """Приветствие в пустом чате."""
        if not self.s.get("api_key"):
            return
        db.add_message("user", "Привет!")
        self.reload_messages()
        self.page.update()
        await self.ai_turn()

    async def maybe_checkin(self) -> None:
        """Если собеседник давно молчит и включена адаптация — ИИ пишет первой."""
        if self.checked_in or not self.s.get("adaptive", True) or not self.s.get("disclaimer_accepted"):
            return
        self.checked_in = True
        last = db.get_messages(1)
        if not last:
            return
        hours = (time.time() - last[-1]["ts"]) / 3600
        if hours >= 6 and self.tab == 0:
            await self.ai_turn(checkin_hours=hours)

    # ------------------------------------------------------- повод написать
    async def show_ideas(self, e) -> None:
        if not self.s.get("api_key"):
            self.snack("Сначала введи API-ключ во вкладке «Профиль».", True)
            return
        col = ft.Column([ft.ProgressRing(color=PINK), ft.Text("Придумываю…", color=MUTED)],
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER, tight=True)
        dlg = ft.AlertDialog(bgcolor=SURFACE, title=ft.Text("Повод написать"), content=ft.Container(col, width=320),
                             actions=[ft.TextButton("Закрыть", on_click=lambda e: self.page.pop_dialog())])
        self.page.show_dialog(dlg)
        try:
            ideas = await asyncio.to_thread(ai_engine.ideas, self.s)
        except ai_engine.AIError as ex:
            col.controls = [ft.Text(str(ex), color=DANGER)]
            self.page.update()
            return
        except Exception as ex:  # noqa: BLE001
            col.controls = [ft.Text(f"Не получилось: {str(ex)[:120]}", color=DANGER)]
            self.page.update()
            return

        def use(text: str):
            def h(e):
                self.input.value = text
                self.page.pop_dialog()
                self.page.update()
            return h

        col.horizontal_alignment = ft.CrossAxisAlignment.STRETCH
        col.controls = [ft.ListTile(title=ft.Text(t, size=14), leading=ft.Icon(ft.Icons.CHAT, color=PINK, size=18),
                                    bgcolor=SURFACE2, shape=ft.RoundedRectangleBorder(radius=12), on_click=use(t))
                        for t in ideas] or [ft.Text("Идей нет, попробуй ещё раз.", color=MUTED)]
        self.page.update()

    # ------------------------------------------------------- меню чата
    def show_closeness(self, e) -> None:
        c = db.get_closeness()
        stage = ("Знакомые" if c < 30 else "Хорошие друзья" if c < 60 else "Очень близкие" if c < 85 else "Родные души")
        self.page.show_dialog(ft.AlertDialog(
            bgcolor=SURFACE, title=ft.Text("Шкала близости"),
            content=ft.Column([ft.Text(f"{c}/100 — {stage}", size=16, color=TEXT),
                               ft.ProgressBar(value=c / 100, color=PINK, bgcolor=SURFACE2, bar_height=8, border_radius=8),
                               ft.Text("Растёт от приятного общения и падает от грубости.", color=MUTED, size=12)],
                              tight=True, width=300),
            actions=[ft.TextButton("Ок", on_click=lambda e: self.page.pop_dialog())]))

    def show_lore(self, e=None) -> None:
        facts = db.get_lore(200)

        def remove(lid: int):
            def h(e):
                db.delete_lore(lid)
                self.page.pop_dialog()
                self.show_lore()
            return h

        items: list[ft.Control] = [
            ft.ListTile(title=ft.Text(f["fact"], size=13), trailing=ft.IconButton(ft.Icons.DELETE_OUTLINE, icon_color=DANGER, on_click=remove(f["id"])))
            for f in facts
        ] or [ft.Text("ИИ пока ничего не рассказывала о своей жизни.", color=MUTED)]
        self.page.show_dialog(ft.AlertDialog(
            bgcolor=SURFACE, title=ft.Text(f"Жизнь {self.s.get('ai_name', 'ИИ')}"),
            content=ft.Container(ft.Column(items, scroll=ft.ScrollMode.AUTO, tight=True), width=320, height=360),
            actions=[ft.TextButton("Закрыть", on_click=lambda e: self.page.pop_dialog())]))

    def confirm(self, title: str, text: str, on_yes) -> None:
        def yes(e):
            self.page.pop_dialog()
            on_yes()
        self.page.show_dialog(ft.AlertDialog(
            bgcolor=SURFACE, title=ft.Text(title), content=ft.Text(text, color=TEXT),
            actions=[ft.TextButton("Отмена", on_click=lambda e: self.page.pop_dialog()),
                     ft.TextButton("Да", on_click=yes, style=ft.ButtonStyle(color=DANGER))]))

    def confirm_clear(self, e) -> None:
        def do():
            db.clear_messages()
            self.reload_messages()
            self.page.update()
        self.confirm("Очистить историю?", "Все сообщения будут удалены. Память о жизни ИИ и близость сохранятся.", do)

    def confirm_reset(self, e) -> None:
        def do():
            db.reset_character()
            self.s["disclaimer_accepted"] = False
            self.save()
            self.reload_messages()
            self.refresh_closeness()
            self.disclaimer.visible = True
            self.page.update()
        self.confirm("Новый персонаж?", "Чат, память и близость будут полностью сброшены. "
                                        "Настройки личности и ключ останутся.", do)

    async def export_chat(self, e) -> None:
        data = await asyncio.to_thread(db.export_chat_json)
        try:
            path = await self.picker.save_file(
                dialog_title="Сохранить чат", file_name="ai_companion_chat.json",
                file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=["json"],
                src_bytes=data.encode("utf-8"))
            mobile = self.page.platform in (ft.PagePlatform.ANDROID, ft.PagePlatform.IOS)
            if path and not mobile:  # на ПК диалог возвращает путь, файл пишем сами
                Path(path).write_text(data, encoding="utf-8")
            if path or mobile:
                self.snack("Чат экспортирован ✅")
        except Exception as ex:  # noqa: BLE001
            self.snack(f"Экспорт не удался: {str(ex)[:120]}", True)

    async def import_chat(self, e) -> None:
        try:
            files = await self.picker.pick_files(
                dialog_title="Выбери файл экспорта", file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["json"], with_data=True)
            if not files:
                return
            f = files[0]
            if f.path and Path(f.path).exists():
                text = Path(f.path).read_text(encoding="utf-8")
            elif f.bytes:
                text = bytes(f.bytes).decode("utf-8")
            else:
                raise ValueError("Не удалось прочитать файл.")
            n = await asyncio.to_thread(db.import_chat_json, text)
            self.s = db.load_settings()
            self.reload_messages()
            self.refresh_closeness()
            self.snack(f"Импортировано сообщений: {n} ✅")
        except Exception as ex:  # noqa: BLE001
            self.snack(f"Импорт не удался: {str(ex)[:140]}", True)

    # ============================================================== ПРОФИЛЬ
    def page_scroll(self, title: str, controls: list[ft.Control]) -> ft.Control:
        return ft.Container(
            expand=True, bgcolor=BG,
            content=ft.Column([
                ft.Container(padding=ft.Padding.only(left=16, top=14, bottom=4),
                             content=ft.Text(title, size=22, weight=ft.FontWeight.BOLD, color=TEXT)),
                ft.ListView(controls, expand=True, spacing=12, padding=ft.Padding.symmetric(horizontal=12, vertical=8)),
            ], spacing=0, expand=True))

    def build_profile(self) -> ft.Control:
        s = self.s
        # ---- ключ ----
        key = self.field("API-ключ Gemini", s.get("api_key", ""), password=True, can_reveal_password=True)
        opts = list(MODEL_CHOICES)
        if s.get("model") and s["model"] not in [k for k, _ in opts]:
            opts.append((s["model"], s["model"]))

        def model_changed(e):
            s["model"] = e.control.value
            self.save()

        model = ft.Dropdown(value=s.get("model"), label="Модель Gemini", options=[ft.DropdownOption(key=k, text=t) for k, t in opts],
                            on_select=model_changed, border_radius=12, filled=True, bgcolor=SURFACE2)
        key_res = ft.Text("", size=13)

        async def check(e):
            key_res.value, key_res.color = "Проверяю…", MUTED
            self.page.update()
            ok, msg = await asyncio.to_thread(ai_engine.check_key, (key.value or "").strip(), (model.value or "").strip())
            key_res.value, key_res.color = msg, (CYAN if ok else DANGER)
            if ok:
                s["api_key"] = (key.value or "").strip()
                s["model"] = (model.value or "").strip() or s["model"]
                self.save()
            self.page.update()

        def save_key(e):
            s["api_key"] = (key.value or "").strip()
            s["model"] = (model.value or "").strip() or s["model"]
            self.save()
            self.snack("Сохранено")

        # ---- имена ----
        ai_name = self.field("Имя ИИ", s.get("ai_name", ""))
        user_name = self.field("Твоё имя", s.get("user_name", ""))

        def save_names(e):
            s["ai_name"] = (ai_name.value or "").strip() or "Лика"
            s["user_name"] = (user_name.value or "").strip()
            self.save()
            self.snack("Имена сохранены")

        # ---- аватарки ----
        def avatar_pick(who: str):
            async def h(e):
                files = await self.picker.pick_files(dialog_title="Выбери фото", file_type=ft.FilePickerFileType.IMAGE,
                                                     with_data=True)
                if not files:
                    return
                field = "ai_avatar" if who == "ai" else "user_avatar"
                old = s.get(field, "")
                s[field] = await self.import_picked(files[0], "avatars", f"{who}_")
                db.remove_asset(old)
                self.save()
                self.render_tab()
            return self.guarded(h)

        def avatar_reset(who: str):
            def h(e):
                field = "ai_avatar" if who == "ai" else "user_avatar"
                db.remove_asset(s.get(field, ""))
                s[field] = ""
                self.save()
                self.render_tab()
            return h

        avatars = ft.Row([
            ft.Column([self.avatar("ai", 32), ft.Text("ИИ", color=MUTED, size=12),
                       ft.Row([ft.IconButton(ft.Icons.PHOTO_LIBRARY, icon_color=CYAN, on_click=avatar_pick("ai"), tooltip="Выбрать фото"),
                               ft.IconButton(ft.Icons.RESTORE, icon_color=MUTED, on_click=avatar_reset("ai"), tooltip="Сбросить")], spacing=0)],
                      horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=2),
            ft.Column([self.avatar("user", 32), ft.Text("Ты", color=MUTED, size=12),
                       ft.Row([ft.IconButton(ft.Icons.PHOTO_LIBRARY, icon_color=CYAN, on_click=avatar_pick("user"), tooltip="Выбрать фото"),
                               ft.IconButton(ft.Icons.RESTORE, icon_color=MUTED, on_click=avatar_reset("user"), tooltip="Сбросить")], spacing=0)],
                      horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=2),
        ], alignment=ft.MainAxisAlignment.SPACE_EVENLY)

        # ---- шрифт ----
        font_label = ft.Text(f"Текущий: {Path(s['font']).name}" if s.get("font") else "Текущий: стандартный",
                             color=MUTED, size=12)

        @self.guarded
        async def pick_font(e):
            files = await self.picker.pick_files(dialog_title="Выбери файл шрифта (.ttf / .otf)",
                                                 file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=["ttf", "otf"])
            if not files:
                return
            old = s.get("font", "")
            s["font"] = await self.import_picked(files[0], "fonts", "font_")
            db.remove_asset(old)
            self.save()
            self.apply_theme()
            self.snack("Шрифт применён")
            self.render_tab()

        def reset_font(e):
            db.remove_asset(s.get("font", ""))
            s["font"] = ""
            self.save()
            self.page.fonts = {}
            self.apply_theme()
            self.render_tab()

        # ---- обои ----
        def set_wall(idx: int):
            def h(e):
                old = (s.get("wallpaper") or {}).get("src", "")
                if old:
                    db.remove_asset(old)
                s["wallpaper"] = {"type": "gradient", "idx": idx, "src": ""}
                self.save()
                self.render_tab()
            return h

        @self.guarded
        async def pick_wall(e):
            files = await self.picker.pick_files(dialog_title="Выбери обои", file_type=ft.FilePickerFileType.IMAGE,
                                                 with_data=True)
            if not files:
                return
            old = (s.get("wallpaper") or {}).get("src", "")
            rel = await self.import_picked(files[0], "wallpapers", "wp_")
            db.remove_asset(old)
            s["wallpaper"] = {"type": "image", "idx": 0, "src": rel}
            self.save()
            self.render_tab()

        wp = s.get("wallpaper") or {}
        swatches = ft.Row([
            ft.Container(
                width=54, height=54, border_radius=14, tooltip=name, on_click=set_wall(i),
                gradient=ft.LinearGradient(begin=ft.Alignment.TOP_CENTER, end=ft.Alignment.BOTTOM_CENTER, colors=cols),
                border=ft.Border.all(2.5, PINK if (wp.get("type") == "gradient" and wp.get("idx") == i) else "transparent"))
            for i, (name, cols) in enumerate(WALLPAPERS)], wrap=True, spacing=8, run_spacing=8)

        # ---- стикеры (сгруппированы по эмоциям, у каждого кнопки «изменить» / «удалить») ----
        stickers_col = ft.Column(spacing=14, tight=True)

        def tag_dialog(title: str, default_tag: str, on_ok):
            dd = ft.Dropdown(value=default_tag if default_tag in PRESET_TAGS else None, label="Эмоция",
                             options=[ft.DropdownOption(key=t, text=t) for t in PRESET_TAGS],
                             border_radius=12, filled=True, bgcolor=SURFACE2)
            custom = self.field("Или свой тег", default_tag if default_tag and default_tag not in PRESET_TAGS else "")

            async def ok(e):
                tag = (custom.value or "").strip().lower() or (dd.value or "")
                if not tag:
                    return
                self.page.pop_dialog()
                r = on_ok(tag)
                if asyncio.iscoroutine(r):
                    await r

            self.page.show_dialog(ft.AlertDialog(
                bgcolor=SURFACE, title=ft.Text(title),
                content=ft.Container(ft.Column([dd, custom], tight=True, spacing=12), width=320),
                actions=[ft.TextButton("Отмена", on_click=lambda e: self.page.pop_dialog()),
                         ft.TextButton("Готово", on_click=self.guarded(ok))]))

        def sticker_tile(st: dict) -> ft.Control:
            def rm(e):
                db.delete_sticker(st["id"])
                refresh_stickers()
                self.page.update()

            def edit(e):
                def apply(tag: str):
                    db.update_sticker_tag(st["id"], tag)
                    refresh_stickers()
                    self.page.update()
                tag_dialog("Изменить тег стикера", st["tag"], apply)

            im = self.pic(st["path"], width=64, height=64, fit=ft.BoxFit.CONTAIN) or ft.Icon(ft.Icons.BROKEN_IMAGE, color=MUTED)
            return ft.Column([
                ft.Container(im, width=76, height=76, bgcolor=SURFACE2, border_radius=14, padding=4,
                             alignment=ft.Alignment.CENTER),
                ft.Row([ft.IconButton(ft.Icons.EDIT_OUTLINED, icon_size=18, icon_color=CYAN, tooltip="Изменить тег", on_click=edit),
                        ft.IconButton(ft.Icons.DELETE_OUTLINE, icon_size=18, icon_color=DANGER, tooltip="Удалить", on_click=rm)],
                       spacing=0, alignment=ft.MainAxisAlignment.CENTER),
            ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=2, width=84)

        def refresh_stickers():
            stickers_col.controls.clear()
            groups: dict[str, list[dict]] = {}
            for st in db.get_stickers():
                groups.setdefault(st["tag"], []).append(st)
            for tag in sorted(groups):
                items = groups[tag]
                header = ft.Row([
                    ft.Container(ft.Text(tag, weight=ft.FontWeight.BOLD, color="#fff", size=13),
                                 gradient=ft.LinearGradient(colors=[PINK, PURPLE]), border_radius=12,
                                 padding=ft.Padding.symmetric(horizontal=12, vertical=4)),
                    ft.Text(f"{len(items)} шт.", color=MUTED, size=12, expand=True),
                    ft.IconButton(ft.Icons.ADD_PHOTO_ALTERNATE, icon_color=PINK, tooltip="Добавить в эту группу",
                                  on_click=lambda e, t=tag: self.page.run_task(add_stickers, t)),
                ])
                stickers_col.controls.append(ft.Column(
                    [header, ft.Row([sticker_tile(st) for st in items], wrap=True, spacing=8, run_spacing=4)], spacing=6))
            if not stickers_col.controls:
                stickers_col.controls.append(ft.Text("Стикеров пока нет. Добавь картинки и дай им теги эмоций.",
                                                     color=MUTED, size=12))

        @self.guarded
        async def add_stickers(preset=None):
            if not isinstance(preset, str):
                preset = None
            files = await self.picker.pick_files(dialog_title="Выбери стикеры", file_type=ft.FilePickerFileType.IMAGE,
                                                 allow_multiple=True, with_data=True)
            if not files:
                return

            async def add_all(tag: str):
                for f in files:
                    rel = await self.import_picked(f, "stickers", "st_")
                    db.add_sticker(rel, tag)
                refresh_stickers()
                self.page.update()

            if preset:
                await add_all(preset)
            else:
                tag_dialog(f"Тег для стикеров ({len(files)} шт.)", PRESET_TAGS[0], add_all)

        refresh_stickers()

        return self.page_scroll("Профиль", [
            self.card("API и модель", [key, model,
                                       ft.Row([self.neon_button("Проверить ключ", check, ft.Icons.VERIFIED, CYAN, expand=True),
                                               self.neon_button("Сохранить", save_key, ft.Icons.SAVE, PURPLE, expand=True)], spacing=8),
                                       key_res], ft.Icons.KEY),
            self.card("Имена", [ai_name, user_name, self.neon_button("Сохранить имена", save_names, ft.Icons.SAVE)], ft.Icons.BADGE),
            self.card("Аватарки", [avatars], ft.Icons.FACE),
            self.card("Шрифт интерфейса", [
                ft.Text("Загрузи свой .ttf/.otf — он применится ко всему приложению.", color=MUTED, size=12), font_label,
                ft.Row([self.neon_button("Загрузить шрифт", pick_font, ft.Icons.FONT_DOWNLOAD, PURPLE, expand=True),
                        ft.OutlinedButton("Сбросить", on_click=reset_font)], spacing=8)], ft.Icons.TEXT_FIELDS),
            self.card("Стиль пузырей", [
                ft.Dropdown(value=s.get("bubble_style", "decor"), label="Оформление сообщений",
                            options=[ft.DropdownOption(key="decor", text="Декоративные (по умолчанию)"),
                                     ft.DropdownOption(key="neon", text="Простой неон")],
                            on_select=lambda e: (s.__setitem__("bubble_style", e.control.value), self.save()),
                            border_radius=12, filled=True, bgcolor=SURFACE2),
                ft.Text("Фиолетовые пузыри у ИИ, оранжевые у тебя, с эмодзи-украшениями по углам. "
                        "Изменение применится при возврате в чат.", color=MUTED, size=12)], ft.Icons.CHAT_BUBBLE),
            self.card("Обои чата", [swatches,
                                    self.neon_button("Своя картинка", pick_wall, ft.Icons.WALLPAPER, PURPLE)], ft.Icons.WALLPAPER),
            self.card("Пак стикеров", [stickers_col,
                                       self.neon_button("Добавить стикеры", add_stickers, ft.Icons.ADD_PHOTO_ALTERNATE, PINK),
                                       ft.Text("ИИ сама отправит стикер с нужным тегом, когда захочет выразить эмоцию.",
                                               color=MUTED, size=12)], ft.Icons.EMOJI_EMOTIONS),
            self.card("Данные", [
                ft.Row([self.neon_button("Экспорт", self.export_chat, ft.Icons.UPLOAD_FILE, CYAN, expand=True),
                        self.neon_button("Импорт", self.import_chat, ft.Icons.DOWNLOAD, PURPLE, expand=True)], spacing=8)],
                ft.Icons.STORAGE),
            ft.Container(height=12),
        ])

    # ============================================================== НАСТРОЙКИ ИИ
    def build_ai_settings(self) -> ft.Control:
        s = self.s
        minor = is_minor(s)

        def dropdown(label: str, opts: list[str], key: str, after=None, disabled: bool = False) -> ft.Dropdown:
            def ch(e):
                s[key] = e.control.value
                if after:
                    after()
                self.save()
            return ft.Dropdown(value=s.get(key), label=label, options=[ft.DropdownOption(key=o, text=o) for o in opts],
                               on_select=ch, border_radius=12, filled=True, bgcolor=SURFACE2, disabled=disabled)

        def slider(key: str, lo: int, hi: int, fmt, disabled: bool = False, after=None):
            lbl = ft.Text(fmt(int(s.get(key, lo))), color=CYAN, size=13)

            def ch(e):
                s[key] = int(e.control.value)
                lbl.value = fmt(s[key])
                if after:
                    after()
                self.save()
                lbl.update()
            sl = ft.Slider(value=int(s.get(key, lo)), min=lo, max=hi, divisions=hi - lo, on_change=ch,
                           active_color=PINK, disabled=disabled)
            return lbl, sl

        # возраст (может блокировать флирт и отношения)
        def age_changed():
            self.save()
            self.render_tab()

        def age_after():
            if is_minor(s):
                s["flirt"] = 0
                s["relationship"] = "Друзья"

        age_lbl, age_sl = slider("age", 14, 30, lambda v: f"{v} лет", after=age_after)
        age_sl.on_change_end = lambda e: age_changed()

        flirt_lbl, flirt_sl = slider("flirt", 0, 100, lambda v: "Без пошлости" if v == 0 else f"{v}%", disabled=minor)
        sass_lbl, sass_sl = slider("sass", 0, 100, lambda v: "Максимально милая" if v < 10 else f"{v}%")

        def rel_after():
            c = db.get_closeness()
            if s["relationship"] == "Симпатия" and c < 35:
                db.set_closeness(35)
            elif s["relationship"] == "Парочка" and c < 70:
                db.set_closeness(70)
            self.save()
            self.render_tab()

        rel_opts = ["Друзья"] if minor else REL_LIST
        rel_dd = dropdown("Режим отношений", rel_opts, "relationship", after=rel_after, disabled=minor)

        def sw(key: str, label: str):
            def ch(e):
                s[key] = bool(e.control.value)
                self.save()
            return ft.Switch(label=label, value=bool(s.get(key)), on_change=ch, active_color=PINK)

        c = db.get_closeness()
        warn = ft.Container(
            visible=minor, bgcolor=ft.Colors.with_opacity(0.2, DANGER), border_radius=12, padding=10,
            content=ft.Text("Возраст до 18: флирт и романтика заблокированы (0%), доступен только режим «Друзья».",
                            color="#FFB3C1", size=12))

        return self.page_scroll("Настройки ИИ", [
            self.card("Характер", [dropdown("Психотип", PSY_LIST, "psychotype")], ft.Icons.MOOD),
            self.card("Возраст и зрелость", [ft.Row([age_lbl]), age_sl,
                                              ft.Text("Меняет стиль речи, сленг и темы разговора.", color=MUTED, size=12), warn],
                      ft.Icons.CAKE),
            self.card("Флирт / пошлость", [ft.Row([flirt_lbl]), flirt_sl,
                                           ft.Text("0% — невинная дружба, 100% — максимум флирта и дерзких намёков "
                                                   "(без откровенного контента).", color=MUTED, size=12)], ft.Icons.FAVORITE_BORDER),
            self.card("Дерзость", [ft.Row([sass_lbl]), sass_sl,
                                   ft.Text("От мягкой и милой до колкой и с характером.", color=MUTED, size=12)], ft.Icons.BOLT),
            self.card("Чувство юмора", [dropdown("Понимание юмора", HUMOR_LIST, "humor")], ft.Icons.SENTIMENT_VERY_SATISFIED),
            self.card("Отношения", [rel_dd,
                                    ft.Text(f"Близость: {c}/100", color=TEXT, size=13),
                                    ft.ProgressBar(value=c / 100, color=PINK, bgcolor=SURFACE2, bar_height=8, border_radius=8),
                                    ft.Text("Растёт от приятного общения, падает от грубости. При высокой близости "
                                            "она может сама предложить встречаться.", color=MUTED, size=12)], ft.Icons.FAVORITE),
            self.card("Поведение", [
                sw("adaptive", "Автоадаптация к настроению"),
                ft.Text("Поддержит, если грустно; подыграет, если весело; спросит «как дела», если ты пропал.",
                        color=MUTED, size=12),
                sw("lore_enabled", "«Своя жизнь» (лор-память)"),
                ft.Text("ИИ придумывает факты о своей жизни и помнит их, чтобы не противоречить себе.",
                        color=MUTED, size=12),
                ft.OutlinedButton("Посмотреть память ИИ", icon=ft.Icons.AUTO_STORIES, on_click=self.show_lore)],
                ft.Icons.TUNE),
            ft.Container(height=12),
        ])


# ----------------------------------------------------------------------------
async def main(page: ft.Page) -> None:
    page.title = "AI Companion"
    page.theme_mode = ft.ThemeMode.DARK
    page.bgcolor = BG
    page.padding = 0
    page.spacing = 0
    app = App(page)
    try:
        await app.show_splash()
    except Exception as ex:  # noqa: BLE001 — показываем ошибку вместо белого экрана
        page.clean()
        page.add(ft.SafeArea(ft.Container(padding=24, content=ft.Text(f"Ошибка запуска: {ex}", color=DANGER))))
        page.update()


if __name__ == "__main__":
    ft.run(main, assets_dir=str(db.ASSETS_DIR))
