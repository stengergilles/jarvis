from __future__ import annotations

import os

# Kivy interprète sys.argv à l'import ; on réserve les arguments à argparse.
os.environ.setdefault("KIVY_NO_ARGS", "1")

import json
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.graphics import Color, Line, Rectangle, RoundedRectangle
from kivy.metrics import dp
from kivy.properties import ListProperty
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.modalview import ModalView
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget

from .. import __version__
from .. import export as export_tools
from ..api_llm import OpenAICompatClient
from ..commands import CommandResult, CommandSpec
from ..config import Config, config_write_path, load_config
from ..env import EnvInfo
from ..links import SourceLink, extract_source_links, open_external_url
from ..llm_settings import (
    DEFAULT_OPENROUTER_BASE,
    apply_model_settings,
)
from ..safety import ApprovalRequest
from ..session import JarvisSession

BG = (0.035, 0.045, 0.065, 1)
PANEL = (0.075, 0.09, 0.12, 1)
USER_BG = (0.08, 0.42, 0.32, 1)
BOT_BG = (0.11, 0.13, 0.17, 1)
TEXT = (0.94, 0.96, 0.98, 1)
MUTED = (0.62, 0.69, 0.76, 1)
ACCENT = (0.20, 0.78, 0.55, 1)
DANGER = (0.92, 0.32, 0.32, 1)


def _button(text: str, *, color=(0.15, 0.19, 0.25, 1), font_size: float = 14):
    return Button(
        text=text,
        size_hint=(None, 1),
        width=max(dp(64), len(text) * dp(8) + dp(22)),
        font_size=dp(font_size),
        color=TEXT,
        background_normal="",
        background_color=color,
    )


class RoundedBox(BoxLayout):
    bg_color = ListProperty(list(BOT_BG))

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        with self.canvas.before:
            Color(*self.bg_color)
            self._rect = RoundedRectangle(radius=[dp(14)])
        self.bind(pos=self._update_rect, size=self._update_rect)

    def _update_rect(self, *_args):
        self._rect.pos = self.pos
        self._rect.size = self.size


class BusyBar(Widget):
    """Fine barre animée indiquant qu'un travail est en cours."""

    def __init__(self, **kwargs):
        super().__init__(size_hint_y=None, height=dp(4), opacity=0, **kwargs)
        self._phase = 0.0
        self._event = None
        with self.canvas:
            Color(*PANEL)
            self._background = Rectangle()
            Color(*ACCENT)
            self._runner = RoundedRectangle(radius=[dp(2)])
        self.bind(pos=self._sync, size=self._sync)

    def _sync(self, *_args):
        self._background.pos = self.pos
        self._background.size = self.size
        runner_width = max(dp(10), self.width * 0.28)
        self._runner.size = (runner_width, self.height)
        self._runner.pos = (
            self.x + (max(0, self.width - runner_width) * self._phase),
            self.y,
        )

    def _tick(self, dt: float):
        self._phase = (self._phase + dt * 0.65) % 1.0
        self._sync()

    def start(self) -> None:
        self.opacity = 1
        if self._event is None:
            self._event = Clock.schedule_interval(self._tick, 1.0 / 60.0)

    def stop(self) -> None:
        if self._event is not None:
            self._event.cancel()
            self._event = None
        self.opacity = 0


class HeaderIcon(Button):
    """Petit bouton-icône dessiné, indépendant des polices Unicode."""

    def __init__(self, kind: str, **kwargs):
        super().__init__(
            text="",
            size_hint=(None, 1),
            width=dp(42),
            background_normal="",
            background_color=(0.12, 0.15, 0.20, 1),
            **kwargs,
        )
        self.kind = kind
        with self.canvas.after:
            Color(*ACCENT)
            self._line = Line(width=dp(1.8))
            self._line2 = Line(width=dp(1.8))
        self.bind(pos=self._sync, size=self._sync)

    def _sync(self, *_args) -> None:
        x, y = self.pos
        width, height = self.size
        self._line2.points = []
        if self.kind == "menu":
            points = []
            for fraction in (0.64, 0.50, 0.36):
                points.extend(
                    [
                        x + width * 0.30,
                        y + height * fraction,
                        x + width * 0.70,
                        y + height * fraction,
                    ]
                )
            self._line.points = points
        elif self.kind == "down":
            self._line.points = [
                x + width * 0.30,
                y + height * 0.58,
                x + width * 0.50,
                y + height * 0.38,
                x + width * 0.70,
                y + height * 0.58,
            ]
        elif self.kind == "tune":
            # Curseurs : deux rails horizontaux et un axe central.
            self._line.points = [
                x + width * 0.26,
                y + height * 0.66,
                x + width * 0.74,
                y + height * 0.66,
                x + width * 0.26,
                y + height * 0.34,
                x + width * 0.74,
                y + height * 0.34,
            ]
            self._line2.points = [
                x + width * 0.50,
                y + height * 0.76,
                x + width * 0.50,
                y + height * 0.24,
            ]
        elif self.kind == "copy":
            # Deux feuilles décalées, dessinées uniquement avec des lignes
            # pour rester indépendant des polices Unicode de l'APK.
            left = x + width * 0.28
            right = x + width * 0.68
            bottom = y + height * 0.30
            top = y + height * 0.68
            self._line.points = [
                left,
                top,
                right,
                top,
                right,
                bottom,
                left,
                bottom,
                left,
                top,
            ]
            offset = min(width, height) * 0.12
            self._line2.points = [
                left + offset,
                top + offset,
                right + offset,
                top + offset,
                right + offset,
                bottom + offset,
                left + offset,
                bottom + offset,
                left + offset,
                top + offset,
            ]


class BubbleLabel(Label):
    def __init__(self, text: str, **kwargs):
        super().__init__(
            text=text,
            markup=False,
            halign="left",
            valign="top",
            color=TEXT,
            size_hint_y=None,
            height=dp(24),
            text_size=(dp(200), None),
            **kwargs,
        )
        self.bind(width=self._update_text_size)
        self.bind(texture_size=self._update_height)

    def _update_text_size(self, *_args):
        self.text_size = (max(dp(40), self.width - dp(22)), None)

    def _update_height(self, *_args):
        self.height = max(dp(24), self.texture_size[1] + dp(2))


class SourcePopup(ModalView):
    def __init__(self, sources: list[SourceLink], **kwargs):
        super().__init__(
            size_hint=(0.9, 0.62),
            auto_dismiss=True,
            background_color=(0.05, 0.06, 0.09, 0.96),
            **kwargs,
        )
        root = BoxLayout(
            orientation="vertical",
            padding=dp(12),
            spacing=dp(8),
        )
        root.add_widget(
            Label(
                text="Sources",
                color=TEXT,
                font_size=dp(14),
                size_hint_y=None,
                height=dp(28),
            )
        )
        scroll = ScrollView()
        content = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            spacing=dp(6),
        )
        content.bind(minimum_height=content.setter("height"))
        for link in sources:
            title = link.title.strip()
            if len(title) > 80:
                title = title[:77] + "..."
            label = link.label.strip()
            text = f"{title}\n{label}" if title else label
            button = Button(
                text=text,
                font_size=dp(10),
                halign="left",
                valign="middle",
                size_hint_y=None,
                height=dp(60),
            )
            button.bind(
                width=lambda instance, width: setattr(
                    instance, "text_size", (width - dp(16), None)
                )
            )
            button.bind(
                on_release=lambda _button, target=link.url: self._open(target)
            )
            content.add_widget(button)
        scroll.add_widget(content)
        root.add_widget(scroll)
        self.add_widget(root)

    def _open(self, url: str) -> None:
        open_external_url(url)
        self.dismiss()


class SourceBar(Button):
    def __init__(self, sources: list[SourceLink], **kwargs):
        super().__init__(
            text=f"Sources ({len(sources)})",
            font_size=dp(10),
            size_hint_y=None,
            height=dp(28),
            background_color=(0.16, 0.24, 0.30, 1),
            **kwargs,
        )
        self.sources = sources

    def on_release(self, *_args) -> None:
        SourcePopup(self.sources).open()


