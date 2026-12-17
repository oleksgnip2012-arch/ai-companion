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

PRESET_TAGS = ["смех", "грусть", "любовь", "злость", "флирт", "удивление", "обида", "радость"]
REACTIONS = ["❤️", "😂", "👍", "😢", "🔥"]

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
        page.services.append(self.picker)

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

    def avatar(self, who: str, radius: int = 18) -> ft.Control:
        """Аватар ИИ или пользователя (картинка или буква на градиенте)."""
        src = self.s.get("ai_avatar" if who == "ai" else "user_avatar") or ""
        name = self.s.get("ai_name") if who == "ai" else (self.s.get("user_name") or "Я")
        if src and (db.ASSETS_DIR / src).exists():
            return ft.CircleAvatar(foreground_image_src=src, radius=radius, bgcolor=SURFACE2)
        return ft.Container(
            width=radius * 2, height=radius * 2, border_radius=radius,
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
        wp = self.s.get("wallpaper") or {}
        if wp.get("type") == "image" and wp.get("src") and (db.ASSETS_DIR / wp["src"]).exists():
            return ft.Stack([
                ft.Image(src=wp["src"], fit=ft.BoxFit.COVER, expand=True),
                ft.Container(expand=True, bgcolor=ft.Colors.with_opacity(0.5, "#000000")),
            ], expand=True)
        idx = int(wp.get("idx", 0)) % len(WALLPAPERS)
        return ft.Container(expand=True, gradient=ft.LinearGradient(
            begin=ft.Alignment.TOP_CENTER, end=ft.Alignment.BOTTOM_CENTER, colors=WALLPAPERS[idx][1]))

    def build_chat(self) -> ft.Control:
        self.msg_list = ft.ListView(expand=True, spacing=6, padding=ft.Padding.symmetric(horizontal=10, vertical=8),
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

        header = ft.Container(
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

        input_bar = ft.Container(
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
            expand=True, visible=not self.s.get("disclaimer_accepted"),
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
            ft.Column([header, self.msg_list, input_bar], spacing=0, expand=True),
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
        msgs = db.get_messages()
        if not msgs:
            self.msg_list.controls.append(ft.Container(
                alignment=ft.Alignment.CENTER, padding=40,
                content=ft.Text("Здесь пока пусто. Напиши первое сообщение 💬", color=MUTED, text_align=ft.TextAlign.CENTER)))
        for m in msgs:
            self.msg_list.controls.append(self.bubble(m))

    def bubble(self, m: dict) -> ft.Control:
        mine = m["role"] == "user"
        kind = m["kind"]
        inner: list[ft.Control] = []

        if kind == "sticker" and m["media"] and (db.ASSETS_DIR / m["media"]).exists():
            inner.append(ft.Image(src=m["media"], width=140, height=140, fit=ft.BoxFit.CONTAIN))
        elif kind == "image" and m["media"] and (db.ASSETS_DIR / m["media"]).exists():
            inner.append(ft.Image(src=m["media"], width=220, border_radius=12, fit=ft.BoxFit.COVER))
        elif kind == "video":
            inner.append(ft.Container(
                width=220, height=70, border_radius=12, bgcolor=ft.Colors.with_opacity(0.25, "#000"),
                content=ft.Row([ft.Icon(ft.Icons.PLAY_CIRCLE_FILL, color="#fff", size=34),
                                ft.Text("Видео отправлено", color="#fff", size=13)],
                               alignment=ft.MainAxisAlignment.CENTER)))
        if m["content"] and kind != "sticker":
            inner.append(ft.Text(m["content"], color="#fff" if mine else TEXT, size=15, selectable=True))

        foot = [ft.Text(hhmm(m["ts"]), size=10, color=ft.Colors.with_opacity(0.7, "#fff" if mine else MUTED))]
        if m["edited"]:
            foot.insert(0, ft.Text("изм.", size=10, italic=True, color=MUTED))
        if m["reaction"]:
            foot.insert(0, ft.Text(m["reaction"], size=13))
        inner.append(ft.Row(foot, spacing=6, alignment=ft.MainAxisAlignment.END, tight=True))

        is_sticker = kind == "sticker"
        box = ft.Container(
            content=ft.Column(inner, spacing=4, tight=True, horizontal_alignment=ft.CrossAxisAlignment.START),
            padding=0 if is_sticker else ft.Padding.symmetric(horizontal=12, vertical=8),
            border_radius=ft.BorderRadius(18, 18, 4 if mine else 18, 18 if mine else 4),
            gradient=None if (is_sticker or not mine) else ft.LinearGradient(
                begin=ft.Alignment.TOP_LEFT, end=ft.Alignment.BOTTOM_RIGHT, colors=[PINK, PURPLE]),
            bgcolor=None if (is_sticker or mine) else ft.Colors.with_opacity(0.92, SURFACE2),
            border=None if (is_sticker or mine) else ft.Border.all(1, ft.Colors.with_opacity(0.35, CYAN)),
            on_long_press=lambda e, mm=m: self.show_msg_actions(mm),
            margin=ft.Margin.only(left=0 if not mine else 40, right=40 if not mine else 0),
        )
        row: list[ft.Control] = [] if mine else [self.avatar("ai", 14)]
        # expand=True + alignment: контейнер занимает всю ширину, а сам баббл ужимается по тексту и переносит строки
        row.append(ft.Container(content=box, expand=True,
                                alignment=ft.Alignment.CENTER_RIGHT if mine else ft.Alignment.CENTER_LEFT))
        return ft.Row(row, alignment=ft.MainAxisAlignment.END if mine else ft.MainAxisAlignment.START,
                      vertical_alignment=ft.CrossAxisAlignment.END, spacing=6)

    def note(self, text: str) -> None:
        """Системная заметка в ленте (не сохраняется и не уходит в модель)."""
        self.msg_list.controls.append(ft.Container(
            alignment=ft.Alignment.CENTER, padding=ft.Padding.symmetric(vertical=4),
            content=ft.Container(bgcolor=ft.Colors.with_opacity(0.85, "#3A0F1E"), border_radius=12,
                                 padding=ft.Padding.symmetric(horizontal=12, vertical=6),
                                 content=ft.Text(text, size=12, color="#FFB3C1", text_align=ft.TextAlign.CENTER))))
        self.page.update()

    def add_bubble(self, m: dict) -> None:
        # убираем заглушку «пусто»
        if self.msg_list.controls and not isinstance(self.msg_list.controls[0], ft.Row) \
                and len(db.get_messages(2)) <= 1:
            self.msg_list.controls.clear()
        self.msg_list.controls.append(self.bubble(m))
        self.page.update()

    # ------------------------------------------------------- действия над сообщением
    def show_msg_actions(self, m: dict) -> None:
        def react(emoji: str):
            def handler(e):
                new = "" if m["reaction"] == emoji else emoji
                db.update_message(m["id"], reaction=new)
                self.page.pop_dialog()
                self.reload_messages()
                self.page.update()
            return handler

        def edit(e):
            self.page.pop_dialog()
            self.edit_message(m)

        def delete(e):
            db.delete_message(m["id"])
            self.page.pop_dialog()
            self.reload_messages()
            self.page.update()

        reactions = ft.Row(
            [ft.TextButton(r, on_click=react(r), style=ft.ButtonStyle(
                bgcolor=ft.Colors.with_opacity(0.4, PINK) if m["reaction"] == r else None)) for r in REACTIONS],
            alignment=ft.MainAxisAlignment.CENTER, wrap=True)
        actions: list[ft.Control] = [reactions]
        if m["kind"] == "text":
            actions.append(ft.ListTile(leading=ft.Icon(ft.Icons.EDIT, color=CYAN), title=ft.Text("Редактировать"), on_click=edit))
        actions.append(ft.ListTile(leading=ft.Icon(ft.Icons.DELETE, color=DANGER), title=ft.Text("Удалить"), on_click=delete))
        self.page.show_dialog(ft.AlertDialog(
            bgcolor=SURFACE, title=ft.Text("Сообщение"),
            content=ft.Column(actions, tight=True, width=300),
            actions=[ft.TextButton("Закрыть", on_click=lambda e: self.page.pop_dialog())]))

    def edit_message(self, m: dict) -> None:
        tf = self.field("Текст сообщения", m["content"], multiline=True, max_lines=6)

        def ok(e):
            text = (tf.value or "").strip()
            if text:
                db.update_message(m["id"], content=text, edited=1)
            self.page.pop_dialog()
            self.reload_messages()
            self.page.update()

        self.page.show_dialog(ft.AlertDialog(
            bgcolor=SURFACE, title=ft.Text("Редактирование"), content=ft.Container(tf, width=320),
            actions=[ft.TextButton("Отмена", on_click=lambda e: self.page.pop_dialog()),
                     ft.TextButton("Сохранить", on_click=ok)]))

    # --------------------------------------------------------- вложения
    async def pick_attachment(self, e) -> None:
        try:
            files = await self.picker.pick_files(dialog_title="Фото или видео", file_type=ft.FilePickerFileType.MEDIA)
        except Exception as ex:  # noqa: BLE001
            self.snack(f"Не удалось открыть галерею: {ex}", True)
            return
        if not files:
            return
        f = files[0]
        src = f.path
        kind = ai_engine.media_kind(f.name or src or "")
        if not src or not kind:
            self.snack("Поддерживаются только фото и видео.", True)
            return
        try:
            rel = await asyncio.to_thread(db.import_file, src, "media", "m_")
        except OSError as ex:
            self.snack(f"Не удалось прочитать файл: {ex}", True)
            return
        self.pending = {"rel": rel, "abs": str(db.ASSETS_DIR / rel), "kind": kind}
        self.render_attachment()

    def render_attachment(self) -> None:
        if not self.pending:
            self.attach_row.visible = False
        else:
            kind = self.pending["kind"]
            preview = (ft.Image(src=self.pending["rel"], width=48, height=48, border_radius=8, fit=ft.BoxFit.COVER)
                       if kind == "image" else ft.Icon(ft.Icons.VIDEOCAM, color=CYAN, size=32))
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

    async def ai_turn(self, attachment: dict | None = None, checkin_hours: float | None = None) -> None:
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
                    {"path": attachment["abs"], "kind": attachment["kind"]} if attachment else None)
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
        model = self.field("Модель", s.get("model", ""), hint_text="например gemini-3.8-flash")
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
                files = await self.picker.pick_files(dialog_title="Выбери фото", file_type=ft.FilePickerFileType.IMAGE)
                if not files or not files[0].path:
                    return
                field = "ai_avatar" if who == "ai" else "user_avatar"
                old = s.get(field, "")
                s[field] = await asyncio.to_thread(db.import_file, files[0].path, "avatars", f"{who}_")
                db.remove_asset(old)
                self.save()
                self.render_tab()
            return h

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

        async def pick_font(e):
            files = await self.picker.pick_files(dialog_title="Выбери файл шрифта (.ttf / .otf)",
                                                 file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=["ttf", "otf"])
            if not files or not files[0].path:
                return
            old = s.get("font", "")
            s["font"] = await asyncio.to_thread(db.import_file, files[0].path, "fonts", "font_")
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

        async def pick_wall(e):
            files = await self.picker.pick_files(dialog_title="Выбери обои", file_type=ft.FilePickerFileType.IMAGE)
            if not files or not files[0].path:
                return
            old = (s.get("wallpaper") or {}).get("src", "")
            rel = await asyncio.to_thread(db.import_file, files[0].path, "wallpapers", "wp_")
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

        # ---- стикеры ----
        stickers_col = ft.Column(spacing=6, tight=True)

        def refresh_stickers():
            stickers_col.controls.clear()
            for st in db.get_stickers():
                def rm(e, sid=st["id"]):
                    db.delete_sticker(sid)
                    refresh_stickers()
                    self.page.update()
                stickers_col.controls.append(ft.Row([
                    ft.Image(src=st["path"], width=44, height=44, fit=ft.BoxFit.CONTAIN),
                    ft.Container(ft.Text(st["tag"], color=TEXT), bgcolor=SURFACE2, border_radius=10,
                                 padding=ft.Padding.symmetric(horizontal=10, vertical=4), expand=True),
                    ft.IconButton(ft.Icons.DELETE_OUTLINE, icon_color=DANGER, on_click=rm)], spacing=8))
            if not stickers_col.controls:
                stickers_col.controls.append(ft.Text("Стикеров пока нет. Добавь картинки и дай им теги эмоций.",
                                                     color=MUTED, size=12))

        async def add_stickers(e):
            files = await self.picker.pick_files(dialog_title="Выбери стикеры", file_type=ft.FilePickerFileType.IMAGE,
                                                 allow_multiple=True)
            paths = [f.path for f in (files or []) if f.path]
            if not paths:
                return
            dd = ft.Dropdown(value=PRESET_TAGS[0], label="Эмоция", options=[ft.DropdownOption(key=t, text=t) for t in PRESET_TAGS],
                             border_radius=12, filled=True, bgcolor=SURFACE2)
            custom = self.field("Или свой тег (необязательно)")

            async def ok(e):
                tag = (custom.value or "").strip().lower() or (dd.value or PRESET_TAGS[0])
                self.page.pop_dialog()
                for pth in paths:
                    rel = await asyncio.to_thread(db.import_file, pth, "stickers", "st_")
                    db.add_sticker(rel, tag)
                refresh_stickers()
                self.page.update()

            self.page.show_dialog(ft.AlertDialog(
                bgcolor=SURFACE, title=ft.Text(f"Тег для стикеров ({len(paths)} шт.)"),
                content=ft.Container(ft.Column([dd, custom], tight=True, spacing=12), width=320),
                actions=[ft.TextButton("Отмена", on_click=lambda e: self.page.pop_dialog()),
                         ft.TextButton("Добавить", on_click=ok)]))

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
