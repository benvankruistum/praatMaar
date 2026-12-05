"""Shared Qt window configuration for non-activating HUDs."""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QWidget

# AppKit NSWindowCollectionBehavior bits. Kept numeric so tests do not import
# AppKit; they match the Cocoa headers.
_JOIN_ALL_SPACES = 1 << 0
_MOVE_TO_ACTIVE_SPACE = 1 << 1
_STATIONARY = 1 << 4
_IGNORES_CYCLE = 1 << 6
_FULL_SCREEN_PRIMARY = 1 << 7
_FULL_SCREEN_AUXILIARY = 1 << 8
_FULL_SCREEN_NONE = 1 << 9


def macos_hud_collection_behavior() -> int:
    """Spaces + full-screen participation for a macOS HUD.

    ``CanJoinAllSpaces`` keeps the window on every desktop. ``FullScreenAuxiliary``
    is what lets it share the Space of a full-screen app instead of vanishing
    behind that Space. ``Stationary`` and ``IgnoresCycle`` keep it out of
    Mission Control and the app switcher.
    """

    return _JOIN_ALL_SPACES | _STATIONARY | _IGNORES_CYCLE | _FULL_SCREEN_AUXILIARY


def apply_hud_window_flags(widget: QWidget) -> None:
    """Configure ``widget`` as a frameless, always-on-top, non-activating HUD.

    On macOS, also call :func:`pin_hud_above_fullscreen` once the native window
    exists (``showEvent``). Stay-on-top alone does not enter a full-screen Space.
    """
    widget.setWindowFlags(
        Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
    )
    widget.setAttribute(Qt.WA_ShowWithoutActivating)
    if sys.platform == "darwin":
        widget.setAttribute(Qt.WA_MacAlwaysShowToolWindow)


def pin_hud_above_fullscreen(widget: QWidget) -> None:
    """Raise a shown macOS HUD above full-screen apps.

    Qt applies ``WindowStaysOnTopHint`` only inside the current Space. A
    full-screen app owns a separate Space, so the native window has to join
    that Space. Re-applied on the next turn because Qt can reset Cocoa window
    level while ordering the window front.
    """

    if sys.platform != "darwin":
        return
    _pin_macos_hud(widget)

    def _again() -> None:
        try:
            from shiboken6 import isValid
        except ImportError:
            return
        if isValid(widget):
            _pin_macos_hud(widget)

    QTimer.singleShot(0, _again)


def _pin_macos_hud(widget: QWidget) -> None:
    try:
        import objc
        from AppKit import NSStatusWindowLevel
    except ImportError:
        return
    view_id = int(widget.winId())
    if view_id == 0:
        return
    view = objc.objc_object(c_void_p=view_id)
    window = view.window()
    if window is None:
        return
    # Move-to-active contradicts join-all-spaces. Primary/none contradict auxiliary.
    conflicting = _MOVE_TO_ACTIVE_SPACE | _FULL_SCREEN_PRIMARY | _FULL_SCREEN_NONE
    current = int(window.collectionBehavior()) & ~conflicting
    window.setCollectionBehavior_(current | macos_hud_collection_behavior())
    window.setLevel_(int(NSStatusWindowLevel))
    window.setHidesOnDeactivate_(False)
    window.setCanHide_(False)