class ChatBubble(BoxLayout):
    def __init__(
        self,
        text: str,
        role: str = "assistant",
        sources: list[SourceLink] | None = None,
        **kwargs,
    ):
        super().__init__(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(40),
            spacing=dp(6),
            **kwargs,
        )
        self.role = role
        self.text = text
        self.sources = list(sources or [])
        self.on_copy = None
        self._copy_event = None
        self.label = BubbleLabel(text)
        self.label.bind(
            on_touch_down=self._copy_touch_down,
            on_touch_move=self._copy_touch_cancel,
            on_touch_up=self._copy_touch_up,
        )
        color = USER_BG if role == "user" else BOT_BG
        self.bubble = RoundedBox(
            orientation="vertical",
            size_hint=(0.84, None),
            height=dp(44),
            padding=[dp(10), dp(7), dp(10), dp(7)],
            bg_color=list(color),
        )
        self.bubble.add_widget(self.label)
        self.source_bar: SourceBar | None = None
        if sources:
            self.source_bar = SourceBar(sources)
            self.bubble.add_widget(self.source_bar)
            self.source_bar.bind(height=self._sync_height)
        self.bubble.bind(height=self._sync_height)
        self.label.bind(height=self._sync_height)
        if role == "user":
            self.add_widget(Widget(size_hint_x=0.16))
            self.add_widget(self.bubble)
        else:
            self.add_widget(self.bubble)
            self.add_widget(Widget(size_hint_x=0.16))
        self._sync_height()

    def _copy_touch_down(self, _label, touch):
        if not self.collide_point(*touch.pos):
            return False
        self._copy_touch_cancel()
        self._copy_event = Clock.schedule_once(self._copy_fire, 0.6)
        return False

    def _copy_touch_cancel(self, *_args):
        if self._copy_event is not None:
            self._copy_event.cancel()
            self._copy_event = None

    def _copy_touch_up(self, _label, _touch):
        self._copy_touch_cancel()
        return False

    def _copy_fire(self, *_args):
        self._copy_event = None
        if self.on_copy is not None:
            self.on_copy(self)

    def _sync_height(self, *_args):
        extra = self.source_bar.height + dp(4) if self.source_bar else 0
        self.bubble.height = self.label.height + extra + dp(14)
        self.height = self.bubble.height


class ConfirmModal(ModalView):
    def __init__(self, request: ApprovalRequest, on_answer, **kwargs):
        super().__init__(
            size_hint=(0.92, None),
            height=dp(340),
            auto_dismiss=False,
            background_color=(0.05, 0.06, 0.09, 0.94),
            **kwargs,
        )
        self._on_answer = on_answer
        self._answered = False
        root = BoxLayout(orientation="vertical", padding=dp(18), spacing=dp(10))
        title = "Action dangereuse" if request.dangerous else "Confirmation"
        color = DANGER if request.dangerous else ACCENT
        root.add_widget(
            Label(
                text=title,
                color=color,
                bold=True,
                font_size=dp(20),
                size_hint_y=None,
                height=dp(30),
            )
        )
        reason = request.reason or request.tool
        root.add_widget(
            Label(
                text=f"{request.tool} — {reason}",
                color=TEXT,
                size_hint_y=None,
                height=dp(28),
            )
        )
        pretty = json.dumps(request.args, ensure_ascii=False, indent=2)
        args = Label(
            text=pretty[:2200],
            color=MUTED,
            font_size=dp(11),
            halign="left",
            valign="top",
            text_size=(dp(320), None),
            size_hint_y=None,
            height=dp(150),
        )
        args.bind(width=lambda *_: setattr(args, "text_size", (args.width, None)))
        args.bind(texture_size=lambda *_: setattr(args, "height", min(dp(180), args.texture_size[1])))
        root.add_widget(args)
        row = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(10))
        cancel = Button(
            text="Annuler",
            background_normal="",
            background_color=(0.16, 0.18, 0.22, 1),
            color=TEXT,
        )
        confirm = Button(
            text="Confirmer",
            background_normal="",
            background_color=DANGER if request.dangerous else USER_BG,
            color=TEXT,
        )
        cancel.bind(on_release=lambda *_: self._answer(False))
        confirm.bind(on_release=lambda *_: self._answer(True))
        row.add_widget(cancel)
        row.add_widget(confirm)
        root.add_widget(row)
        self.add_widget(root)
        self.bind(on_dismiss=lambda *_: self._answer(False))

    def _answer(self, value: bool) -> None:
        if self._answered:
            return
        self._answered = True
        self._on_answer(value)
        self.dismiss()


class CommandPrompt(ModalView):
    def __init__(self, spec: CommandSpec, on_submit, **kwargs):
        super().__init__(
            size_hint=(0.9, None),
            height=dp(220),
            auto_dismiss=True,
            background_color=(0.05, 0.06, 0.09, 0.94),
            **kwargs,
        )
        self._on_submit = on_submit
        root = BoxLayout(orientation="vertical", padding=dp(16), spacing=dp(10))
        root.add_widget(
            Label(
                text=spec.usage,
                color=TEXT,
                size_hint_y=None,
                height=dp(28),
            )
        )
        self.input = TextInput(
            hint_text="valeur",
            multiline=False,
            size_hint_y=None,
            height=dp(44),
            font_size=dp(15),
        )
        root.add_widget(self.input)
        row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(8))
        cancel = Button(text="Annuler", background_normal="", background_color=(0.16, 0.18, 0.22, 1))
        ok = Button(text="Valider", background_normal="", background_color=USER_BG)
        cancel.bind(on_release=lambda *_: self.dismiss())
        ok.bind(on_release=lambda *_: self._submit())
        row.add_widget(cancel)
        row.add_widget(ok)
        root.add_widget(row)
        self.add_widget(root)
        self.input.bind(on_text_validate=lambda *_: self._submit())

    def _submit(self) -> None:
        text = self.input.text.strip()
        self.dismiss()
        self._on_submit(text)


class CommandPalette(ModalView):
    def __init__(self, specs: list[CommandSpec], on_choose, **kwargs):
        super().__init__(
            size_hint=(0.94, 0.8),
            auto_dismiss=True,
            background_color=(0.05, 0.06, 0.09, 0.96),
            **kwargs,
        )
        box = BoxLayout(orientation="vertical", padding=dp(14), spacing=dp(8))
        box.add_widget(
            Label(
                text="Commandes",
                bold=True,
                font_size=dp(21),
                color=TEXT,
                size_hint_y=None,
                height=dp(34),
            )
        )
        scroll = ScrollView()
        listing = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(5))
        listing.bind(minimum_height=listing.setter("height"))
        for spec in specs:
            button = Button(
                text=spec.usage,
                size_hint_y=None,
                height=dp(42),
                halign="left",
                valign="middle",
                background_normal="",
                background_color=PANEL,
                color=TEXT,
                font_size=dp(14),
            )
            button.bind(
                size=lambda instance, value: setattr(instance, "text_size", (value[0] - dp(16), None))
            )
            button.bind(on_release=lambda _b, s=spec: self._choose(s))
            listing.add_widget(button)
        scroll.add_widget(listing)
        box.add_widget(scroll)
        self.add_widget(box)
        self._on_choose = on_choose

    def _choose(self, spec: CommandSpec) -> None:
        self.dismiss()
        self._on_choose(spec)


