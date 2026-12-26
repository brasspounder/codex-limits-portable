# -*- coding: utf-8 -*-
"""
Floating Codex Limits overlay (PySide6) for OpenAI.Codex Desktop on Windows 11.
- Attaches a compact clickable pill badge to the top-right titlebar of Codex (left of minimize)
- Hides automatically when Codex is minimized, hidden, closed, or covered by another window
- Clicking opens a frosted-dark card panel with 5 account slots, 5h/weekly bars, reset countdowns,
  plus 1-click account switch and browser login into any slot
- Launched & closed together with Codex via codex-launcher/start_codex.pyw (no autostart, no tray icon)
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any

DIR_PATH = os.path.dirname(os.path.abspath(__file__))
if DIR_PATH not in sys.path:
    sys.path.insert(0, DIR_PATH)

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from codex_limits_core import (
    CREATE_NO_WINDOW,
    DEFAULT_INACTIVE_REFRESH_INTERVAL_SEC,
    DEFAULT_LANGUAGE,
    DEFAULT_PANEL_OPEN_REFRESH_AGE_SEC,
    DEFAULT_REFRESH_INTERVAL_SEC,
    DEFAULT_X_OFFSET_FROM_RIGHT,
    DEFAULT_Y_OFFSET_FROM_TOP,
    MAX_SLOTS,
    LimitWindow,
    SlotStatus,
    SlotStore,
    SwitchLock,
    classify_rpc_error,
    compute_summary,
    find_codex_cli_exe,
    find_codex_desktop_exe,
    format_plan_label,
    format_reset_eta,
    format_updated_time,
    is_switch_lock_active,
    log_event,
    normalize_language,
    query_codex_home,
    sanitize_text,
    translate_backend_message,
)
from window_tracker import (
    CodexWindowTracker,
    acquire_single_instance_mutex,
    apply_overlay_exstyle,
    apply_win11_round_and_acrylic,
    compute_badge_geometry,
    get_window_rect,
    is_region_occluded,
    physical_to_logical,
    raise_topmost_keep_geom,
    release_mutex,
    set_foreground_window,
    terminate_codex_desktop_processes,
)

MUTEX_NAME = "Local\\RedmiBook_CodexLimitsOverlay"

COLOR_GREEN = "#32d74b"
COLOR_YELLOW = "#ffd60a"
COLOR_RED = "#ff5f57"
COLOR_GRAY = "#8e8e93"
COLOR_AMBER = "#ff9f0a"
COLOR_TEXT = "#f5f5f7"
COLOR_MUTED = "#a1a1aa"
COLOR_TRACK = "#3a3a40"


def state_color(state: str) -> str:
    if state == "free":
        return COLOR_GREEN
    if state == "warn":
        return COLOR_YELLOW
    if state == "exhausted":
        return COLOR_RED
    if state == "logging_in":
        return "#64d2ff"
    if state == "error":
        return COLOR_AMBER
    return COLOR_GRAY


def pct_color(pct: int) -> str:
    if pct >= 100:
        return COLOR_RED
    if pct >= 80:
        return COLOR_YELLOW
    return COLOR_GREEN


UI_TEXT: dict[str, dict[str, str]] = {
    "ru": {
        "panel_title": "Лимиты Codex",
        "loading": "загрузка…",
        "refreshing": "обновление…",
        "updated_at": "обновлено в {ts}",
        "never_updated": "не обновлялось",
        "refresh_tip": "Обновить сейчас",
        "settings_tip": "Настройки",
        "close_tip": "Свернуть панель",
        "mode_remaining": "Осталось %",
        "mode_used": "Израсходовано %",
        "lang_ru": "Русский (RU)",
        "lang_en": "English (EN)",
        "footer_hint": "Shift+перетаскивание значка меняет позицию  •  {refresh_hint}",
        "refresh_hint": "авто {active_m}м / {inactive_m}м",
        "badge_tooltip": "Лимиты Codex — клик открывает панель (Shift+перетаскивание меняет позицию)",
        "badge_empty": "0 акк",
        "menu_toggle_panel": "Открыть / скрыть панель",
        "menu_refresh": "Обновить лимиты",
        "menu_reset_pos": "Сбросить позицию значка",
        "menu_quit": "Выход из виджета",
        "active": "Активен",
        "dup": "Дубль №{num}",
        "cap_5h": "5 часов",
        "cap_week": "Неделя",
        "cap_hours": "{n} ч",
        "cap_days": "{n} д",
        "btn_cancel": "Отмена",
        "btn_login": "Войти",
        "btn_retry": "Повтор",
        "btn_switch": "Выбрать",
        "msg_logging_in": "Откройте браузер и завершите вход в аккаунт…",
        "msg_not_signed_in": "В этом слоте нет входа в аккаунт",
        "msg_loading_limits": "Загрузка лимитов…",
        "msg_no_data": "Нет данных о лимитах",
        "card_rename": "Переименовать…",
        "card_relogin": "Войти заново",
        "card_login": "Войти",
        "card_clear": "Очистить слот",
        "note_recovery": "Требуется восстановление после сбоя переключения",
        "note_busy": "Дождитесь завершения текущей операции…",
        "note_finish_login": "Сначала завершите или отмените вход в слоте",
        "note_switching": "Переключаю на «{label}»…",
        "note_active": "Активен: {label}",
        "note_switch_failed": "Не удалось переключить: {err}",
        "note_no_codex_cli": "Не найден codex.exe для входа",
        "note_browser_login": "Завершите вход в браузере для «{label}»",
        "note_relogin_deferred": "Вход обновлён: {label} — применю после текущей операции",
        "note_relogin_applying": "Вход обновлён: {label} — применяю…",
        "note_login_ok": "Вход выполнен: {label}",
        "note_login_failed": "Вход не выполнен",
        "note_cant_clear_active": "Нельзя очистить активный слот",
        "note_cant_clear_busy": "Нельзя очистить слот во время операции",
        "note_cleared": "Слот «{label}» очищен",
        "note_pos_saved": "Позиция значка сохранена",
        "dlg_rename_title": "Переименовать слот",
        "dlg_rename_label": "Название слота:",
        "dlg_clear_title": "Очистить слот",
        "dlg_clear_body": "Удалить сохранённый вход для «{label}»?\n(Активный вход в Codex не затрагивается.)",
    },
    "en": {
        "panel_title": "Codex Limits",
        "loading": "loading…",
        "refreshing": "refreshing…",
        "updated_at": "updated at {ts}",
        "never_updated": "never updated",
        "refresh_tip": "Refresh now",
        "settings_tip": "Settings",
        "close_tip": "Collapse panel",
        "mode_remaining": "Remaining %",
        "mode_used": "Used %",
        "lang_ru": "Русский (RU)",
        "lang_en": "English (EN)",
        "footer_hint": "Shift+drag badge to reposition  •  {refresh_hint}",
        "refresh_hint": "auto {active_m}m / {inactive_m}m",
        "badge_tooltip": "Codex Limits — click to toggle panel (Shift+drag to reposition)",
        "badge_empty": "0 acc",
        "menu_toggle_panel": "Open / hide panel",
        "menu_refresh": "Refresh limits",
        "menu_reset_pos": "Reset badge position",
        "menu_quit": "Exit widget",
        "active": "Active",
        "dup": "Dup #{num}",
        "cap_5h": "5 hours",
        "cap_week": "Week",
        "cap_hours": "{n}h",
        "cap_days": "{n}d",
        "btn_cancel": "Cancel",
        "btn_login": "Sign in",
        "btn_retry": "Retry",
        "btn_switch": "Switch",
        "msg_logging_in": "Open your browser to finish signing in…",
        "msg_not_signed_in": "Not signed in to this slot",
        "msg_loading_limits": "Loading limits…",
        "msg_no_data": "No limit data",
        "card_rename": "Rename…",
        "card_relogin": "Sign in again",
        "card_login": "Sign in",
        "card_clear": "Clear slot",
        "note_recovery": "Recovery required after failed switch",
        "note_busy": "Wait for the current operation to finish…",
        "note_finish_login": "Finish or cancel the active slot sign-in first",
        "note_switching": "Switching to \"{label}\"…",
        "note_active": "Active: {label}",
        "note_switch_failed": "Switch failed: {err}",
        "note_no_codex_cli": "codex.exe not found for sign-in",
        "note_browser_login": "Finish signing in via browser for \"{label}\"",
        "note_relogin_deferred": "Sign-in updated: {label} — applying after current task",
        "note_relogin_applying": "Sign-in updated: {label} — applying…",
        "note_login_ok": "Signed in: {label}",
        "note_login_failed": "Sign-in did not complete",
        "note_cant_clear_active": "Cannot clear the active slot",
        "note_cant_clear_busy": "Cannot clear a slot during an operation",
        "note_cleared": "Slot \"{label}\" cleared",
        "note_pos_saved": "Badge position saved",
        "dlg_rename_title": "Rename slot",
        "dlg_rename_label": "Slot name:",
        "dlg_clear_title": "Clear slot",
        "dlg_clear_body": "Remove saved sign-in for \"{label}\"?\n(Active Codex login is not affected.)",
    },
}


def tr(key: str, lang: str = DEFAULT_LANGUAGE, **kwargs: Any) -> str:
    norm = normalize_language(lang)
    table = UI_TEXT.get(norm, UI_TEXT["en"])
    template = table.get(key, UI_TEXT["en"].get(key, key))
    return template.format(**kwargs) if kwargs else template


def display_slot_label(label: str, lang: str = DEFAULT_LANGUAGE) -> str:
    if normalize_language(lang) == "en" and label == "Codex (основной)":
        return "Codex (main)"
    return label


def _menu_check_prefix(checked: bool) -> str:
    return "✓  " if checked else "     "


class ProgressBarWidget(QWidget):
    """Rounded thin progress bar matching the screenshot aesthetic."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._percent = 0
        self._color = QColor(COLOR_GREEN)
        self.setFixedHeight(7)
        self.setMinimumWidth(100)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_value(self, percent: int, hex_color: str) -> None:
        clamped = max(0, min(100, int(percent)))
        if clamped != self._percent or QColor(hex_color) != self._color:
            self._percent = clamped
            self._color = QColor(hex_color)
            self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        h = self.height()
        radius = h / 2.0

        track_path = QPainterPath()
        track_path.addRoundedRect(0, 0, w, h, radius, radius)
        painter.fillPath(track_path, QColor(255, 255, 255, 28))

        if self._percent > 0:
            fill_w = max(h, w * (self._percent / 100.0))
            fill_w = min(w, fill_w)
            fill_path = QPainterPath()
            fill_path.addRoundedRect(0, 0, fill_w, h, radius, radius)
            painter.fillPath(fill_path, self._color)