class CopyMenu(ModalView):
    def __init__(self, actions: list[tuple[str, str, Any]], **kwargs):
        height = dp(110 + 56 * len(actions))
        super().__init__(
            size_hint=(0.92, None),
            height=height,
            auto_dismiss=True,
            background_color=(0.05, 0.06, 0.09, 0.96),
            **kwargs,
        )
        box = BoxLayout(orientation="vertical", padding=dp(14), spacing=dp(7))
        box.add_widget(
            Label(
                text="Copier",
                bold=True,
                font_size=dp(21),
                color=TEXT,
                size_hint_y=None,
                height=dp(36),
            )
        )
        for label, detail, callback in actions:
            button = Button(
                text=f"{label}\n{detail}" if detail else label,
                halign="left",
                valign="middle",
                size_hint_y=None,
                height=dp(48),
                background_normal="",
                background_color=PANEL,
                color=TEXT,
                font_size=dp(13),
            )
            button.bind(
                size=lambda instance, value: setattr(
                    instance, "text_size", (value[0] - dp(20), None)
                )
            )
            button.bind(
                on_release=lambda _button, action=callback: self._choose(action)
            )
            box.add_widget(button)
        cancel = Button(
            text="Annuler",
            size_hint_y=None,
            height=dp(42),
            background_normal="",
            background_color=(0.16, 0.18, 0.22, 1),
            color=TEXT,
        )
        cancel.bind(on_release=lambda *_: self.dismiss())
        box.add_widget(cancel)
        self.add_widget(box)

    def _choose(self, callback) -> None:
        self.dismiss()
        callback()


class ModelSettingsPopup(ModalView):
    """Réglages du backend LLM, sans jamais afficher la clé API."""

    PROVIDERS = (
        ("openrouter", "OpenRouter"),
        ("openai_compatible", "API OpenAI"),
    )

    def __init__(self, app: "JarvisApp", **kwargs):
        super().__init__(
            size_hint=(0.95, 0.92),
            auto_dismiss=True,
            background_color=(0.05, 0.06, 0.09, 0.98),
            **kwargs,
        )
        self.app = app
        self.cfg = app._settings_config()
        configured_provider = getattr(self.cfg, "llm_provider", "openrouter")
        self._provider = (
            configured_provider
            if configured_provider in {key for key, _label in self.PROVIDERS}
            else "openrouter"
        )
        self._pending = False
        self._alive = True
        self.provider_buttons: dict[str, Button] = {}
        self._field_boxes: dict[str, BoxLayout] = {}

        root = BoxLayout(
            orientation="vertical",
            padding=dp(14),
            spacing=dp(8),
        )
        root.add_widget(
            Label(
                text="Réglages du LLM",
                bold=True,
                font_size=dp(21),
                color=TEXT,
                size_hint_y=None,
                height=dp(34),
            )
        )
        root.add_widget(
            Label(
                text=(
                    "Backend des tours non mémoire : OpenRouter ou une "
                    "API compatible OpenAI."
                ),
                color=MUTED,
                font_size=dp(12),
                halign="left",
                valign="top",
                size_hint_y=None,
                height=dp(38),
                text_size=(dp(260), None),
            )
        )

        scroll = ScrollView(do_scroll_x=False)
        form = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            spacing=dp(7),
            padding=[0, dp(4)],
        )
        form.bind(minimum_height=form.setter("height"))
        scroll.add_widget(form)
        root.add_widget(scroll)

        form.add_widget(
            Label(
                text="Fournisseur",
                color=MUTED,
                font_size=dp(12),
                size_hint_y=None,
                height=dp(22),
                halign="left",
                valign="middle",
                text_size=(dp(260), None),
            )
        )
        provider_row = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(42),
            spacing=dp(6),
        )
        for key, label in self.PROVIDERS:
            button = Button(
                text=label,
                font_size=dp(12),
                color=TEXT,
                background_normal="",
                background_color=(
                    USER_BG if key == self._provider else PANEL
                ),
            )
            button.bind(
                on_release=lambda _button, name=key: self._select_provider(
                    name
                )
            )
            self.provider_buttons[key] = button
            provider_row.add_widget(button)
        form.add_widget(provider_row)

        self.provider_help = Label(
            text="",
            color=MUTED,
            font_size=dp(11),
            size_hint_y=None,
            height=dp(42),
            halign="left",
            valign="top",
            text_size=(dp(260), None),
        )
        form.add_widget(self.provider_help)
        self.base_input = self._field(
            form,
            "URL de base",
            getattr(self.cfg, "llm_base_url", ""),
            hint=DEFAULT_OPENROUTER_BASE,
        )
        self.model_input = self._field(
            form,
            "Modèle",
            getattr(self.cfg, "llm_model", ""),
            hint="openrouter/auto",
        )
        self.key_input = self._field(
            form,
            "Clé API",
            "",
            password=True,
            hint="laisser vide pour conserver la clé actuelle",
        )
        self.key_help_label = Label(
            text="",
            color=MUTED,
            font_size=dp(11),
            size_hint_y=None,
            height=dp(42),
            halign="left",
            valign="top",
            text_size=(dp(260), None),
        )
        form.add_widget(self.key_help_label)
        self.key_input.bind(
            text=lambda *_args: self._refresh_key_help()
        )
        self.timeout_input = self._field(
            form,
            "Timeout (secondes)",
            str(getattr(self.cfg, "llm_timeout", 300)),
        )
        self.context_input = self._field(
            form,
            "Fenêtre de contexte (tokens)",
            str(getattr(self.cfg, "llm_context_window", 128000)),
        )
        self.result_label = Label(
            text="",
            color=MUTED,
            font_size=dp(12),
            size_hint_y=None,
            height=dp(54),
            halign="left",
            valign="top",
            text_size=(dp(260), None),
        )
        form.add_widget(self.result_label)

        test_row = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(44),
            spacing=dp(8),
        )
        self.test_button = Button(
            text="Tester",
            background_normal="",
            background_color=(0.16, 0.20, 0.27, 1),
            color=TEXT,
        )
        self.test_button.bind(on_release=lambda *_: self._run_test())
        test_row.add_widget(self.test_button)
        self.save_button = Button(
            text="Enregistrer",
            background_normal="",
            background_color=USER_BG,
            color=TEXT,
        )
        self.save_button.bind(
            on_release=lambda *_: self._save(reload=False)
        )
        test_row.add_widget(self.save_button)
        root.add_widget(test_row)

        bottom_row = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(44),
            spacing=dp(8),
        )
        reload_button = Button(
            text="Enregistrer + recharger",
            background_normal="",
            background_color=(0.12, 0.46, 0.36, 1),
            color=TEXT,
        )
        reload_button.bind(
            on_release=lambda *_: self._save(reload=True)
        )
        bottom_row.add_widget(reload_button)
        cancel = Button(
            text="Fermer",
            background_normal="",
            background_color=(0.16, 0.18, 0.22, 1),
            color=TEXT,
        )
        cancel.bind(on_release=lambda *_: self.dismiss())
        bottom_row.add_widget(cancel)
        root.add_widget(bottom_row)
        self._select_provider(self._provider)
        self._refresh_key_help()
        self.add_widget(root)

    def _field(
        self,
        parent: BoxLayout,
        label: str,
        value: str,
        *,
        password: bool = False,
        hint: str = "",
    ) -> TextInput:
        box = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            height=dp(66),
            spacing=dp(2),
        )
        box.add_widget(
            Label(
                text=label,
                color=MUTED,
                font_size=dp(12),
                size_hint_y=None,
                height=dp(22),
                halign="left",
                valign="middle",
                text_size=(dp(260), None),
            )
        )
        widget = TextInput(
            text=value,
            hint_text=hint,
            multiline=False,
            write_tab=False,
            password=password,
            font_size=dp(14),
            size_hint_y=None,
            height=dp(42),
        )
        box.add_widget(widget)
        parent.add_widget(box)
        self._field_boxes[label] = box
        return widget

    def _set_field_visible(self, label: str, visible: bool) -> None:
        box = self._field_boxes.get(label)
        if box is None:
            return
        box.opacity = 1 if visible else 0
        box.disabled = not visible
        box.height = dp(66) if visible else 0

    def _refresh_key_help(self) -> None:
        configured = bool(str(getattr(self.cfg, "llm_api_key", "")).strip())
        pending = len(self.key_input.text.strip())
        current = "configurée" if configured else "absente"
        if pending:
            detail = f"nouvelle clé saisie ({pending} caractères)"
        else:
            detail = "laisser vide pour conserver l'actuelle"
        self.key_help_label.text = (
            f"Clé actuelle : {current} · {detail} · stockage privé 0600."
        )

    def _select_provider(self, provider: str) -> None:
        self._provider = provider
        for key, button in self.provider_buttons.items():
            button.background_color = (
                USER_BG if key == provider else PANEL
            )
        for label in (
            "URL de base",
            "Modèle",
            "Clé API",
            "Timeout (secondes)",
            "Fenêtre de contexte (tokens)",
        ):
            self._set_field_visible(label, True)
        self.key_help_label.height = dp(42)
        self.key_help_label.opacity = 1
        if provider == "openrouter":
            self.provider_help.text = (
                "OpenRouter : API compatible OpenAI, tool calls natifs. "
                "L'URL et le modèle OpenRouter sont préremplis."
            )
            if not self.base_input.text.strip():
                self.base_input.text = DEFAULT_OPENROUTER_BASE
            if not self.model_input.text.strip():
                self.model_input.text = "openrouter/auto"
            self.base_input.hint_text = DEFAULT_OPENROUTER_BASE
            self.model_input.hint_text = "openrouter/auto"
            return
        self.provider_help.text = (
            "Serveur compatible OpenAI : renseigne l'URL de base et le nom "
            "du modèle exposé par ton serveur."
        )
        if self.base_input.text.strip() == DEFAULT_OPENROUTER_BASE:
            self.base_input.text = ""
        if self.model_input.text.strip() == "openrouter/auto":
            self.model_input.text = ""
        self.base_input.hint_text = "https://mon-serveur/v1"
        self.model_input.hint_text = "nom-du-modele"

    def _updates(self) -> dict[str, Any]:
        provider = self._provider
        base_url = self.base_input.text.strip()
        model = self.model_input.text.strip()
        if not base_url:
            raise ValueError("URL de base obligatoire.")
        if not model:
            raise ValueError("Modèle obligatoire.")
        timeout = int(self.timeout_input.text.strip() or "300")
        context = int(self.context_input.text.strip() or "128000")
        key = self.key_input.text.strip()
        return {
            "provider": provider,
            "base_url": base_url,
            "model": model,
            "timeout": timeout,
            "context_window": context,
            "api_key": key if key else None,
        }

    def _set_result(self, text: str, color=TEXT) -> None:
        self.result_label.text = text
        self.result_label.color = color

    def _run_test(self) -> None:
        if self._pending:
            return
        try:
            updates = self._updates()
        except Exception as exc:
            self._set_result(str(exc), DANGER)
            return
        data = self.cfg.to_dict()
        data.pop("config_path", None)
        data.update(
            {
                "llm_provider": updates["provider"],
                "llm_base_url": updates["base_url"],
                "llm_model": updates["model"],
                "llm_timeout": updates["timeout"],
                "llm_context_window": updates["context_window"],
            }
        )
        if updates.get("api_key") is not None:
            data["llm_api_key"] = updates["api_key"]
        try:
            candidate = Config(**data)
        except Exception as exc:
            self._set_result(str(exc), DANGER)
            return
        self._pending = True
        self.test_button.disabled = True
        self.save_button.disabled = True
        self._set_result("Test en cours…", MUTED)

        def worker() -> None:
            client = OpenAICompatClient(candidate)
            try:
                healthy = client.health()
                if not healthy:
                    detail = "health KO"
                    if client.last_error:
                        detail += f" · {client.last_error}"
                    Clock.schedule_once(
                        lambda _dt: self._test_done(False, detail), 0
                    )
                    return
                models = client.list_models()
                model = candidate.llm_model
                available = model in models or model.endswith("/auto")
                detail = (
                    f"health ok · {len(models)} modèles · "
                    + (
                        "modèle disponible"
                        if available
                        else "modèle absent de la liste"
                    )
                )
                Clock.schedule_once(
                    lambda _dt: self._test_done(available, detail), 0
                )
            except Exception as exc:
                detail = f"{type(exc).__name__}: {exc}"
                Clock.schedule_once(
                    lambda _dt: self._test_done(False, detail), 0
                )

        threading.Thread(target=worker, daemon=True).start()

    def _test_done(self, ok: bool, detail: str) -> None:
        self._pending = False
        self.test_button.disabled = False
        self.save_button.disabled = False
        self._set_result(detail, ACCENT if ok else DANGER)

    def _save(self, *, reload: bool) -> None:
        if self._pending:
            return
        try:
            updates = self._updates()
            target = self.cfg
            if not reload and self.app.session is not None:
                # Ne pas modifier la configuration vivante tant que le
                # client LLM actuel n'est pas reconstruit.
                data = self.cfg.to_dict()
                data.pop("config_path", None)
                target = Config(**data)
                target.config_path = self.cfg.config_path
            _, written = apply_model_settings(target, **updates)
        except Exception as exc:
            self._set_result(str(exc), DANGER)
            return
        self.cfg = target
        self.key_input.text = ""
        self._refresh_key_help()
        suffix = "" if reload else " · redémarrage requis"
        self._set_result(f"Enregistré : {written}{suffix}", ACCENT)
        if self.app.root_widget is not None:
            self.app.root_widget.toast("Réglages LLM enregistrés")
        if reload:
            self.dismiss()
            self.app.reload_session()


class RootWidget(BoxLayout):
    QUICK = ("/help", "/reset", "/tools", "/context", "/health", "/audit", "/setup", "/quit")

    def __init__(self, app: "JarvisApp", **kwargs):
        super().__init__(orientation="vertical", **kwargs)
        self.app = app
        self.transcript: list[dict[str, Any]] = []
        self._toast_event = None
        self._toast_previous = ("", MUTED)

        header = BoxLayout(size_hint_y=None, height=dp(58), padding=[dp(14), dp(6)], spacing=dp(8))
        title = Label(
            text="Jarvis",
            bold=True,
            font_size=dp(22),
            color=TEXT,
            halign="left",
            valign="middle",
            size_hint_x=1,
        )
        title.bind(size=lambda *_: setattr(title, "text_size", title.size))
        header.add_widget(title)
        self.status = Label(
            text="initialisation…",
            color=MUTED,
            font_size=dp(12),
            halign="right",
            valign="middle",
            size_hint_x=0.62,
        )
        self.status.bind(size=lambda *_: setattr(self.status, "text_size", self.status.size))
        header.add_widget(self.status)
        down = HeaderIcon("down")
        down.bind(on_release=lambda *_: self.scroll_to_bottom())
        header.add_widget(down)
        copy = HeaderIcon("copy")
        copy.bind(on_release=lambda *_: self.app.open_copy_menu())
        header.add_widget(copy)
        tune = HeaderIcon("tune")
        tune.bind(on_release=lambda *_: self.app.open_model_settings())
        header.add_widget(tune)
        menu = HeaderIcon("menu")
        menu.bind(on_release=lambda *_: self.app.open_palette())
        header.add_widget(menu)
        self.add_widget(header)

        backend_row = BoxLayout(
            size_hint_y=None,
            height=dp(24),
            padding=[dp(14), 0],
        )
        self.backend_label = Label(
            text="Backend : initialisation…",
            color=MUTED,
            font_size=dp(11),
            halign="left",
            valign="middle",
        )
        self.backend_label.bind(
            size=lambda *_args: setattr(
                self.backend_label,
                "text_size",
                self.backend_label.size,
            )
        )
        backend_row.add_widget(self.backend_label)
        self.add_widget(backend_row)

        self.busy_bar = BusyBar()
        self.add_widget(self.busy_bar)

        self._follow_bottom = True
        self.chat_scroll = ScrollView(
            do_scroll_x=False,
            do_scroll_y=True,
            scroll_type=["bars", "content"],
            bar_width=dp(3),
            bar_color=ACCENT,
            bar_inactive_color=(0.28, 0.33, 0.40, 1),
            scroll_distance=dp(8),
            scroll_timeout=80,
        )
        self.chat_scroll.bind(scroll_y=self._on_scroll_y)
        self.chat = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            spacing=dp(8),
            padding=[dp(8), dp(8), dp(8), dp(8)],
        )
        self.chat.bind(minimum_height=self.chat.setter("height"))
        self.chat.bind(minimum_height=self._on_chat_height)
        self.chat_scroll.add_widget(self.chat)
        self.add_widget(self.chat_scroll)

        strip = ScrollView(
            size_hint_y=None,
            height=dp(52),
            do_scroll_x=True,
            do_scroll_y=False,
            bar_width=dp(2),
        )
        self.quick_bar = BoxLayout(
            orientation="horizontal",
            size_hint=(None, 1),
            spacing=dp(6),
            padding=[dp(8), dp(6)],
        )
        self.quick_bar.bind(minimum_width=self.quick_bar.setter("width"))
        for command in self.QUICK:
            button = _button(command, color=(0.10, 0.13, 0.18, 1), font_size=13)
            button.bind(on_release=lambda _b, line=command: self.app.execute_command(line))
            self.quick_bar.add_widget(button)
        strip.add_widget(self.quick_bar)
        self.add_widget(strip)

        input_row = BoxLayout(
            size_hint_y=None,
            height=dp(62),
            padding=[dp(10), dp(8)],
            spacing=dp(8),
        )
        self.input = TextInput(
            hint_text="Écris à Jarvis…",
            multiline=False,
            write_tab=False,
            font_size=dp(16),
            size_hint_x=1,
        )
        self.input.bind(on_text_validate=lambda *_: self.send_current())
        input_row.add_widget(self.input)
        self.send_button = _button("Envoyer", color=USER_BG)
        self.send_button.bind(on_release=lambda *_: self.send_current())
        input_row.add_widget(self.send_button)
        self.add_widget(input_row)

        self.set_ready(False)

    def add_message(self, text: str, role: str = "assistant") -> None:
        text = (text or "").strip()
        if not text:
            return
        if role == "user":
            self._follow_bottom = True
        sources = extract_source_links(text) if role == "assistant" else []
        record: dict[str, Any] = {"role": role, "text": text}
        if sources:
            record["sources"] = list(sources)
        self.transcript.append(record)
        bubble = ChatBubble(text, role, sources=sources)
        bubble.on_copy = self._copy_bubble
        self.chat.add_widget(bubble)
        self._schedule_scroll_bottom()

    def _copy_bubble(self, bubble: ChatBubble) -> None:
        text = export_tools.message_markdown(
            {
                "role": bubble.role,
                "text": bubble.text,
                "sources": bubble.sources,
            }
        )
        self.app.copy_text("Message", text)

    def add_system(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        self.transcript.append({"role": "system", "text": text})
        label = Label(
            text=text,
            color=MUTED,
            font_size=dp(12),
            halign="left",
            valign="top",
            size_hint_y=None,
            height=dp(22),
        )
        label.bind(
            width=lambda *_args: setattr(label, "text_size", (label.width, None))
        )
        label.bind(
            texture_size=lambda *_args: setattr(
                label, "height", max(dp(22), label.texture_size[1] + dp(4))
            )
        )
        self.chat.add_widget(label)
        self._schedule_scroll_bottom()

    def clear(self) -> None:
        self.chat.clear_widgets()
        self.transcript.clear()
        self._follow_bottom = True
        self.chat_scroll.scroll_y = 0

    def toast(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        if self._toast_event is not None:
            self._toast_event.cancel()
            self._toast_event = None
        self._toast_previous = (self.status.text, self.status.color)
        self.status.text = text
        self.status.color = ACCENT

        def restore(_dt: float) -> None:
            self._toast_event = None
            if self.status.text == text:
                previous_text, previous_color = self._toast_previous
                self.status.text = previous_text
                self.status.color = previous_color

        self._toast_event = Clock.schedule_once(restore, 1.8)

    def _on_scroll_y(self, _instance, value: float) -> None:
        # L'utilisateur qui remonte lire l'historique ne doit pas être ramené
        # de force en bas à chaque nouveau message.
        self._follow_bottom = value <= 0.015

    def _on_chat_height(self, *_args) -> None:
        if self._follow_bottom:
            Clock.schedule_once(self._scroll_bottom, 0.03)

    def _schedule_scroll_bottom(self) -> None:
        if not self._follow_bottom:
            return
        # Le texte d'une bulle est mesuré après le prochain passage de layout.
        Clock.schedule_once(self._scroll_bottom, 0.03)
        Clock.schedule_once(self._scroll_bottom, 0.20)

    def _scroll_bottom(self, *_args) -> None:
        if self._follow_bottom:
            self.chat_scroll.scroll_y = 0

    def scroll_to_bottom(self) -> None:
        self._follow_bottom = True
        self.chat_scroll.scroll_y = 0
        Clock.schedule_once(self._scroll_bottom, 0.10)

    def set_busy(self, busy: bool) -> None:
        if busy:
            self.busy_bar.start()
            self.status.color = ACCENT
        else:
            self.busy_bar.stop()
            self.status.color = MUTED

    def set_status(self, text: str) -> None:
        self.status.text = text

    def set_backend(self, text: str) -> None:
        self.backend_label.text = "Backend : " + str(text).strip()

    def set_ready(self, ready: bool) -> None:
        self.input.disabled = not ready
        self.send_button.disabled = not ready
        for child in self.quick_bar.children:
            child.disabled = not ready

    def send_current(self) -> None:
        if self.input.disabled:
            return
        text = self.input.text.strip()
        if not text:
            return
        self.input.text = ""
        self.app.submit(text)


class JarvisApp(App):
    title = f"Jarvis {__version__}"

    def __init__(
        self,
        *,
        data_dir: str | None = None,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.data_dir_arg = data_dir
        self.env: EnvInfo | None = None
        self.data_dir: Path | None = None
        self.session: JarvisSession | None = None
        self.root_widget: RootWidget | None = None
        self._starting = False
        self._busy = False
        self._permissions_requested = False
        self._closing = False
        self._android_insets = [0, 0, 0, 0]
        self._startup_notice = ""
        self._personal_sync_event = None
        self._personal_sync_running = False
        self._personal_event_bridge = None
        self._personal_event_trigger = None

    def build(self):
        Window.clearcolor = BG
        Window.softinput_mode = "below_target"
        Window.bind(on_resize=self._on_window_resize)
        try:
            from ..tools.saf import SafStorage

            SafStorage.preload_android_bindings()
        except Exception:
            pass
        self.root_widget = RootWidget(self)
        Clock.schedule_once(lambda _dt: self._boot(), 0.15)
        Clock.schedule_once(lambda _dt: self._apply_android_insets(), 0.4)
        Clock.schedule_once(lambda _dt: self._apply_android_insets(), 1.2)
        Clock.schedule_once(lambda _dt: self._apply_android_insets(), 2.2)
        return self.root_widget

    def _on_window_resize(self, *_args) -> None:
        Clock.schedule_once(lambda _dt: self._apply_android_insets(), 0.05)

    def _apply_android_insets(self, *_args) -> None:
        """Décale l'interface sous la barre d'état et au-dessus de la navigation.

        Android 15 impose le rendu edge-to-edge aux applications ciblant
        l'API 35. Sans cette marge, le bandeau du haut et la barre de
        navigation recouvrent le header et le champ de saisie.
        """
        if self.env is None or self.env.platform != "android_app":
            return
        # L'edge-to-edge forcé ne concerne que les applications ciblant
        # l'API 35 sous Android 15+. En dessous, le contenu est déjà ajusté
        # par le thème et ajouter ces marges créerait un double espace.
        sdk = self._android_sdk_int()
        if sdk and sdk < 35:
            return
        try:
            from android import mActivity  # type: ignore
            from android.runnable import run_on_ui_thread  # type: ignore
            from jnius import autoclass  # type: ignore
        except Exception:
            return

        def read_insets() -> None:
            try:
                decor = mActivity.getWindow().getDecorView()
                insets = decor.getRootWindowInsets()
                if insets is None:
                    return
                values = [0, 0, 0, 0]
                try:
                    types = autoclass("android.view.WindowInsets$Type")
                    flags = types.systemBars()
                    try:
                        flags = flags | types.displayCutout()
                    except Exception:
                        pass
                    bars = insets.getInsets(flags)
                    values = [
                        int(bars.left),
                        int(bars.top),
                        int(bars.right),
                        int(bars.bottom),
                    ]
                except Exception:
                    pass
                if not any(values):
                    values = [
                        int(insets.getSystemWindowInsetLeft()),
                        int(insets.getSystemWindowInsetTop()),
                        int(insets.getSystemWindowInsetRight()),
                        int(insets.getSystemWindowInsetBottom()),
                    ]
                Clock.schedule_once(
                    lambda _dt: self._set_android_insets(values), 0
                )
            except Exception:
                # Les insets ne sont pas critiques : en cas d'API différente,
                # l'application reste utilisable comme avant.
                pass

        try:
            run_on_ui_thread(read_insets)()
        except Exception:
            read_insets()

    def _set_android_insets(self, values: list[int]) -> None:
        if self.root_widget is None:
            return
        values = [max(0, int(value)) for value in values]
        if values == self._android_insets:
            return
        self._android_insets = values
        self.root_widget.padding = values

    def _boot(self) -> None:
        try:
            from ..platforms import detect_env

            self.env = detect_env()
        except Exception:
            self.env = EnvInfo.desktop()
        if self.data_dir_arg:
            self.data_dir = Path(self.data_dir_arg).expanduser()
        elif self.env.app_data_dir:
            self.data_dir = Path(self.env.app_data_dir)
        else:
            self.data_dir = Path(
                os.environ.get("JARVIS_DATA_DIR", "~/.jarvis")
            ).expanduser()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.start_bootstrap()

    def start_bootstrap(self) -> None:
        if self._starting:
            return
        self._starting = True
        if self.root_widget is not None:
            self.root_widget.set_status("connexion au LLM…")
            self.root_widget.set_backend("connexion…")
            self.root_widget.set_busy(True)
        thread = threading.Thread(
            target=self._bootstrap_worker, daemon=True
        )
        thread.start()

    def _bootstrap_worker(self) -> None:
        try:
            user_config = Path(self.data_dir) / "config.json"
            if user_config.exists():
                cfg = load_config(str(user_config))
            else:
                cfg = load_config()
                # Toute modification faite depuis l'UI doit aller dans le
                # stockage privé de l'application, jamais dans le profil
                # embarqué en lecture seule.
                cfg.config_path = str(user_config)
            phone_tool = None
            personal_data_tools = []
            if self.env is not None and self.env.platform == "android_app":
                from ..platforms.android import (
                    android_personal_data_tools,
                    android_phone_tool,
                )

                phone_tool = android_phone_tool(cfg, self.env)
                personal_data_tools = android_personal_data_tools(
                    cfg, self.env
                )

            session = JarvisSession.create(
                cfg,
                self.env or EnvInfo.desktop(),
                data_dir=self.data_dir,
                approval_provider=self._approval_provider,
                phone_tool=phone_tool,
                personal_data_tools=personal_data_tools,
                on_status=self._schedule_status,
            )
        except Exception as exc:
            self._starting = False
            message = f"{type(exc).__name__}: {exc}"
            if not self._closing:
                Clock.schedule_once(
                    lambda _dt: self._bootstrap_failed(message), 0
                )
            return
        if self._closing:
            session.close()
            return
        Clock.schedule_once(
            lambda _dt: self._bootstrap_ready(session), 0
        )

    def _schedule_status(self, message: str) -> None:
        Clock.schedule_once(
            lambda _dt: self._apply_status(message), 0
        )

    def _apply_status(self, message: str) -> None:
        if self.root_widget is not None:
            self.root_widget.set_status(message)

    def _backend_summary(self, session: JarvisSession) -> str:
        cfg = session.cfg
        backend = getattr(session.client, "backend", "unavailable")
        if backend == "api":
            host = urlparse(cfg.llm_base_url).netloc or cfg.llm_base_url
            key = "" if cfg.llm_api_key else " · clé absente"
            return f"{cfg.llm_provider} · {host} · {cfg.llm_model}{key}"
        return "LLM indisponible"

    def _bootstrap_ready(self, session: JarvisSession) -> None:
        self._starting = False
        self.session = session
        if self.root_widget is not None:
            self.root_widget.set_ready(True)
            self.root_widget.set_busy(False)
            self.root_widget.set_backend(self._backend_summary(session))
            backend = getattr(session.client, "backend", "unavailable")
            if backend == "api":
                self.root_widget.set_status("prêt")
                model = getattr(
                    session.client,
                    "model_hint",
                    session.cfg.llm_model,
                )
                label = f"{session.cfg.llm_provider} · {model}"
                self.root_widget.add_system(
                    f"{session.env.summary()} · {label}\n"
                    "Tape un message ou utilise une commande /."
                )
                if backend == "api" and not session.cfg.llm_api_key:
                    self.root_widget.set_status("clé API absente")
                    self.root_widget.add_system(
                        "Aucune clé API configurée. Ouvre les réglages "
                        "(icône curseurs) ou utilise /model."
                    )
            else:
                self.root_widget.set_status("LLM indisponible")
                error = (
                    getattr(session.client, "last_error", None)
                    or "Le backend LLM n'est pas joignable."
                )
                self.root_widget.add_system(
                    "LLM indisponible. Vérifie la configuration (/model) "
                    "et la connectivité. Aucun repli local n'est utilisé.\n"
                    f"{error}"
                )
            if self._startup_notice:
                self.root_widget.add_system(self._startup_notice)
            self._request_android_permissions()
            self._schedule_personal_sync()
            self._start_personal_events()
            Clock.schedule_once(
                lambda _dt: self._start_personal_sync(), 2.0
            )
        Clock.schedule_once(
            lambda _dt: self.root_widget.input.focus, 0.2
        )

    def _schedule_personal_sync(self) -> None:
        if self.session is None or self.session.personal_sync is None:
            return
        if self._personal_sync_event is not None:
            self._personal_sync_event.cancel()
        minutes = max(1, int(self.session.cfg.personal_data_sync_minutes))
        self._personal_sync_event = Clock.schedule_interval(
            lambda _dt: self._start_personal_sync(),
            minutes * 60,
        )

    def _start_personal_events(self) -> None:
        if (
            self.session is None
            or self.session.personal_sync is None
            or self._personal_event_bridge is not None
        ):
            return
        try:
            from ..platforms.android_events import PersonalDataEventBridge

            bridge = PersonalDataEventBridge(self._on_personal_data_event)
            if bridge.start():
                self._personal_event_bridge = bridge
            elif self.root_widget is not None and bridge.last_error:
                self.root_widget.add_system(
                    "Cache personnel: déclencheurs Android indisponibles "
                    f"({bridge.last_error})."
                )
        except Exception as exc:
            if self.root_widget is not None:
                self.root_widget.add_system(
                    "Cache personnel: déclencheurs Android impossibles "
                    f"({type(exc).__name__}: {exc})."
                )

    def _restart_personal_events(self) -> None:
        bridge = self._personal_event_bridge
        self._personal_event_bridge = None
        if bridge is not None:
            try:
                bridge.stop()
            except Exception:
                pass
        self._start_personal_events()

    def _on_personal_data_event(self, source: str) -> None:
        if self._closing or self.session is None:
            return
        # Les événements Android arrivent en rafale (ex. réception SMS :
        # broadcast + observer). On regroupe sur une courte fenêtre.
        if self._personal_event_trigger is not None:
            self._personal_event_trigger.cancel()

        def trigger(_dt: float) -> None:
            self._personal_event_trigger = None
            self._start_personal_sync()

        self._personal_event_trigger = Clock.schedule_once(trigger, 0.75)

    def _start_personal_sync(self, *_args) -> None:
        if self.session is None or self._personal_sync_running:
            return
        if self.session.personal_sync is None:
            return
        try:
            started = self.session.sync_personal_data(
                background=True,
                on_done=self._personal_sync_done,
            )
        except Exception as exc:
            if self.root_widget is not None:
                self.root_widget.add_system(
                    f"Cache personnel: synchronisation impossible "
                    f"({type(exc).__name__}: {exc})"
                )
            return
        if started.get("started"):
            self._personal_sync_running = True

    def _personal_sync_done(self, result: dict[str, Any]) -> None:
        def apply(_dt: float) -> None:
            self._personal_sync_running = False
            if self.root_widget is None:
                return
            sources = result.get("sources") or {}
            errors = [
                f"{name}: {state.get('error')}"
                for name, state in sources.items()
                if isinstance(state, dict) and "ok" in state and not state.get("ok")
            ]
            if errors:
                self.root_widget.add_system(
                    "Cache personnel partiel — " + "; ".join(errors[:3])
                )

        Clock.schedule_once(apply, 0)

    def on_resume(self) -> None:
        self._start_personal_sync()

    @staticmethod
    def _android_sdk_int() -> int:
        try:
            from jnius import autoclass  # type: ignore

            Version = autoclass("android.os.Build$VERSION")
            return int(Version.SDK_INT)
        except Exception:
            pass
        try:
            from jnius import autoclass  # type: ignore

            Build = autoclass("android.os.Build")
            version = getattr(Build, "VERSION", None)
            if version is not None:
                return int(version.SDK_INT)
        except Exception:
            pass
        return 0

    def _request_android_permissions(self) -> None:
        """Demande les permissions Android après le premier démarrage.

        Les actions restent soumises à la confirmation Jarvis ; la permission
        système est une deuxième barrière, gérée par Android.

        Depuis Android 15 (API 35), SEND_SMS est une permission réservée aux
        applications installées via le Play Store. La demander depuis un APK
        sideloadé produit un refus système immédiat. On ne la demande donc
        plus : l'outil SMS ouvrira l'application Messages avec un brouillon,
        que l'utilisateur devra envoyer lui-même.
        """
        if self._permissions_requested or self.env is None:
            return
        if self.env.platform != "android_app":
            return
        self._permissions_requested = True
        sdk = self._android_sdk_int()
        if sdk == 0:
            try:
                release = int(str(self.env.android_version).split(".")[0])
                sdk = 35 if release >= 15 else 0
            except Exception:
                pass
        permissions = [
            "android.permission.POST_NOTIFICATIONS",
            "android.permission.ACCESS_FINE_LOCATION",
            "android.permission.ACCESS_COARSE_LOCATION",
            "android.permission.NEARBY_WIFI_DEVICES",
            "android.permission.CAMERA",
            "android.permission.CALL_PHONE",
            "android.permission.READ_CONTACTS",
            "android.permission.READ_CALENDAR",
            "android.permission.READ_SMS",
        ]
        sms_direct = sdk < 35
        if sms_direct:
            permissions.append("android.permission.SEND_SMS")
        try:
            from android.permissions import request_permissions  # type: ignore

            request_permissions(permissions, self._on_android_permissions_result)
            requested = (
                "notifications, localisation, caméra, contacts, calendrier, "
                "lecture SMS, SMS, appel"
                if sms_direct
                else "notifications, localisation, caméra, contacts, calendrier, "
                "lecture SMS, appel"
            )
            self.root_widget.add_system(
                f"Android va demander les permissions ({requested}). "
                "Tu peux refuser : les actions concernées seront bloquées "
                "jusqu'à autorisation."
            )
            if not sms_direct:
                self.root_widget.add_system(
                    "SMS : Android 15 réserve l'envoi direct aux applications "
                    "installées depuis le Play Store. Après ta confirmation, "
                    "Jarvis ouvrira Messages avec le SMS prérempli ; tu devras "
                    "appuyer sur Envoyer. La lecture des SMS peut nécessiter "
                    "une autorisation root ou le rôle d'application SMS par défaut."
                )
        except Exception as exc:
            self.root_widget.add_system(f"Permissions Android non demandées: {exc}")

    def _on_android_permissions_result(self, *_args) -> None:
        """Relance le cache après l'octroi/refus des permissions Android."""
        self._restart_personal_events()
        self._start_personal_sync()

    def _bootstrap_failed(self, message: str) -> None:
        self._starting = False
        if self.root_widget is not None:
            self.root_widget.set_busy(False)
            self.root_widget.set_status("LLM indisponible")
            self.root_widget.set_backend("LLM indisponible")
            self.root_widget.add_system(message)

    # ------------------------------------------------------------------
    # Conversation
    # ------------------------------------------------------------------
    def submit(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        if text.startswith("/"):
            self.execute_command(text)
            return
        if self.session is None:
            self.root_widget.add_system("Le modèle n'est pas encore prêt.")
            return
        if self._busy:
            self.root_widget.add_system("Patiente, Jarvis réfléchit déjà.")
            return
        self._busy = True
        self.root_widget.set_ready(False)
        self.root_widget.set_status("réflexion…")
        self.root_widget.set_busy(True)
        self.root_widget.add_message(text, "user")
        thread = threading.Thread(target=self._turn_worker, args=(text,), daemon=True)
        thread.start()

    def _turn_worker(self, text: str) -> None:
        try:
            answer = self.session.ask(text, on_event=self._event_from_worker)
        except Exception as exc:
            answer = f"{type(exc).__name__}: {exc}"
        Clock.schedule_once(lambda _dt: self._turn_done(answer), 0)

    def _event_from_worker(self, kind: str, payload: dict[str, Any]) -> None:
        Clock.schedule_once(lambda _dt: self._handle_event(kind, payload), 0)

    def _handle_event(self, kind: str, payload: dict[str, Any]) -> None:
        if kind == "llm_start":
            self.root_widget.set_status(f"réflexion… {payload.get('tokens', 0)} tokens")
        elif kind == "assistant_text":
            text = (payload.get("text") or "").strip()
            if text:
                self.root_widget.add_message(text, "assistant")
        elif kind == "tool_call":
            name = (payload.get("function") or {}).get("name", "?")
            self.root_widget.add_system(f"outil : {name}")
        elif kind == "tool_result":
            result = payload.get("result") or {}
            if isinstance(result, dict) and result.get("error"):
                self.root_widget.add_system(f"erreur : {result['error']}")
            elif isinstance(result, dict) and result.get("manual_send_required"):
                self.root_widget.add_system(
                    "SMS : brouillon ouvert — appuie sur Envoyer dans Messages"
                )
            else:
                self.root_widget.add_system("action terminée")
        elif kind == "memory_hit":
            self.root_widget.set_status("mémoire composite")
        elif kind == "resolution":
            self.root_widget.set_status("réflexion…")
        elif kind == "backend":
            self.root_widget.set_status("moteur sélectionné")

    def _turn_done(self, answer: str) -> None:
        self._busy = False
        if self.root_widget is not None:
            self.root_widget.set_busy(False)
            self.root_widget.add_message(answer, "assistant")
            self.root_widget.set_status("prêt")
            self.root_widget.set_ready(True)
            self.root_widget.input.focus = True

    # ------------------------------------------------------------------
    # Commandes
    # ------------------------------------------------------------------
    def command_specs(self) -> list[CommandSpec]:
        if self.session is None:
            return []
        return self.session.commands.specs()

    def open_palette(self) -> None:
        if self.session is None:
            self.root_widget.add_system("Le LLM n'est pas encore prêt.")
            return
        CommandPalette(self.command_specs(), self._choose_command).open()

    # ------------------------------------------------------------------
    # Réglages LLM
    # ------------------------------------------------------------------
    def _settings_config(self) -> Config:
        """Configuration éditable, toujours dans le stockage privé."""
        if self.session is not None:
            path = config_write_path(self.session.cfg)
            if path.exists():
                try:
                    return load_config(str(path))
                except Exception:
                    pass
            return self.session.cfg
        if self.data_dir is None:
            return load_config()
        user_config = Path(self.data_dir) / "config.json"
        cfg = (
            load_config(str(user_config))
            if user_config.exists()
            else load_config()
        )
        cfg.config_path = str(user_config)
        return cfg

    def open_model_settings(self) -> None:
        if self.root_widget is None:
            return
        if self._busy:
            self.root_widget.toast("Patiente : un tour est en cours.")
            return
        try:
            ModelSettingsPopup(self).open()
        except Exception as exc:
            self.root_widget.add_system(
                f"Réglages indisponibles ({type(exc).__name__}: {exc})"
            )

    def reload_session(self) -> None:
        if self.root_widget is None:
            return
        if self._busy or self._starting or self._personal_sync_running:
            self.root_widget.toast(
                "Rechargement impossible pendant un travail en cours."
            )
            return
        bridge = self._personal_event_bridge
        self._personal_event_bridge = None
        if bridge is not None:
            try:
                bridge.stop()
            except Exception:
                pass
        if self._personal_sync_event is not None:
            self._personal_sync_event.cancel()
            self._personal_sync_event = None
        if self._personal_event_trigger is not None:
            self._personal_event_trigger.cancel()
            self._personal_event_trigger = None
        session = self.session
        self.session = None
        if session is not None:
            try:
                session.close()
            except Exception:
                pass
        self.root_widget.set_ready(False)
        self.root_widget.set_status("rechargement du LLM…")
        self.root_widget.set_backend("rechargement…")
        self.root_widget.set_busy(True)
        self.root_widget.add_system("Rechargement du backend LLM…")
        self.start_bootstrap()

    # ------------------------------------------------------------------
    # Copie / export
    # ------------------------------------------------------------------
    def _current_config(self):
        if self.session is not None:
            return self.session.cfg
        try:
            return load_config()
        except Exception:
            return {}

    def open_copy_menu(self) -> None:
        if self.root_widget is None:
            return
        actions = [
            (
                "Tout copier",
                "Conversation, config et sources — secrets masqués",
                self.copy_all,
            ),
            ("Conversation", "Tous les messages visibles", self.copy_conversation),
            ("Dernier échange", "Dernière question et dernière réponse", self.copy_last_exchange),
            ("Configuration", "Configuration active, sans clés ni secrets", self.copy_config),
            ("Sources", "Liens de la conversation", self.copy_sources),
        ]
        CopyMenu(actions).open()

    def copy_all(self) -> None:
        if self.root_widget is None:
            return
        text = export_tools.all_export_markdown(
            self.root_widget.transcript,
            self._current_config(),
            version=__version__,
        )
        self.copy_text("Export", text)

    def copy_conversation(self) -> None:
        if self.root_widget is None:
            return
        if not self.root_widget.transcript:
            self.root_widget.toast("Aucun message à copier.")
            return
        text = export_tools.conversation_markdown(self.root_widget.transcript)
        self.copy_text("Conversation", text)

    def copy_last_exchange(self) -> None:
        if self.root_widget is None:
            return
        text = export_tools.last_exchange_markdown(self.root_widget.transcript)
        if not text:
            self.root_widget.toast("Aucun échange à copier.")
            return
        self.copy_text("Dernier échange", text)

    def copy_config(self) -> None:
        if self.root_widget is None:
            return
        text = export_tools.config_markdown(self._current_config())
        self.copy_text("Configuration", text)

    def copy_sources(self) -> None:
        if self.root_widget is None:
            return
        text = export_tools.sources_markdown(self.root_widget.transcript)
        if not text:
            self.root_widget.toast("Aucune source à copier.")
            return
        self.copy_text("Sources", text)

    def copy_text(self, label: str, text: str) -> None:
        text = (text or "").strip()
        if not text:
            if self.root_widget is not None:
                self.root_widget.toast("Rien à copier.")
            return
        try:
            from kivy.core.clipboard import Clipboard

            Clipboard.copy(text)
        except Exception:
            if not self._copy_to_android_clipboard(text):
                if self.root_widget is not None:
                    self.root_widget.toast("Copie impossible sur cet appareil.")
                return
        if self.root_widget is not None:
            self.root_widget.toast(f"{label} copié")

    @staticmethod
    def _copy_to_android_clipboard(text: str) -> bool:
        try:  # pragma: no cover - dépend de l'APK
            from android import mActivity  # type: ignore
            from jnius import autoclass  # type: ignore

            Context = autoclass("android.content.Context")
            ClipData = autoclass("android.content.ClipData")
            clip = ClipData.newPlainText("Jarvis", text)
            clipboard = mActivity.getSystemService(Context.CLIPBOARD_SERVICE)
            if clipboard is None:
                return False
            clipboard.setPrimaryClip(clip)
            return True
        except Exception:
            return False

    def _choose_command(self, spec: CommandSpec) -> None:
        if spec.name in {"/quit", "/clear"}:
            self.execute_command(spec.name)
            return
        if spec.choices:
            # Les commandes à choix restent utilisables en tapant leur argument.
            CommandPrompt(spec, lambda value: self.execute_command(f"{spec.name} {value}".strip())).open()
            return
        if spec.needs_arg or spec.name in {"/audit", "/warmup"}:
            CommandPrompt(spec, lambda value: self.execute_command(f"{spec.name} {value}".strip())).open()
            return
        self.execute_command(spec.name)

    def execute_command(self, line: str) -> None:
        line = (line or "").strip()
        if not line.startswith("/"):
            line = "/" + line
        if line in {"/quit", "/exit", "/q"}:
            self.stop()
            return
        if line == "/clear":
            if self.root_widget is not None:
                self.root_widget.clear()
            return
        if self.session is None:
            self.root_widget.add_system("Le modèle n'est pas encore prêt.")
            return
        if self._busy:
            self.root_widget.add_system("Patiente, Jarvis est déjà occupé.")
            return
        self._busy = True
        self.root_widget.set_ready(False)
        self.root_widget.set_status("commande…")
        self.root_widget.set_busy(True)
        self.root_widget.add_message(line, "user")
        thread = threading.Thread(target=self._command_worker, args=(line,), daemon=True)
        thread.start()

    def _command_worker(self, line: str) -> None:
        try:
            result = self.session.command(line)
        except Exception as exc:
            result = CommandResult(status="error", message=f"{type(exc).__name__}: {exc}")
        Clock.schedule_once(lambda _dt: self._command_done(result), 0)

    def _command_done(self, result: CommandResult) -> None:
        self._busy = False
        if self.root_widget is None:
            return
        if result.status == "quit":
            self.stop()
            return
        if result.status == "clear":
            self.root_widget.set_busy(False)
            self.root_widget.clear()
            self.root_widget.set_ready(True)
            self.root_widget.set_status("prêt")
            return
        self.root_widget.set_busy(False)
        if result.message:
            self.root_widget.add_message(result.message, "assistant")
        if result.status == "error":
            self.root_widget.set_status("erreur")
        else:
            self.root_widget.set_status("prêt")
        self.root_widget.set_ready(True)

    # ------------------------------------------------------------------
    # Confirmations
    # ------------------------------------------------------------------
    def _approval_provider(self, request: ApprovalRequest) -> bool:
        if self.root_widget is None:
            return False
        done = threading.Event()
        result = {"approved": False}

        def answer(value: bool) -> None:
            result["approved"] = bool(value)
            done.set()

        def show(_dt=None) -> None:
            ConfirmModal(request, answer).open()

        Clock.schedule_once(show, 0)
        # Un utilisateur peut laisser le dialogue ouvert longtemps ; le thread
        # de l'agent reste bloqué pendant ce temps, comme pour le TUI.
        if not done.wait(timeout=600):
            return False
        return result["approved"]

    def on_stop(self) -> None:
        self._closing = True
        if self._personal_sync_event is not None:
            self._personal_sync_event.cancel()
            self._personal_sync_event = None
        if self._personal_event_trigger is not None:
            self._personal_event_trigger.cancel()
            self._personal_event_trigger = None
        if self._personal_event_bridge is not None:
            try:
                self._personal_event_bridge.stop()
            except Exception:
                pass
            self._personal_event_bridge = None
        if self.root_widget is not None:
            self.root_widget.set_busy(False)
        if self.session is not None:
            try:
                self.session.close()
            except Exception:
                pass
            self.session = None


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="jarvis-gui",
        description="Interface graphique autonome de Jarvis.",
    )
    parser.add_argument("--data-dir", help="Répertoire de données Jarvis")
    args = parser.parse_args(argv)
    JarvisApp(data_dir=args.data_dir).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