class StatusDot(QWidget):
    def __init__(self, diameter: int = 8, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = QColor(COLOR_GRAY)
        self._diameter = diameter
        self.setFixedSize(diameter + 2, diameter + 2)

    def set_color(self, hex_color: str) -> None:
        c = QColor(hex_color)
        if c != self._color:
            self._color = c
            self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self._color)
        d = self._diameter
        x = (self.width() - d) / 2.0
        y = (self.height() - d) / 2.0
        painter.drawEllipse(x, y, d, d)


class LimitRowWidget(QWidget):
    """Single '5 часов' / 'Неделя' bar row."""

    def __init__(self, caption: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.caption_lbl = QLabel(caption)
        self.caption_lbl.setFixedWidth(48)
        self.caption_lbl.setStyleSheet(f"color: {COLOR_MUTED}; font-size: 11px; background: transparent;")

        self.bar = ProgressBarWidget()

        self.pct_lbl = QLabel("0%")
        self.pct_lbl.setFixedWidth(34)
        self.pct_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.pct_lbl.setStyleSheet(f"color: {COLOR_GREEN}; font-size: 11px; font-weight: 600; background: transparent;")

        self.eta_lbl = QLabel("")
        self.eta_lbl.setFixedWidth(112)
        self.eta_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.eta_lbl.setStyleSheet(f"color: {COLOR_MUTED}; font-size: 11px; background: transparent;")

        layout.addWidget(self.caption_lbl)
        layout.addWidget(self.bar, 1)
        layout.addWidget(self.pct_lbl)
        layout.addWidget(self.eta_lbl)

        self._window: LimitWindow | None = None
        self._lang: str = DEFAULT_LANGUAGE

    def update_window(
        self,
        caption: str,
        window: LimitWindow | None,
        display_mode: str = "remaining",
        now: float | None = None,
        lang: str = DEFAULT_LANGUAGE,
    ) -> None:
        self._window = window
        self._lang = normalize_language(lang)
        if window is None:
            self.hide()
            return
        self.show()
        self.caption_lbl.setText(caption)
        col = pct_color(window.used_percent)
        shown_pct = (100 - window.used_percent) if display_mode == "remaining" else window.used_percent
        self.bar.set_value(shown_pct, col)
        self.pct_lbl.setText(f"{shown_pct}%")
        self.pct_lbl.setStyleSheet(f"color: {col}; font-size: 11px; font-weight: 600; background: transparent;")
        self.eta_lbl.setText(format_reset_eta(window.resets_at, now=now, lang=self._lang))

    def refresh_eta_only(self, now: float | None = None, lang: str | None = None) -> None:
        use_lang = self._lang if lang is None else normalize_language(lang)
        if self._window is not None and self.isVisible():
            self.eta_lbl.setText(format_reset_eta(self._window.resets_at, now=now, lang=use_lang))


class SlotCardWidget(QWidget):
    switchRequested = Signal(int)
    loginRequested = Signal(int)
    cancelLoginRequested = Signal(int)
    renameRequested = Signal(int)
    clearRequested = Signal(int)
    retryRequested = Signal(int)

    def __init__(self, slot_id: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.slot_id = slot_id
        self.setObjectName("SlotCard")
        self.setAttribute(Qt.WA_StyledBackground, True)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 9, 12, 10)
        root.setSpacing(6)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(7)

        self.dot = StatusDot(8)
        self.title_lbl = QLabel("")
        self.title_lbl.setStyleSheet(f"color: {COLOR_TEXT}; font-size: 12px; font-weight: 600; background: transparent;")

        self.active_chip = QLabel("Активен")
        self.active_chip.setStyleSheet(
            "color: #9be9a8; background: rgba(50, 215, 75, 0.16); "
            "border: 1px solid rgba(50, 215, 75, 0.35); border-radius: 6px; "
            "padding: 1px 6px; font-size: 10px; font-weight: 600;"
        )
        self.active_chip.hide()

        self.dup_chip = QLabel("")
        self.dup_chip.setStyleSheet(
            "color: #ffd60a; background: rgba(255, 214, 10, 0.14); "
            "border: 1px solid rgba(255, 214, 10, 0.32); border-radius: 6px; "
            "padding: 1px 6px; font-size: 10px;"
        )
        self.dup_chip.hide()

        self.plan_lbl = QLabel("")
        self.plan_lbl.setStyleSheet(f"color: {COLOR_MUTED}; font-size: 11px; background: transparent;")

        self.action_btn = QPushButton("")
        self.action_btn.setCursor(Qt.PointingHandCursor)
        self.action_btn.setFixedHeight(22)
        self.action_btn.clicked.connect(self._on_action_clicked)

        self.menu_btn = QPushButton("⋯")
        self.menu_btn.setCursor(Qt.PointingHandCursor)
        self.menu_btn.setFixedSize(22, 22)
        self.menu_btn.setStyleSheet(
            "QPushButton { color: #b4b4bc; background: transparent; border: none; border-radius: 6px; font-size: 13px; }"
            "QPushButton:hover { color: #ffffff; background: rgba(255,255,255,0.12); }"
        )
        self.menu_btn.clicked.connect(self._open_menu)

        header.addWidget(self.dot)
        header.addWidget(self.title_lbl)
        header.addWidget(self.active_chip)
        header.addWidget(self.dup_chip)
        header.addStretch(1)
        header.addWidget(self.plan_lbl)
        header.addWidget(self.action_btn)
        header.addWidget(self.menu_btn)

        self.row_primary = LimitRowWidget("5 часов")
        self.row_secondary = LimitRowWidget("Неделя")

        self.msg_lbl = QLabel("")
        self.msg_lbl.setWordWrap(True)
        self.msg_lbl.setStyleSheet(f"color: {COLOR_MUTED}; font-size: 11px; background: transparent;")
        self.msg_lbl.hide()

        root.addLayout(header)
        root.addWidget(self.row_primary)
        root.addWidget(self.row_secondary)
        root.addWidget(self.msg_lbl)

        self._mode = "empty"
        self._signed_in = False
        self._is_active = False
        self._lang = DEFAULT_LANGUAGE

    def _style_card(self, is_active: bool) -> None:
        if is_active:
            self.setStyleSheet(
                "#SlotCard { background: rgba(255, 255, 255, 0.085); "
                "border: 1px solid rgba(50, 215, 75, 0.42); border-radius: 12px; }"
            )
        else:
            self.setStyleSheet(
                "#SlotCard { background: rgba(255, 255, 255, 0.048); "
                "border: 1px solid rgba(255, 255, 255, 0.085); border-radius: 12px; }"
            )

    def _style_action_btn(self, kind: str) -> None:
        if kind == "switch":
            self.action_btn.setStyleSheet(
                "QPushButton { color: #f5f5f7; background: rgba(255,255,255,0.10); "
                "border: 1px solid rgba(255,255,255,0.16); border-radius: 6px; "
                "padding: 0 9px; font-size: 10.5px; font-weight: 500; }"
                "QPushButton:hover { background: rgba(255,255,255,0.19); }"
            )
        elif kind == "login":
            self.action_btn.setStyleSheet(
                "QPushButton { color: #e8f5ff; background: rgba(10,132,255,0.28); "
                "border: 1px solid rgba(100,180,255,0.45); border-radius: 6px; "
                "padding: 0 9px; font-size: 10.5px; font-weight: 600; }"
                "QPushButton:hover { background: rgba(10,132,255,0.42); }"
            )
        elif kind == "cancel":
            self.action_btn.setStyleSheet(
                "QPushButton { color: #ffd2d0; background: rgba(255,95,87,0.22); "
                "border: 1px solid rgba(255,95,87,0.42); border-radius: 6px; "
                "padding: 0 9px; font-size: 10.5px; font-weight: 600; }"
                "QPushButton:hover { background: rgba(255,95,87,0.34); }"
            )
        else:
            self.action_btn.setStyleSheet(
                "QPushButton { color: #ffd60a; background: rgba(255,214,10,0.14); "
                "border: 1px solid rgba(255,214,10,0.30); border-radius: 6px; "
                "padding: 0 9px; font-size: 10.5px; }"
                "QPushButton:hover { background: rgba(255,214,10,0.25); }"
            )

    def update_status(
        self,
        status: SlotStatus,
        busy_switching: bool = False,
        display_mode: str = "remaining",
        now: float | None = None,
        lang: str = DEFAULT_LANGUAGE,
    ) -> None:
        self._lang = normalize_language(lang)
        self._signed_in = status.signed_in
        self._is_active = status.is_active
        self._style_card(status.is_active)
        self.dot.set_color(state_color(status.state))
        self.title_lbl.setText(display_slot_label(status.label, self._lang))
        self.plan_lbl.setText(format_plan_label(status.plan_type) if status.signed_in else "")
        self.active_chip.setText(tr("active", self._lang))
        self.active_chip.setVisible(status.is_active and status.signed_in)

        if status.duplicate_of is not None:
            self.dup_chip.setText(tr("dup", self._lang, num=status.duplicate_of))
            self.dup_chip.show()
        else:
            self.dup_chip.hide()

        self.action_btn.setEnabled(not busy_switching or status.logging_in)

        if status.logging_in:
            self._mode = "cancel"
            self.action_btn.setText(tr("btn_cancel", self._lang))
            self._style_action_btn("cancel")
            self.action_btn.show()
            self.row_primary.hide()
            self.row_secondary.hide()
            self.msg_lbl.setText(tr("msg_logging_in", self._lang))
            self.msg_lbl.setStyleSheet("color: #8fd9ff; font-size: 11px; background: transparent;")
            self.msg_lbl.show()
            return

        if not status.signed_in:
            self._mode = "login"
            self.action_btn.setText(tr("btn_login", self._lang))
            self._style_action_btn("login")
            self.action_btn.show()
            self.row_primary.hide()
            self.row_secondary.hide()
            self.msg_lbl.setText(tr("msg_not_signed_in", self._lang))
            self.msg_lbl.setStyleSheet(f"color: {COLOR_MUTED}; font-size: 11px; background: transparent;")
            self.msg_lbl.show()
            return

        if status.error and not status.primary and not status.secondary:
            self._mode = "retry"
            self.action_btn.setText(tr("btn_retry", self._lang))
            self._style_action_btn("retry")
            self.action_btn.show()
            self.row_primary.hide()
            self.row_secondary.hide()
            self.msg_lbl.setText(sanitize_text(translate_backend_message(status.error, self._lang), 120))
            self.msg_lbl.setStyleSheet(f"color: {COLOR_AMBER}; font-size: 11px; background: transparent;")
            self.msg_lbl.show()
            return

        if status.state == "unknown":
            self._mode = "retry"
            self.action_btn.setText(tr("btn_retry", self._lang))
            self._style_action_btn("retry")
            self.action_btn.show()
            self.row_primary.hide()
            self.row_secondary.hide()
            self.msg_lbl.setText(tr("msg_loading_limits" if status.loading else "msg_no_data", self._lang))
            self.msg_lbl.setStyleSheet(f"color: {COLOR_MUTED}; font-size: 11px; background: transparent;")
            self.msg_lbl.show()
            return

        # Signed in with rate limit windows
        self.msg_lbl.hide()
        if status.is_active:
            self._mode = "active"
            self.action_btn.hide()
        else:
            self._mode = "switch"
            self.action_btn.setText(tr("btn_switch", self._lang))
            self._style_action_btn("switch")
            self.action_btn.show()

        prim_caption = tr("cap_5h", self._lang)
        if status.primary and not status.primary.is_five_hour:
            if status.primary.is_weekly:
                prim_caption = tr("cap_week", self._lang)
            elif status.primary.window_mins > 0:
                prim_caption = tr("cap_hours", self._lang, n=status.primary.window_mins // 60)
        self.row_primary.update_window(
            prim_caption, status.primary, display_mode=display_mode, now=now, lang=self._lang
        )

        sec_caption = tr("cap_week", self._lang)
        if status.secondary and not status.secondary.is_weekly and status.secondary.window_mins > 0:
            sec_caption = tr("cap_days", self._lang, n=max(1, status.secondary.window_mins // 1440))
        self.row_secondary.update_window(
            sec_caption, status.secondary, display_mode=display_mode, now=now, lang=self._lang
        )

        if status.loading and not status.primary and not status.secondary:
            self.msg_lbl.setText(tr("msg_loading_limits", self._lang))
            self.msg_lbl.setStyleSheet(f"color: {COLOR_MUTED}; font-size: 11px; background: transparent;")
            self.msg_lbl.show()

    def refresh_etas(self, now: float | None = None, lang: str | None = None) -> None:
        self.row_primary.refresh_eta_only(now=now, lang=lang)
        self.row_secondary.refresh_eta_only(now=now, lang=lang)

    def _on_action_clicked(self) -> None:
        if self._mode == "switch":
            self.switchRequested.emit(self.slot_id)
        elif self._mode == "login":
            self.loginRequested.emit(self.slot_id)
        elif self._mode == "cancel":
            self.cancelLoginRequested.emit(self.slot_id)
        elif self._mode == "retry":
            self.retryRequested.emit(self.slot_id)

    def _open_menu(self) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #26262b; color: #f5f5f7; border: 1px solid rgba(255,255,255,0.14); "
            "border-radius: 8px; padding: 4px; font-size: 12px; }"
            "QMenu::item { padding: 5px 14px; border-radius: 5px; }"
            "QMenu::item:selected { background: rgba(255,255,255,0.14); }"
        )
        act_rename = menu.addAction(tr("card_rename", self._lang))
        act_relogin = menu.addAction(tr("card_relogin" if self._signed_in else "card_login", self._lang))
        act_clear = menu.addAction(tr("card_clear", self._lang))
        act_clear.setEnabled(self._signed_in and not self._is_active)
        if not self._signed_in:
            act_clear.setVisible(False)
        chosen = menu.exec(self.menu_btn.mapToGlobal(QPoint(0, self.menu_btn.height())))
        if chosen == act_rename:
            self.renameRequested.emit(self.slot_id)
        elif chosen == act_relogin:
            self.loginRequested.emit(self.slot_id)
        elif chosen == act_clear:
            self.clearRequested.emit(self.slot_id)


class RefreshWorker(QThread):
    finishedAll = Signal(list, float, int)

    def __init__(
        self,
        store: SlotStore,
        codex_exe: str | None,
        generation: int,
        only_slot_id: int | None = None,
    ) -> None:
        super().__init__()
        self.store = store
        self.codex_exe = codex_exe
        self.generation = generation
        self.only_slot_id = only_slot_id

    def run(self) -> None:
        slots = self.store.get_slots()
        active_id = self.store.get_active_slot()
        targets = [s for s in slots if self.only_slot_id is None or s["id"] == self.only_slot_id]
        results: dict[int, SlotStatus] = {}

        def task(slot_meta: dict[str, Any]) -> SlotStatus:
            sid = slot_meta["id"]
            is_act = (sid == active_id)
            home = self.store.effective_home_for_slot(sid)
            status = query_codex_home(
                self.codex_exe,
                home,
                slot_id=sid,
                label=slot_meta["label"],
                is_active=is_act,
                timeout_sec=18.0,
            )
            if status.signed_in and status.account_fingerprint:
                if is_act:
                    if self.store.get_active_slot() == active_id:
                        self.store.sync_live_to_active_slot(live_fingerprint=status.account_fingerprint)
                else:
                    self.store.set_slot_fingerprint(sid, status.account_fingerprint)
            return status

        with ThreadPoolExecutor(max_workers=min(3, max(1, len(targets)))) as pool:
            futs = {pool.submit(task, s): s["id"] for s in targets}
            for fut in as_completed(futs):
                sid = futs[fut]
                try:
                    results[sid] = fut.result()
                except Exception as exc:
                    meta = next(s for s in targets if s["id"] == sid)
                    results[sid] = SlotStatus(
                        slot_id=sid,
                        label=meta["label"],
                        is_active=(sid == active_id),
                        signed_in=self.store.has_slot_auth(sid),
                        error=f"Ошибка опроса ({type(exc).__name__})",
                        updated_at=time.time(),
                    )

        ordered = [results[s["id"]] for s in targets if s["id"] in results]
        self.finishedAll.emit(ordered, time.time(), self.generation)


class LoginWorker(QThread):
    finishedLogin = Signal(int, bool, str)

    def __init__(self, codex_exe: str, slot_dir: str, slot_id: int) -> None:
        super().__init__()
        self.codex_exe = codex_exe
        self.slot_dir = slot_dir
        self.slot_id = slot_id
        self._cancelled = False
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
            p = self._proc
        if p and p.poll() is None:
            try:
                p.terminate()
            except Exception:
                pass

    def run(self) -> None:
        ok = False
        msg = "Вход не завершился"
        proc: subprocess.Popen[str] | None = None
        try:
            with self._lock:
                if self._cancelled:
                    msg = "Вход отменён"
                    return
            os.makedirs(self.slot_dir, exist_ok=True)
            env = os.environ.copy()
            env["CODEX_HOME"] = self.slot_dir
            with self._lock:
                if self._cancelled:
                    msg = "Вход отменён"
                    return
                proc = subprocess.Popen(
                    [self.codex_exe, "-c", 'cli_auth_credentials_store="file"', "login"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    env=env,
                    creationflags=CREATE_NO_WINDOW,
                )
                self._proc = proc

            # communicate() drains both stdout and stderr concurrently (prevents 64KB pipe deadlock)
            _out, err_raw = proc.communicate(timeout=300)
            rc = proc.returncode
            with self._lock:
                cancelled = self._cancelled
            if cancelled:
                msg = "Вход отменён"
            elif rc == 0 and os.path.isfile(os.path.join(self.slot_dir, "auth.json")):
                ok = True
                msg = ""
            else:
                msg = classify_rpc_error(err_raw or "", fallback="Вход не завершился")
        except subprocess.TimeoutExpired:
            self.cancel()
            msg = "Истекло время ожидания входа (5 мин)"
        except Exception as exc:
            self.cancel()
            msg = f"Ошибка входа ({type(exc).__name__})"
        finally:
            if proc is not None:
                try:
                    if proc.poll() is None:
                        try:
                            proc.terminate()
                            proc.communicate(timeout=2)
                        except Exception:
                            try:
                                proc.kill()
                                proc.communicate(timeout=2)
                            except Exception:
                                pass
                except Exception:
                    pass
                for st_name in ("stdout", "stderr"):
                    stream = getattr(proc, st_name, None)
                    if stream is not None and hasattr(stream, "close"):
                        try:
                            stream.close()
                        except Exception:
                            pass
            with self._lock:
                self._proc = None
            self.finishedLogin.emit(self.slot_id, ok, msg)


class SwitchWorker(QThread):
    finishedSwitch = Signal(int, bool, str)

    def __init__(self, store: SlotStore, target_slot_id: int, live_fp: str | None = None) -> None:
        super().__init__()
        self.store = store
        self.target_slot_id = target_slot_id
        self.live_fp = live_fp

    def run(self) -> None:
        ok = False
        err_msg = ""
        lock: SwitchLock | None = None
        acquired = False
        desktop_exe: str | None = None
        terminated_codex = False
        spawned_codex = False
        try:
            desktop_exe = find_codex_desktop_exe()
            if not desktop_exe:
                err_msg = "Не найден OpenAI.Codex (ChatGPT.exe)"
                return

            lock = SwitchLock(self.store.slots_root)
            acquired = bool(lock.acquire())
            if not acquired:
                err_msg = "Другое переключение уже выполняется"
                return

            terminated_codex = True
            stopped = terminate_codex_desktop_processes(timeout_sec=6.0)
            if not stopped:
                err_msg = "Не удалось остановить текущий Codex"
                return
            if not lock.touch():
                err_msg = "Потеряна блокировка переключения"
                return
            # verified_live=False guarantees stale cached identity never overwrites the previous slot
            applied, err = self.store.apply_slot_to_live(
                self.target_slot_id,
                live_fingerprint=None,
                verified_live=False,
            )
            if not applied:
                err_msg = err
                return
            lock.touch()
            subprocess.Popen([desktop_exe])
            spawned_codex = True
            log_event(f"Switch slot={self.target_slot_id}: spawned ChatGPT.exe, waiting for window")
            wait_tracker = CodexWindowTracker()
            deadline = time.monotonic() + 20.0
            window_found = False
            while time.monotonic() < deadline:
                lock.touch()
                if wait_tracker.find_main_window() is not None:
                    log_event(f"Switch slot={self.target_slot_id}: new window detected")
                    window_found = True
                    break
                time.sleep(0.4)
            if window_found:
                ok = True
                err_msg = ""
            else:
                log_event(f"Switch slot={self.target_slot_id}: window wait timed out")
                ok = False
                err_msg = "Аккаунт переключён, но окно Codex не появилось"
        except Exception as exc:
            log_event(f"Switch slot={self.target_slot_id} error: {type(exc).__name__}")
            ok = False
            err_msg = f"Ошибка переключения ({type(exc).__name__})"
        finally:
            if terminated_codex and not spawned_codex and desktop_exe:
                try:
                    subprocess.Popen([desktop_exe])
                    log_event(f"Switch slot={self.target_slot_id}: respawned ChatGPT.exe after abort")
                except Exception:
                    pass
            if lock is not None and acquired:
                try:
                    lock.release()
                except Exception:
                    pass
            self.finishedSwitch.emit(self.target_slot_id, ok, err_msg)


BADGE_HEIGHT = 16
BADGE_MIN_WIDTH = 28


class BadgeWindow(QWidget):
    clicked = Signal()
    dragMoved = Signal(int, int)
    dragFinished = Signal()
    refreshRequested = Signal()
    resetPosRequested = Signal()
    quitRequested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setCursor(Qt.PointingHandCursor)

        self._hover = False
        self._menu_open = False
        self._press_pos: QPoint | None = None
        self._dragging = False
        self._did_drag = False
        self._hwnd = 0
        self._lang = DEFAULT_LANGUAGE
        self._summary_text = "—/5"
        self._display_text = "--"

        self._font = QFont("Segoe UI")
        self._font.setPointSizeF(9.6)
        self._font.setWeight(QFont.DemiBold)

        self._sync_size()
        self.setToolTip(tr("badge_tooltip", self._lang))

    @property
    def is_menu_open(self) -> bool:
        return self._menu_open

    @property
    def summary_text(self) -> str:
        return self._summary_text

    @property
    def display_text(self) -> str:
        return self._display_text

    def _sync_size(self) -> None:
        fm = QFontMetrics(self._font)
        w = max(BADGE_MIN_WIDTH, fm.horizontalAdvance(self._display_text) + 10)
        if self.width() != w or self.height() != BADGE_HEIGHT:
            self.setFixedSize(w, BADGE_HEIGHT)

    def ensure_native_style(self) -> int:
        if not self._hwnd:
            self._hwnd = int(self.winId())
            apply_overlay_exstyle(self._hwnd)
        return self._hwnd

    def update_summary(self, summary: dict[str, Any], loading: bool = False, lang: str = DEFAULT_LANGUAGE) -> None:
        self._lang = normalize_language(lang)
        signed = summary["signed_count"]
        free = summary["free_count"]
        pct = summary["active_pct"]
        if loading and signed == 0:
            txt = "…"
            disp = "…"
        elif pct is not None:
            txt = f"{free}/{signed} · {pct}%"
            disp = f"{pct}%"
        elif signed > 0:
            txt = f"{free}/{signed}"
            disp = "--"
        else:
            txt = tr("badge_empty", self._lang)
            disp = "--"
        self._summary_text = txt
        self._display_text = disp
        self._sync_size()
        self.setToolTip(f"{txt} — {tr('badge_tooltip', self._lang)}")
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        rect = QRectF(0.0, 0.0, float(self.width()), float(self.height()))
        path = QPainterPath()
        path.addRoundedRect(rect, 3.5, 3.5)
        bg = QColor(38, 38, 44, 250) if self._hover else QColor(22, 22, 26, 242)
        p.fillPath(path, bg)
        p.setFont(self._font)
        p.setPen(QColor(COLOR_YELLOW))
        p.drawText(self.rect(), Qt.AlignCenter, self._display_text)

    def enterEvent(self, _event) -> None:
        self._hover = True
        self.update()

    def leaveEvent(self, _event) -> None:
        self._hover = False
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._press_pos = event.globalPosition().toPoint()
            self._did_drag = False
            self._dragging = bool(event.modifiers() & Qt.ShiftModifier)
            event.accept()
        elif event.button() == Qt.RightButton:
            event.accept()

    def _open_context_menu(self, global_pos: QPoint) -> None:
        if self._menu_open:
            return
        self._menu_open = True
        menu = QMenu(None)
        try:
            menu.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
            menu.setStyleSheet(
                "QMenu { background: #26262b; color: #f5f5f7; border: 1px solid rgba(255,255,255,0.14); "
                "border-radius: 8px; padding: 4px; font-size: 12px; }"
                "QMenu::item { padding: 5px 14px; border-radius: 5px; }"
                "QMenu::item:selected { background: rgba(255,255,255,0.14); }"
            )
            a_open = menu.addAction(tr("menu_toggle_panel", self._lang))
            a_ref = menu.addAction(tr("menu_refresh", self._lang))
            a_rst = menu.addAction(tr("menu_reset_pos", self._lang))
            menu.addSeparator()
            a_quit = menu.addAction(tr("menu_quit", self._lang))
            anchor = QPoint(global_pos.x(), self.frameGeometry().bottom() + 18)

            def _focus_menu() -> None:
                if menu.isVisible():
                    set_foreground_window(int(menu.winId()))
                    menu.activateWindow()
                    menu.raise_()

            QTimer.singleShot(0, _focus_menu)
            chosen = menu.exec(anchor)
            if chosen == a_open:
                self.clicked.emit()
            elif chosen == a_ref:
                self.refreshRequested.emit()
            elif chosen == a_rst:
                self.resetPosRequested.emit()
            elif chosen == a_quit:
                self.quitRequested.emit()
        finally:
            menu.deleteLater()
            self._menu_open = False

    def mouseMoveEvent(self, event) -> None:
        if self._press_pos is not None and self._dragging:
            cur = event.globalPosition().toPoint()
            delta = cur - self._press_pos
            if delta.manhattanLength() >= 2:
                self._did_drag = True
                self._press_pos = cur
                self.dragMoved.emit(delta.x(), delta.y())
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            if self._did_drag:
                self.dragFinished.emit()
            else:
                self.clicked.emit()
            self._press_pos = None
            self._dragging = False
            self._did_drag = False
            event.accept()
        elif event.button() == Qt.RightButton:
            event.accept()
            pos = event.globalPosition().toPoint()
            QTimer.singleShot(0, lambda p=pos: self._open_context_menu(p))


class LimitsPanel(QWidget):
    refreshRequested = Signal()
    closeRequested = Signal()
    deactivated = Signal()
    displayModeSelected = Signal(str)
    languageSelected = Signal(str)
    switchRequested = Signal(int)
    loginRequested = Signal(int)
    cancelLoginRequested = Signal(int)
    renameRequested = Signal(int)
    clearRequested = Signal(int)
    retryRequested = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedWidth(392)
        self._hwnd = 0
        self._display_mode = "remaining"
        self._lang = DEFAULT_LANGUAGE

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(8)

        # Header
        hdr = QHBoxLayout()
        hdr.setContentsMargins(2, 0, 2, 2)
        hdr.setSpacing(4)

        self.title_lbl = QLabel(tr("panel_title", self._lang))
        self.title_lbl.setStyleSheet(f"color: {COLOR_TEXT}; font-size: 14px; font-weight: 700; background: transparent;")

        self.updated_lbl = QLabel(tr("loading", self._lang))
        self.updated_lbl.setStyleSheet(f"color: {COLOR_MUTED}; font-size: 11px; background: transparent; padding-right: 4px;")

        self.refresh_btn = QPushButton("↻")
        self.refresh_btn.setFixedSize(24, 24)
        self.refresh_btn.setCursor(Qt.PointingHandCursor)
        self.refresh_btn.setToolTip(tr("refresh_tip", self._lang))
        self.refresh_btn.setStyleSheet(
            "QPushButton { color: #d4d4d8; background: transparent; border: none; border-radius: 6px; font-size: 14px; }"
            "QPushButton:hover { color: #ffffff; background: rgba(255,255,255,0.12); }"
        )
        self.refresh_btn.clicked.connect(self.refreshRequested.emit)

        self.settings_btn = QPushButton("⋯")
        self.settings_btn.setFixedSize(24, 24)
        self.settings_btn.setCursor(Qt.PointingHandCursor)
        self.settings_btn.setToolTip(tr("settings_tip", self._lang))
        self.settings_btn.setStyleSheet(
            "QPushButton { color: #d4d4d8; background: transparent; border: none; border-radius: 6px; font-size: 14px; }"
            "QPushButton:hover { color: #ffffff; background: rgba(255,255,255,0.12); }"
        )
        self.settings_btn.clicked.connect(self._open_settings_menu)

        self.close_btn = QPushButton("×")
        self.close_btn.setFixedSize(24, 24)
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setToolTip(tr("close_tip", self._lang))
        self.close_btn.setStyleSheet(
            "QPushButton { color: #d4d4d8; background: transparent; border: none; border-radius: 6px; font-size: 16px; }"
            "QPushButton:hover { color: #ffffff; background: rgba(255,255,255,0.12); }"
        )
        self.close_btn.clicked.connect(self.closeRequested.emit)

        hdr.addWidget(self.title_lbl)
        hdr.addStretch(1)
        hdr.addWidget(self.updated_lbl)
        hdr.addWidget(self.refresh_btn)
        hdr.addWidget(self.settings_btn)
        hdr.addWidget(self.close_btn)
        outer.addLayout(hdr)

        self.cards: dict[int, SlotCardWidget] = {}
        for sid in range(1, MAX_SLOTS + 1):
            card = SlotCardWidget(sid)
            card.switchRequested.connect(self.switchRequested.emit)
            card.loginRequested.connect(self.loginRequested.emit)
            card.cancelLoginRequested.connect(self.cancelLoginRequested.emit)
            card.renameRequested.connect(self.renameRequested.emit)
            card.clearRequested.connect(self.clearRequested.emit)
            card.retryRequested.connect(self.retryRequested.emit)
            self.cards[sid] = card
            outer.addWidget(card)

        self.footer_lbl = QLabel(
            tr("footer_hint", self._lang, refresh_hint=tr("refresh_hint", self._lang, active_m=15, inactive_m=30))
        )
        self.footer_lbl.setStyleSheet("color: #84848e; font-size: 10px; background: transparent; padding-left: 2px;")
        outer.addWidget(self.footer_lbl)

    def _build_settings_menu(self) -> tuple[QMenu, dict[str, Any]]:
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #26262b; color: #f5f5f7; border: 1px solid rgba(255,255,255,0.14); "
            "border-radius: 8px; padding: 4px; font-size: 12px; }"
            "QMenu::item { padding: 5px 14px 5px 10px; border-radius: 5px; }"
            "QMenu::item:selected { background: rgba(255,255,255,0.14); }"
            "QMenu::separator { height: 1px; background: rgba(255,255,255,0.10); margin: 4px 8px; }"
        )
        act_rem = menu.addAction(f"{_menu_check_prefix(self._display_mode == 'remaining')}{tr('mode_remaining', self._lang)}")
        act_used = menu.addAction(f"{_menu_check_prefix(self._display_mode == 'used')}{tr('mode_used', self._lang)}")
        menu.addSeparator()
        act_ru = menu.addAction(f"{_menu_check_prefix(self._lang == 'ru')}{tr('lang_ru', self._lang)}")
        act_en = menu.addAction(f"{_menu_check_prefix(self._lang == 'en')}{tr('lang_en', self._lang)}")
        return menu, {
            "remaining": act_rem,
            "used": act_used,
            "ru": act_ru,
            "en": act_en,
        }

    def _open_settings_menu(self) -> None:
        menu, actions = self._build_settings_menu()
        anchor = self.settings_btn.mapToGlobal(QPoint(0, self.settings_btn.height() + 2))
        chosen = menu.exec(anchor)
        if chosen == actions["remaining"] and self._display_mode != "remaining":
            self.displayModeSelected.emit("remaining")
        elif chosen == actions["used"] and self._display_mode != "used":
            self.displayModeSelected.emit("used")
        elif chosen == actions["ru"] and self._lang != "ru":
            self.languageSelected.emit("ru")
        elif chosen == actions["en"] and self._lang != "en":
            self.languageSelected.emit("en")

    def ensure_native_style(self) -> int:
        if not self._hwnd:
            self._hwnd = int(self.winId())
        return self._hwnd

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = self.rect().adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(rect, 16, 16)
        p.fillPath(path, QColor(24, 24, 28, 242))
        p.setPen(QPen(QColor(255, 255, 255, 38), 1))
        p.drawPath(path)

    def update_view(
        self,
        statuses: list[SlotStatus],
        summary: dict[str, Any],
        last_updated: float | None,
        refreshing: bool,
        switching: bool,
        display_mode: str = "remaining",
        footer_note: str = "",
        refresh_hint: str = "",
        lang: str = DEFAULT_LANGUAGE,
    ) -> None:
        self._display_mode = display_mode if display_mode in ("remaining", "used") else "remaining"
        self._lang = normalize_language(lang)
        self.title_lbl.setText(tr("panel_title", self._lang))
        self.refresh_btn.setToolTip(tr("refresh_tip", self._lang))
        self.settings_btn.setToolTip(tr("settings_tip", self._lang))
        self.close_btn.setToolTip(tr("close_tip", self._lang))

        if refreshing:
            self.updated_lbl.setText(tr("refreshing", self._lang))
            self.refresh_btn.setEnabled(False)
        elif last_updated:
            ts = format_updated_time(last_updated)
            self.updated_lbl.setText(tr("updated_at", self._lang, ts=ts))
            self.refresh_btn.setEnabled(True)
        else:
            self.updated_lbl.setText(tr("never_updated", self._lang))
            self.refresh_btn.setEnabled(True)

        now = time.time()
        for st in statuses:
            card = self.cards.get(st.slot_id)
            if card:
                card.update_status(st, busy_switching=switching, display_mode=self._display_mode, now=now, lang=self._lang)

        if footer_note:
            self.footer_lbl.setText(footer_note)
        else:
            hint = refresh_hint or tr("refresh_hint", self._lang, active_m=15, inactive_m=30)
            self.footer_lbl.setText(tr("footer_hint", self._lang, refresh_hint=hint))
        self.adjustSize()

    def refresh_etas(self) -> None:
        now = time.time()
        for card in self.cards.values():
            card.refresh_etas(now=now, lang=self._lang)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange and not self.isActiveWindow():
            self.deactivated.emit()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self.closeRequested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class OverlayController:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.store = SlotStore()
        self.store.import_live_auth_if_needed()
        self.codex_exe = find_codex_cli_exe()
        self.tracker = CodexWindowTracker()
        self.ui_cfg = self.store.get_ui_config()

        self.statuses: dict[int, SlotStatus] = {}
        active_id = self.store.get_active_slot()
        for meta in self.store.get_slots():
            sid = meta["id"]
            self.statuses[sid] = SlotStatus(
                slot_id=sid,
                label=meta["label"],
                signed_in=self.store.has_slot_auth(sid) or (sid == active_id and os.path.isfile(self.store.live_auth_path())),
                is_active=(sid == active_id),
            )

        self.last_updated: float | None = None
        self._last_inactive_refresh_ts: float | None = None
        self.footer_note: str = ""
        self.refresh_worker: RefreshWorker | None = None
        self.login_workers: dict[int, LoginWorker] = {}
        self.switch_worker: SwitchWorker | None = None
        self._refresh_busy = False
        self._switch_busy = False
        self._refresh_generation = 0
        self._pending_refresh_slot: int | None = None
        self._pending_refresh_needed = False
        self._pending_force_switch_slot: int | None = None
        self._shutting_down = False
        self._threads: set[QThread] = set()
        self.panel_open = False
        self._panel_opened_at = 0.0
        self.seen_codex = False
        self.missing_since: float | None = None
        self._switch_grace_until = 0.0
        self.badge_visible = False
        self._last_badge_geom: tuple[int, int, int, int] | None = None
        self._last_dpi = 1.0
        self._note_clear_at = 0.0

        self.badge = BadgeWindow()
        self.panel = LimitsPanel()

        # Wire badge
        self.badge.clicked.connect(self.toggle_panel)
        self.badge.dragMoved.connect(self._on_badge_dragged)
        self.badge.dragFinished.connect(self._on_badge_drag_finished)
        self.badge.refreshRequested.connect(self.trigger_refresh)
        self.badge.resetPosRequested.connect(self._reset_position)
        self.badge.quitRequested.connect(self.shutdown)

        # Wire panel
        self.panel.refreshRequested.connect(self.trigger_refresh)
        self.panel.closeRequested.connect(self.hide_panel)
        self.panel.deactivated.connect(self._on_panel_deactivated)
        self.panel.displayModeSelected.connect(self._set_display_mode)
        self.panel.languageSelected.connect(self._set_language)
        self.panel.switchRequested.connect(self._on_switch_requested)
        self.panel.loginRequested.connect(self._on_login_requested)
        self.panel.cancelLoginRequested.connect(self._on_cancel_login)
        self.panel.renameRequested.connect(self._on_rename_requested)
        self.panel.clearRequested.connect(self._on_clear_requested)
        self.panel.retryRequested.connect(lambda sid: self.trigger_refresh(only_slot_id=sid))

        self._render_state()

        # Timers
        self.track_timer = QTimer()
        self.track_timer.setInterval(200)
        self.track_timer.timeout.connect(self._track_tick)

        self.eta_timer = QTimer()
        self.eta_timer.setInterval(1000)
        self.eta_timer.timeout.connect(self._eta_tick)

        self.refresh_timer = QTimer()
        self.refresh_timer.setInterval(max(30, self.ui_cfg.refresh_interval_sec) * 1000)
        self.refresh_timer.timeout.connect(self._auto_refresh)

    def start(self) -> None:
        log_event(f"Overlay started (pid={os.getpid()}, active_slot={self.store.get_active_slot()}, standalone={self.args.standalone})")
        self.track_timer.start()
        self.eta_timer.start()
        self.refresh_timer.start()
        QTimer.singleShot(350, self.trigger_refresh)

    def _ordered_statuses(self) -> list[SlotStatus]:
        return [self.statuses[i] for i in range(1, MAX_SLOTS + 1)]

    def _set_footer_note(self, text: str, ttl_sec: float = 5.0) -> None:
        self.footer_note = text
        self._note_clear_at = time.monotonic() + ttl_sec if text else 0.0
        self._render_state()

    def _set_display_mode(self, mode: str) -> None:
        new_mode = mode if mode in ("remaining", "used") else "remaining"
        self.ui_cfg.display_mode = new_mode
        self.store.update_display_mode(new_mode)
        self._render_state()

    def _set_language(self, language: str) -> None:
        new_lang = normalize_language(language)
        self.ui_cfg.language = new_lang
        self.store.update_language(new_lang)
        self.footer_note = ""
        self._note_clear_at = 0.0
        self._render_state()
        if self.panel_open:
            self._position_panel()

    def _track_thread(self, worker: QThread) -> None:
        self._threads.add(worker)
        worker.finished.connect(lambda w=worker: self._release_thread(w))

    def _release_thread(self, worker: QThread) -> None:
        self._threads.discard(worker)
        if self.refresh_worker is worker:
            self.refresh_worker = None
        if self.switch_worker is worker:
            self.switch_worker = None
        worker.deleteLater()
        if self._shutting_down and not self._threads:
            self.panel.close()
            self.badge.close()
            QApplication.quit()
            return
        if self._pending_force_switch_slot is not None and not self._refresh_busy and not self._switch_busy and not self.login_workers and not self._shutting_down:
            target = self._pending_force_switch_slot
            self._pending_force_switch_slot = None
            QTimer.singleShot(50, lambda s=target: self._on_switch_requested(s, force=True))
            return
        if self._pending_refresh_needed and not self._refresh_busy and not self._switch_busy and not self.login_workers and not self._shutting_down:
            slot = self._pending_refresh_slot
            self._pending_refresh_needed = False
            self._pending_refresh_slot = None
            QTimer.singleShot(50, lambda s=slot: self.trigger_refresh(only_slot_id=s))

    def _render_state(self) -> None:
        lang = normalize_language(self.ui_cfg.language)
        ordered = self._ordered_statuses()
        self.store.mark_duplicates(ordered)
        summary = compute_summary(ordered, display_mode=self.ui_cfg.display_mode)
        self.badge.update_summary(summary, loading=self._refresh_busy, lang=lang)
        active_m = max(1, round(self.ui_cfg.refresh_interval_sec / 60))
        inactive_m = max(1, round(self.ui_cfg.inactive_refresh_interval_sec / 60))
        refresh_hint = tr("refresh_hint", lang, active_m=active_m, inactive_m=inactive_m)
        self.panel.update_view(
            ordered,
            summary,
            self.last_updated,
            refreshing=self._refresh_busy,
            switching=(self._switch_busy or self._refresh_busy),
            display_mode=self.ui_cfg.display_mode,
            footer_note=self.footer_note,
            refresh_hint=refresh_hint,
            lang=lang,
        )

    def _auto_refresh(self) -> None:
        if self.badge_visible or self.panel_open:
            self.trigger_refresh(auto=True)

    def trigger_refresh(self, only_slot_id: int | None = None, auto: bool = False) -> None:
        if self._shutting_down:
            return
        if self.store.is_recovery_blocked():
            lang = normalize_language(self.ui_cfg.language)
            msg = translate_backend_message(self.store.recovery_error, lang) if self.store.recovery_error else tr("note_recovery", lang)
            self._set_footer_note(msg, ttl_sec=8.0)
            return
        effective_slot_id = only_slot_id
        update_inactive_ts = False
        now_mono = time.monotonic()
        if effective_slot_id is None:
            if (
                auto
                and self._last_inactive_refresh_ts is not None
                and (now_mono - self._last_inactive_refresh_ts) < self.ui_cfg.inactive_refresh_interval_sec
            ):
                active_id = self.store.get_active_slot()
                if active_id is None:
                    return
                effective_slot_id = active_id
            else:
                update_inactive_ts = True
        if self._refresh_busy or self._switch_busy or self.login_workers:
            if not self._pending_refresh_needed:
                self._pending_refresh_needed = True
                self._pending_refresh_slot = effective_slot_id
            elif self._pending_refresh_slot is not None and self._pending_refresh_slot != effective_slot_id:
                # Coalesce multiple partial requests (or partial + full) into a full refresh
                self._pending_refresh_slot = None
            return
        if not self.codex_exe:
            self.codex_exe = find_codex_cli_exe()

        if update_inactive_ts:
            self._last_inactive_refresh_ts = now_mono

        active_id = self.store.get_active_slot()
        for meta in self.store.get_slots():
            sid = meta["id"]
            st = self.statuses[sid]
            st.label = meta["label"]
            st.is_active = (sid == active_id)
            if effective_slot_id is None or sid == effective_slot_id:
                st.loading = True

        self._refresh_generation += 1
        gen = self._refresh_generation
        self._refresh_busy = True
        self._render_state()
        worker = RefreshWorker(self.store, self.codex_exe, generation=gen, only_slot_id=effective_slot_id)
        worker.finishedAll.connect(self._on_refresh_done)
        self.refresh_worker = worker
        self._track_thread(worker)
        worker.start()

    def _on_refresh_done(self, results: list[SlotStatus], finished_at: float, generation: int) -> None:
        self._refresh_busy = False
        if generation != self._refresh_generation:
            log_event(f"Ignored stale refresh gen={generation} (current={self._refresh_generation})")
            self._render_state()
            return
        active_id = self.store.get_active_slot()
        for res in results:
            if res.error:
                log_event(f"Refresh slot={res.slot_id} error: {res.error}")
            res.is_active = (res.slot_id == active_id)
            prev = self.statuses.get(res.slot_id)
            if prev and prev.logging_in:
                res.logging_in = True
            self.statuses[res.slot_id] = res
        self.last_updated = finished_at
        self._render_state()

    def _on_switch_requested(self, target_slot_id: int, force: bool = False) -> None:
        lang = normalize_language(self.ui_cfg.language)
        if self.store.is_recovery_blocked():
            msg = translate_backend_message(self.store.recovery_error, lang) if self.store.recovery_error else tr("note_recovery", lang)
            self._set_footer_note(msg, ttl_sec=8.0)
            return
        if self._switch_busy or self._refresh_busy:
            self._set_footer_note(tr("note_busy", lang), ttl_sec=3.0)
            return
        if self.login_workers:
            self._set_footer_note(tr("note_finish_login", lang))
            return
        active_id = self.store.get_active_slot()
        if active_id == target_slot_id and not force:
            return
        log_event(f"Switch requested: {active_id} -> {target_slot_id} (force={force})")
        self._refresh_generation += 1  # invalidate any prior refresh state
        self._switch_busy = True
        self._switch_grace_until = time.monotonic() + 30.0
        self.seen_codex = False
        self.missing_since = None
        target_label = display_slot_label(self.statuses[target_slot_id].label, lang)
        self._set_footer_note(tr("note_switching", lang, label=target_label), ttl_sec=20.0)
        worker = SwitchWorker(self.store, target_slot_id)
        worker.finishedSwitch.connect(self._on_switch_done)
        self.switch_worker = worker
        self._track_thread(worker)
        self._render_state()
        worker.start()

    def _on_switch_done(self, target_slot_id: int, ok: bool, err: str) -> None:
        # Note: keep self.switch_worker alive in self._threads until Qt emits worker.finished!
        lang = normalize_language(self.ui_cfg.language)
        self._switch_busy = False
        active_id = self.store.get_active_slot()
        for sid, st in self.statuses.items():
            st.is_active = (sid == active_id)
        target_label = display_slot_label(self.statuses[target_slot_id].label, lang)
        if ok:
            log_event(f"Switch completed ok: active_slot={active_id}")
            self.seen_codex = False
            self.missing_since = None
            self._switch_grace_until = time.monotonic() + 25.0
            self._set_footer_note(tr("note_active", lang, label=target_label), ttl_sec=4.0)
            self.tracker.refresh_pids(force=True)
            self._pending_refresh_needed = True
            self._pending_refresh_slot = target_slot_id
        else:
            log_event(f"Switch failed slot={target_slot_id}: {err}")
            self._set_footer_note(tr("note_switch_failed", lang, err=translate_backend_message(err, lang)), ttl_sec=7.0)
        self._render_state()

    def _on_login_requested(self, slot_id: int) -> None:
        lang = normalize_language(self.ui_cfg.language)
        if self.store.is_recovery_blocked():
            msg = translate_backend_message(self.store.recovery_error, lang) if self.store.recovery_error else tr("note_recovery", lang)
            self._set_footer_note(msg, ttl_sec=8.0)
            return
        if slot_id in self.login_workers or self._switch_busy or self._refresh_busy:
            self._set_footer_note(tr("note_busy", lang), ttl_sec=3.0)
            return
        if not self.codex_exe:
            self.codex_exe = find_codex_cli_exe()
        if not self.codex_exe:
            self._set_footer_note(tr("note_no_codex_cli", lang))
            return
        st = self.statuses[slot_id]
        st.logging_in = True
        st.error = ""
        worker = LoginWorker(self.codex_exe, self.store.slot_dir(slot_id), slot_id)
        worker.finishedLogin.connect(self._on_login_done)
        self.login_workers[slot_id] = worker
        self._track_thread(worker)
        self._set_footer_note(tr("note_browser_login", lang, label=display_slot_label(st.label, lang)), ttl_sec=15.0)
        worker.start()

    def _on_cancel_login(self, slot_id: int) -> None:
        w = self.login_workers.get(slot_id)
        if w:
            w.cancel()

    def _on_login_done(self, slot_id: int, ok: bool, err: str) -> None:
        # Remove logical map entry; native QThread stays referenced in self._threads until finished
        lang = normalize_language(self.ui_cfg.language)
        self.login_workers.pop(slot_id, None)
        st = self.statuses[slot_id]
        st.logging_in = False
        label = display_slot_label(st.label, lang)
        log_event(f"Login slot={slot_id} ok={ok}" + (f" err={err}" if err else ""))
        if ok:
            st.signed_in = True
            # Clear stale stored fingerprint so refresh binds the newly authenticated identity
            self.store.clear_slot_fingerprint(slot_id)
            if slot_id == self.store.get_active_slot():
                if self._refresh_busy or self._switch_busy or self.login_workers:
                    self._pending_force_switch_slot = slot_id
                    self._set_footer_note(tr("note_relogin_deferred", lang, label=label), ttl_sec=10.0)
                else:
                    self._set_footer_note(tr("note_relogin_applying", lang, label=label), ttl_sec=10.0)
                    self._on_switch_requested(slot_id, force=True)
            else:
                self._set_footer_note(tr("note_login_ok", lang, label=label), ttl_sec=4.0)
                self.trigger_refresh(only_slot_id=slot_id)
        else:
            msg = translate_backend_message(err, lang) if err else tr("note_login_failed", lang)
            self._set_footer_note(msg, ttl_sec=5.0)
            self._render_state()

    def _on_rename_requested(self, slot_id: int) -> None:
        lang = normalize_language(self.ui_cfg.language)
        st = self.statuses[slot_id]
        new_name, accepted = QInputDialog.getText(
            self.panel,
            tr("dlg_rename_title", lang),
            tr("dlg_rename_label", lang),
            text=st.label,
        )
        if accepted and self.store.rename_slot(slot_id, new_name):
            canonical = next((s["label"] for s in self.store.get_slots() if s["id"] == slot_id), st.label)
            st.label = canonical
            self._render_state()

    def _on_clear_requested(self, slot_id: int) -> None:
        lang = normalize_language(self.ui_cfg.language)
        if self.store.is_recovery_blocked():
            msg = translate_backend_message(self.store.recovery_error, lang) if self.store.recovery_error else tr("note_recovery", lang)
            self._set_footer_note(msg, ttl_sec=8.0)
            return
        if self._switch_busy or self._refresh_busy or slot_id in self.login_workers:
            self._set_footer_note(tr("note_busy", lang), ttl_sec=3.0)
            return
        st = self.statuses[slot_id]
        label = display_slot_label(st.label, lang)
        if self.store.get_active_slot() == slot_id:
            self._set_footer_note(tr("note_cant_clear_active", lang))
            return
        reply = QMessageBox.question(
            self.panel,
            tr("dlg_clear_title", lang),
            tr("dlg_clear_body", lang, label=label),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            if (
                self._switch_busy
                or self._refresh_busy
                or slot_id in self.login_workers
                or self.store.get_active_slot() == slot_id
            ):
                self._set_footer_note(tr("note_cant_clear_busy", lang))
                return
            self.store.clear_slot(slot_id)
            self.statuses[slot_id] = SlotStatus(slot_id=slot_id, label=st.label, signed_in=False, is_active=False)
            self._set_footer_note(tr("note_cleared", lang, label=label), ttl_sec=4.0)

    def _on_badge_dragged(self, dx: int, _dy: int) -> None:
        # Drag delta from Qt is already in logical pixels; dragging left increases offset from right edge
        self.ui_cfg.x_offset_from_right = max(0, min(1200, round(self.ui_cfg.x_offset_from_right - dx)))
        self._last_badge_geom = None
        self._track_tick()

    def _on_badge_drag_finished(self) -> None:
        lang = normalize_language(self.ui_cfg.language)
        self.store.update_ui_offsets(self.ui_cfg.x_offset_from_right, self.ui_cfg.y_offset_from_top)
        self._set_footer_note(tr("note_pos_saved", lang), ttl_sec=2.5)

    def _reset_position(self) -> None:
        self.ui_cfg.x_offset_from_right = DEFAULT_X_OFFSET_FROM_RIGHT
        self.ui_cfg.y_offset_from_top = DEFAULT_Y_OFFSET_FROM_TOP
        self.store.update_ui_offsets(self.ui_cfg.x_offset_from_right, self.ui_cfg.y_offset_from_top)
        self._last_badge_geom = None
        self._track_tick()

    def toggle_panel(self) -> None:
        if self.panel_open:
            self.hide_panel()
        else:
            self.show_panel()

    def show_panel(self) -> None:
        self.panel_open = True
        self._panel_opened_at = time.monotonic()
        self._render_state()
        self._position_panel()
        self.panel.show()
        self.panel.ensure_native_style()
        self.panel.raise_()
        self.panel.activateWindow()
        # Refresh automatically only if data is older than 5 min (and respect inactive slot throttle)
        if self.last_updated is None or (time.time() - self.last_updated) > DEFAULT_PANEL_OPEN_REFRESH_AGE_SEC:
            self.trigger_refresh(auto=True)

    def hide_panel(self) -> None:
        self.panel_open = False
        self.panel.hide()

    def _on_panel_deactivated(self) -> None:
        # Defer slightly so activePopupWidget/activeModalWidget/cursor state settle
        QTimer.singleShot(40, self._maybe_close_on_outside_click)

    def _maybe_close_on_outside_click(self) -> None:
        if not self.panel_open or self.panel.isActiveWindow():
            return
        if (time.monotonic() - self._panel_opened_at) < 0.2:
            return
        # Keep open while our own menu/dialog (rename, confirm clear, etc.) is active
        if QApplication.activePopupWidget() is not None or QApplication.activeModalWidget() is not None:
            return
        if QApplication.activeWindow() in (self.panel, self.badge):
            return
        # Let badge's own click handler toggle it cleanly (avoid close -> reopen flicker)
        if self.badge_visible and self.badge.frameGeometry().contains(QCursor.pos()):
            return
        self.hide_panel()

    def _position_panel(self) -> None:
        bg = self.badge.frameGeometry()
        pw = self.panel.width()
        ph = self.panel.sizeHint().height()
        x = bg.right() - pw + 1
        y = bg.bottom() + 18
        screen = QGuiApplication.screenAt(bg.center()) or QGuiApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            x = max(avail.left() + 8, min(x, avail.right() - pw - 8))
            y = max(avail.top() + 8, min(y, avail.bottom() - ph - 8))
        self.panel.move(x, y)

    def _eta_tick(self) -> None:
        if self.footer_note and self._note_clear_at and time.monotonic() >= self._note_clear_at:
            self.footer_note = ""
            self._note_clear_at = 0.0
            if self.panel_open:
                self._render_state()
        if self.panel_open:
            self.panel.refresh_etas()

    def _track_tick(self) -> None:
        switching = self._switch_busy or is_switch_lock_active(self.store.slots_root)
        hwnd = self.tracker.find_main_window()

        if hwnd is None:
            if self.badge_visible:
                self.badge.hide()
                self.badge_visible = False
            if self.panel_open and not switching:
                self.hide_panel()
            if (
                not self.args.standalone
                and self.seen_codex
                and not switching
                and time.monotonic() >= self._switch_grace_until
                and self.tracker.has_codex_process() is False
            ):
                if self.missing_since is None:
                    self.missing_since = time.monotonic()
                elif time.monotonic() - self.missing_since >= 6.0 and not self.login_workers:
                    log_event("Codex process gone, shutting down overlay")
                    self.shutdown()
            return

        self.seen_codex = True
        self.missing_since = None
        self._switch_grace_until = 0.0

        if self.tracker.is_minimized(hwnd):
            if self.badge_visible:
                self.badge.hide()
                self.badge_visible = False
            if self.panel_open:
                self.hide_panel()
            return

        win_rect = get_window_rect(hwnd)
        if not win_rect:
            return

        dpi_scale = self.tracker.get_dpi_scale(hwnd)
        self._last_dpi = dpi_scale
        qt_dpr = float(self.badge.devicePixelRatioF() or dpi_scale or 1.0)
        bw_log = max(1, self.badge.width())
        bh_log = max(1, self.badge.height())
        bw_phys = round(bw_log * qt_dpr)
        bh_phys = round(bh_log * qt_dpr)
        x1_p, y1_p, x2_p, y2_p = compute_badge_geometry(
            win_rect,
            dpi_scale,
            bw_phys,
            bh_phys,
            self.ui_cfg.x_offset_from_right,
            self.ui_cfg.y_offset_from_top,
        )

        own_hwnds = {h for h in (self.badge._hwnd, self.panel._hwnd) if h}
        popup_open = self.badge.is_menu_open or QApplication.activePopupWidget() is not None
        ignore_pids = set(self.tracker._pids) | {os.getpid()}
        occluded = (not self.panel_open) and (not popup_open) and is_region_occluded(
            hwnd,
            (x1_p, y1_p, x2_p, y2_p),
            own_hwnds,
            target_pids=ignore_pids,
        )
        if occluded:
            if self.badge_visible:
                self.badge.hide()
                self.badge_visible = False
            return

        # Convert physical Win32 coordinates to Qt logical coordinates (fixes 125%-225% DPI displays!)
        lx, ly = physical_to_logical(x1_p, y1_p, qt_dpr)
        new_geom = (lx, ly, bw_log, bh_log)
        geom_changed = new_geom != self._last_badge_geom

        if not self.badge_visible:
            # Move BEFORE showing so the badge never flashes at (0,0)
            self.badge.move(lx, ly)
            self._last_badge_geom = new_geom
            self.badge.show()
            self.badge.ensure_native_style()
            self.badge_visible = True
            if self.badge._hwnd:
                raise_topmost_keep_geom(self.badge._hwnd)
            if self.panel_open:
                self._position_panel()
            return

        if geom_changed:
            self.badge.move(lx, ly)
            self._last_badge_geom = new_geom
            if self.panel_open:
                self._position_panel()

        if self.badge._hwnd and (not self.panel_open or geom_changed):
            raise_topmost_keep_geom(self.badge._hwnd)

    def shutdown(self) -> None:
        log_event("Overlay shutdown")
        self._shutting_down = True
        for w in list(self.login_workers.values()):
            w.cancel()
        self.track_timer.stop()
        self.eta_timer.stop()
        self.refresh_timer.stop()
        self.panel.hide()
        self.badge.hide()
        still_running = False
        for w in list(self._threads):
            if w.isRunning():
                if not w.wait(2500):
                    still_running = True
        if still_running:
            log_event("Shutdown deferred: worker thread(s) still running")
            return
        self.panel.close()
        self.badge.close()
        QApplication.quit()


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Codex Limits floating overlay")
    p.add_argument("--standalone", action="store_true", help="Do not auto-exit when Codex closes")
    p.add_argument("--smoke-test", action="store_true", help="Instantiate UI offscreen and exit 0")
    return p.parse_args()


def main() -> int:
    args = parse_args()

    if args.smoke_test:
        app = QApplication.instance() or QApplication(sys.argv)
        badge = BadgeWindow()
        panel = LimitsPanel()
        now = time.time()
        demo = [
            SlotStatus(
                1, "Codex (основной)", signed_in=True, is_active=True, plan_type="plus",
                primary=LimitWindow(100, 300, int(now + 13440)),
                secondary=LimitWindow(16, 10080, int(now + 597600)),
            ),
            SlotStatus(
                2, "Codex (2)", signed_in=True, plan_type="plus",
                primary=LimitWindow(56, 300, int(now + 14940)),
                secondary=LimitWindow(9, 10080, int(now + 601200)),
            ),
            SlotStatus(
                3, "Codex (3)", signed_in=True, plan_type="plus",
                primary=LimitWindow(95, 300, int(now + 5460)),
                secondary=LimitWindow(15, 10080, int(now + 590400)),
            ),
            SlotStatus(4, "Codex (4)", signed_in=False),
            SlotStatus(5, "Codex (5)", signed_in=True, error="Ошибка сети"),
        ]
        summary = compute_summary(demo, display_mode="remaining")
        badge.update_summary(summary)
        panel.update_view(demo, summary, now, refreshing=False, switching=False, display_mode="remaining")
        badge.close()
        panel.close()
        print(f"SMOKE_OK free={summary['free_count']} signed={summary['signed_count']} pct={summary['active_pct']}")
        return 0

    mutex = acquire_single_instance_mutex(MUTEX_NAME)
    if mutex is None:
        return 0

    try:
        app = QApplication(sys.argv)
        app.setQuitOnLastWindowClosed(False)
        app.setFont(QFont("Segoe UI", 9))
        controller = OverlayController(args)
        controller.start()
        return app.exec()
    finally:
        release_mutex(mutex)


if __name__ == "__main__":
    raise SystemExit(main())
