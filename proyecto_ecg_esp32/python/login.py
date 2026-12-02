"""
Ventana de acceso al sistema con animación de un monitor de ECG.

Diseño:
  - Panel izquierdo: animación en vivo (QPainter) de un trazo de ECG que se
    dibuja como en un monitor de hospital, con un corazón que late y la
    frecuencia cardiaca de cada latido.
  - Panel derecho: formulario de inicio de sesión o de registro (QStackedWidget).

Detalles de usabilidad:
  - Botón con ojo para mostrar/ocultar la contraseña.
  - Casilla "Recordar usuario" (se guarda con QSettings).
  - Indicador del estado de conexión con la base de datos.
  - Medidor de seguridad de la contraseña al registrarse.
  - Errores mostrados en rojo debajo de cada campo (sin ventanas emergentes).
  - Enter envía el formulario.

Las credenciales se validan contra la tabla `usuarios` mediante DatabaseManager.
La interfaz pública es la misma que antes: LoginDialog(db).exec() y el atributo
`authenticated_user`, por lo que main.py no necesita cambios.
"""

from __future__ import annotations

import math
import time
from typing import Optional

import numpy as np

from PyQt6.QtCore import QPointF, QRectF, QSettings, Qt, QTimer
from PyQt6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from sensor_simulator import SyntheticEcgGenerator
from database import (
    MIN_PASSWORD_LENGTH,
    USERNAME_PATTERN,
    DatabaseError,
    DatabaseManager,
    DuplicateUserError,
    UserAccount,
    ValidationError,
)

# ---------------------------------------------------------------------------
# Textos personalizables
# ---------------------------------------------------------------------------
APP_TITLE = "Monitor ECG"
APP_SUBTITLE = "Adquisición, filtrado y análisis de ECG en tiempo real (AD8232 + ESP32)"
FOOTER_TEXT = "Ingeniería Biomédica · Universidad Politécnica de Chiapas"

# Paleta de colores de esta ventana
COLOR_BG = "#070D1A"
COLOR_PANEL = "#0D1628"
COLOR_ACCENT = "#34D399"      # verde menta (botones y enlaces)
COLOR_TRACE = "#34D399"       # color del trazo del ECG
COLOR_HEART = "#F43F5E"       # color del corazón
COLOR_TEXT = "#E2E8F0"
COLOR_MUTED = "#7C8BA1"
COLOR_ERROR = "#F87171"
COLOR_OK = "#34D399"

LOGIN_STYLESHEET = f"""
QDialog {{
    background-color: {COLOR_BG};
}}
QWidget#formPanel {{
    background-color: {COLOR_PANEL};
}}
QLabel {{
    background: transparent;
    color: {COLOR_TEXT};
}}
QLabel#formTitle {{
    font-size: 22px;
    font-weight: 700;
}}
QLabel#formHint {{
    color: {COLOR_MUTED};
    font-size: 12px;
}}
QLabel#fieldLabel {{
    color: {COLOR_MUTED};
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 1px;
}}
QLabel#fieldError {{
    color: {COLOR_ERROR};
    font-size: 11px;
}}
QLabel#footer {{
    color: #4B5A70;
    font-size: 10px;
}}
QLineEdit {{
    background-color: {COLOR_BG};
    color: #F8FAFC;
    border: 1px solid #22314A;
    border-radius: 10px;
    padding: 9px 12px;
    font-size: 13px;
    selection-background-color: #047857;
}}
QLineEdit:focus {{
    border: 1px solid {COLOR_ACCENT};
}}
QLineEdit[error="true"] {{
    border: 1px solid {COLOR_ERROR};
}}
QPushButton#primaryButton {{
    background-color: {COLOR_ACCENT};
    color: #022C22;
    border: none;
    border-radius: 10px;
    padding: 11px;
    font-size: 14px;
    font-weight: 700;
}}
QPushButton#primaryButton:hover {{
    background-color: #6EE7B7;
}}
QPushButton#primaryButton:pressed {{
    background-color: #059669;
}}
QPushButton#linkButton {{
    background: transparent;
    color: {COLOR_ACCENT};
    border: none;
    font-weight: 600;
    padding: 2px;
}}
QPushButton#linkButton:hover {{
    color: #6EE7B7;
    text-decoration: underline;
}}
QCheckBox {{
    color: {COLOR_MUTED};
    spacing: 8px;
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid #22314A;
    background-color: {COLOR_BG};
}}
QCheckBox::indicator:checked {{
    background-color: {COLOR_ACCENT};
    border-color: {COLOR_ACCENT};
}}
QProgressBar {{
    background-color: {COLOR_BG};
    border: none;
    border-radius: 3px;
    max-height: 6px;
}}
"""


# ---------------------------------------------------------------------------
# Animación del monitor de ECG
# ---------------------------------------------------------------------------
class EcgAnimationWidget(QWidget):
    """
    Dibuja con QPainter un monitor de signos vitales: un trazo de ECG que se
    escribe de izquierda a derecha con un "borrador" adelante (como en los
    monitores de hospital), sobre papel milimetrado, con un corazón que late y
    la frecuencia cardiaca calculada de cada intervalo R-R.
    """

    PX_PER_SECOND = 120.0     # velocidad de barrido
    MV_TO_PX = 0.11           # escala vertical (1000 mV -> 110 px)
    ERASER_PX = 26            # hueco delante del trazo
    FPS = 60

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(380)
        self._gen = SyntheticEcgGenerator(heart_rate_bpm=72, noise_mv=0, mains_mv=0,
                                          baseline_mv=0, seed=7)
        self._values = np.full(max(self.width(), 1), np.nan)
        self._head = 0               # columna donde se está escribiendo
        self._t_sim = 0.0
        self._pending_cols = 0.0
        self._last_tick = time.monotonic()
        self._t0 = self._last_tick
        self._last_beat_start = 0.0
        self._bpm: Optional[float] = None
        self._heart_pulse = 0.0

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(int(1000 / self.FPS))

    def resizeEvent(self, event) -> None:  # noqa: N802 (nombre de Qt)
        self._values = np.full(max(self.width(), 1), np.nan)
        self._head = 0
        super().resizeEvent(event)

    # ---------------------------------------------------------------- lógica
    def _tick(self) -> None:
        now = time.monotonic()
        self._pending_cols += (now - self._last_tick) * self.PX_PER_SECOND
        self._last_tick = now
        # Frecuencia cardiaca que cambia lentamente (60-84 BPM)
        self._gen.heart_rate_bpm = 72 + 12 * math.sin((now - self._t0) / 9.0)

        w = self._values.size
        while self._pending_cols >= 1.0:
            self._pending_cols -= 1.0
            self._t_sim += 1.0 / self.PX_PER_SECOND
            self._values[self._head] = self._gen.clean_sample(self._t_sim)
            # ¿empezó un latido nuevo? -> calcular BPM con el periodo anterior
            if self._gen._beat_start != self._last_beat_start:
                rr = self._gen._beat_start - self._last_beat_start
                if self._last_beat_start > 0 and rr > 0:
                    self._bpm = 60.0 / rr
                self._last_beat_start = self._gen._beat_start
                self._heart_pulse = 1.0
            for k in range(1, self.ERASER_PX):
                self._values[(self._head + k) % w] = np.nan
            self._head = (self._head + 1) % w
        self._heart_pulse = max(0.0, self._heart_pulse - 0.05)
        self.update()

    # ---------------------------------------------------------------- dibujo
    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()

        grad = QLinearGradient(0, 0, w, h)
        grad.setColorAt(0.0, QColor("#04110F"))
        grad.setColorAt(1.0, QColor("#071A24"))
        p.fillRect(self.rect(), QBrush(grad))

        # Papel milimetrado (cuadro chico y cuadro grande)
        for step, alpha in ((10, 14), (50, 34)):
            p.setPen(QPen(QColor(52, 211, 153, alpha), 1))
            for x in range(0, w, step):
                p.drawLine(x, 0, x, h)
            for y in range(0, h, step):
                p.drawLine(0, y, w, y)

        self._draw_trace(p, h)
        self._draw_texts(p, w, h)
        p.end()

    def _draw_trace(self, p: QPainter, h: int) -> None:
        base_y = h * 0.53
        path = QPainterPath()
        drawing = False
        for x, v in enumerate(self._values):
            if np.isnan(v):
                drawing = False
                continue
            y = base_y - v * self.MV_TO_PX
            if not drawing:
                path.moveTo(x, y)
                drawing = True
            else:
                path.lineTo(x, y)
        trace = QColor(COLOR_TRACE)
        glow = QColor(trace)
        glow.setAlpha(60)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(glow, 7, cap=Qt.PenCapStyle.RoundCap, join=Qt.PenJoinStyle.RoundJoin))
        p.drawPath(path)
        p.setPen(QPen(trace, 2.2, cap=Qt.PenCapStyle.RoundCap, join=Qt.PenJoinStyle.RoundJoin))
        p.drawPath(path)

        # Punto brillante en la cabeza del trazo
        head = (self._head - 1) % self._values.size
        v = self._values[head]
        if not np.isnan(v):
            pt = QPointF(head, base_y - v * self.MV_TO_PX)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(167, 243, 208, 90))
            p.drawEllipse(pt, 8, 8)
            p.setBrush(QColor("#ECFDF5"))
            p.drawEllipse(pt, 3, 3)

    def _heart_path(self, cx: float, cy: float, size: float) -> QPainterPath:
        """Silueta de un corazón centrada en (cx, cy)."""
        s = size
        path = QPainterPath()
        path.moveTo(cx, cy + s * 0.35)
        path.cubicTo(cx - s * 0.9, cy - s * 0.2, cx - s * 0.45, cy - s * 0.85, cx, cy - s * 0.35)
        path.cubicTo(cx + s * 0.45, cy - s * 0.85, cx + s * 0.9, cy - s * 0.2, cx, cy + s * 0.35)
        return path

    def _draw_texts(self, p: QPainter, w: int, h: int) -> None:
        p.setPen(QColor("#F8FAFC"))
        p.setFont(QFont("Segoe UI", 20, QFont.Weight.Bold))
        p.drawText(QRectF(28, 30, w - 56, 34), Qt.AlignmentFlag.AlignLeft, APP_TITLE)
        p.setPen(QColor(COLOR_MUTED))
        p.setFont(QFont("Segoe UI", 10))
        p.drawText(QRectF(28, 66, w - 56, 40),
                   Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap, APP_SUBTITLE)

        # Tarjeta de frecuencia cardiaca con corazón que late
        card = QRectF(28, h - 132, 230, 70)
        p.setPen(QPen(QColor(52, 211, 153, int(60 + 150 * self._heart_pulse)), 1.2))
        p.setBrush(QColor(4, 17, 15, 210))
        p.drawRoundedRect(card, 10, 10)
        size = 22 * (1.0 + 0.25 * self._heart_pulse)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(COLOR_HEART))
        p.drawPath(self._heart_path(card.left() + 34, card.center().y() + 2, size))
        p.setPen(QColor(COLOR_MUTED))
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        p.drawText(card.adjusted(68, 10, 0, 0), Qt.AlignmentFlag.AlignLeft, "FRECUENCIA CARDIACA")
        p.setPen(QColor(COLOR_TRACE))
        p.setFont(QFont("Consolas", 20, QFont.Weight.Bold))
        bpm_text = "-- BPM" if self._bpm is None else f"{self._bpm:3.0f} BPM"
        p.drawText(card.adjusted(68, 26, 0, 0), Qt.AlignmentFlag.AlignLeft, bpm_text)

        p.setFont(QFont("Segoe UI", 8))
        p.setPen(QColor(COLOR_MUTED))
        p.drawText(QRectF(272, h - 124, 200, 16), Qt.AlignmentFlag.AlignLeft, "AD8232 · 250 Hz")
        p.drawText(QRectF(272, h - 106, 200, 16), Qt.AlignmentFlag.AlignLeft, "Notch 60 Hz · Kalman")

        p.setPen(QColor("#4B5A70"))
        p.drawText(QRectF(28, h - 40, w - 56, 20), Qt.AlignmentFlag.AlignLeft, FOOTER_TEXT)


# ---------------------------------------------------------------------------
# Utilidades del formulario
# ---------------------------------------------------------------------------
def _eye_icon(crossed: bool, color: str = COLOR_MUTED) -> QIcon:
    """Dibuja un ícono de ojo (tachado = contraseña oculta) sin archivos externos."""
    pm = QPixmap(22, 22)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor(color), 1.6)
    p.setPen(pen)
    path = QPainterPath()
    path.moveTo(2, 11)
    path.quadTo(11, 2, 20, 11)
    path.quadTo(11, 20, 2, 11)
    p.drawPath(path)
    p.setBrush(QColor(color))
    p.drawEllipse(QPointF(11, 11), 3, 3)
    if crossed:
        p.drawLine(4, 18, 18, 4)
    p.end()
    return QIcon(pm)


def password_strength(password: str) -> tuple[int, str, str]:
    """Calcula la seguridad de la contraseña: (puntaje 0-4, texto, color)."""
    if not password:
        return 0, "", COLOR_MUTED
    checks = [
        len(password) >= MIN_PASSWORD_LENGTH,
        len(password) >= 10,
        any(c.islower() for c in password) and any(c.isupper() for c in password),
        any(c.isdigit() for c in password),
        any(not c.isalnum() for c in password),
    ]
    score = min(sum(checks), 4) if checks[0] else 0  # menos del mínimo = muy débil
    if len(password) < 10:
        score = min(score, 3)  # "Muy fuerte" solo con 10 caracteres o más
    levels = [
        ("Muy débil", "#EF4444"),
        ("Débil", "#F97316"),
        ("Aceptable", "#EAB308"),
        ("Fuerte", "#22C55E"),
        ("Muy fuerte", "#10B981"),
    ]
    text, color = levels[score]
    return score, text, color


class _Field(QWidget):
    """Campo con etiqueta arriba, QLineEdit y mensaje de error abajo."""

    def __init__(self, label: str, placeholder: str, password: bool = False,
                 parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        title = QLabel(label.upper())
        title.setObjectName("fieldLabel")
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(placeholder)
        self.error = QLabel("")
        self.error.setObjectName("fieldError")
        self.error.setVisible(False)

        if password:
            self.edit.setEchoMode(QLineEdit.EchoMode.Password)
            self._toggle = QAction(_eye_icon(crossed=True), "Mostrar contraseña", self.edit)
            self._toggle.triggered.connect(self._toggle_visibility)
            self.edit.addAction(self._toggle, QLineEdit.ActionPosition.TrailingPosition)

        layout.addWidget(title)
        layout.addWidget(self.edit)
        layout.addWidget(self.error)
        self.edit.textEdited.connect(lambda _: self.clear_error())

    def _toggle_visibility(self) -> None:
        hidden = self.edit.echoMode() == QLineEdit.EchoMode.Password
        self.edit.setEchoMode(
            QLineEdit.EchoMode.Normal if hidden else QLineEdit.EchoMode.Password)
        self._toggle.setIcon(_eye_icon(crossed=not hidden, color=COLOR_ACCENT if hidden else COLOR_MUTED))
        self._toggle.setText("Ocultar contraseña" if hidden else "Mostrar contraseña")

    def text(self) -> str:
        return self.edit.text()

    def set_error(self, message: str = "") -> None:
        """Marca el campo en rojo; si hay mensaje, lo muestra debajo."""
        self.error.setText(message)
        self.error.setVisible(bool(message.strip()))
        self._set_error_style(True)

    def clear_error(self) -> None:
        self.error.setVisible(False)
        self._set_error_style(False)

    def _set_error_style(self, on: bool) -> None:
        self.edit.setProperty("error", "true" if on else "false")
        self.edit.style().unpolish(self.edit)
        self.edit.style().polish(self.edit)


# ---------------------------------------------------------------------------
# Diálogo de acceso
# ---------------------------------------------------------------------------
class LoginDialog(QDialog):
    """Ventana de acceso: animación del sensor + formularios de login y registro."""

    SETTINGS_ORG = "ProyectoECGESP32"
    SETTINGS_APP = "Login"

    def __init__(self, db: DatabaseManager, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._db = db
        self.authenticated_user: Optional[UserAccount] = None
        self._settings = QSettings(self.SETTINGS_ORG, self.SETTINGS_APP)

        self.setWindowTitle(f"Acceso al sistema | {APP_TITLE}")
        self.setFixedSize(880, 560)
        self.setStyleSheet(LOGIN_STYLESHEET)

        self._animation = EcgAnimationWidget()

        form_panel = QWidget()
        form_panel.setObjectName("formPanel")
        form_panel.setFixedWidth(400)
        form_layout = QVBoxLayout(form_panel)
        form_layout.setContentsMargins(40, 26, 40, 22)
        form_layout.setSpacing(0)

        form_layout.addLayout(self._build_db_indicator())
        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_login_page())
        self._stack.addWidget(self._build_register_page())
        form_layout.addWidget(self._stack, stretch=1)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._animation, stretch=1)
        root.addWidget(form_panel)

        self._load_remembered_user()
        self._refresh_db_indicator()
        self._db_timer = QTimer(self)
        self._db_timer.timeout.connect(self._refresh_db_indicator)
        self._db_timer.start(5000)

    # ------------------------------------------------------- indicador de BD
    def _build_db_indicator(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addStretch(1)
        self._db_dot = QLabel("●")
        self._db_text = QLabel("")
        self._db_text.setObjectName("formHint")
        row.addWidget(self._db_dot)
        row.addWidget(self._db_text)
        return row

    def _refresh_db_indicator(self) -> None:
        ok = self._db.is_connected
        color = COLOR_OK if ok else COLOR_ERROR
        self._db_dot.setStyleSheet(f"color: {color}; font-size: 11px;")
        state = "conectada" if ok else "sin conexión"
        self._db_text.setText(f"BD {self._db.config.database} · {state}")

    # ------------------------------------------------------------- páginas
    def _build_login_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 24, 0, 0)
        layout.setSpacing(14)

        title = QLabel("Bienvenido")
        title.setObjectName("formTitle")
        hint = QLabel("Inicia sesión para comenzar a medir.")
        hint.setObjectName("formHint")

        self._login_user = _Field("Usuario", "Tu nombre de usuario")
        self._login_pass = _Field("Contraseña", "Tu contraseña", password=True)
        self._remember = QCheckBox("Recordar usuario")

        self._login_error = QLabel("")
        self._login_error.setObjectName("fieldError")
        self._login_error.setWordWrap(True)
        self._login_error.setVisible(False)

        enter_btn = QPushButton("Entrar")
        enter_btn.setObjectName("primaryButton")
        enter_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        enter_btn.clicked.connect(self._on_login)
        enter_btn.setDefault(True)

        # Enter en cualquier campo envía el formulario
        self._login_user.edit.returnPressed.connect(self._on_login)
        self._login_pass.edit.returnPressed.connect(self._on_login)

        switch_row = QHBoxLayout()
        switch_row.addStretch(1)
        switch_row.addWidget(QLabel("¿No tienes cuenta?"))
        to_register = QPushButton("Regístrate")
        to_register.setObjectName("linkButton")
        to_register.setCursor(Qt.CursorShape.PointingHandCursor)
        to_register.clicked.connect(lambda: self._show_page(1))
        switch_row.addWidget(to_register)
        switch_row.addStretch(1)

        layout.addWidget(title)
        layout.addWidget(hint)
        layout.addSpacing(8)
        layout.addWidget(self._login_user)
        layout.addWidget(self._login_pass)
        layout.addWidget(self._remember)
        layout.addWidget(self._login_error)
        layout.addSpacing(4)
        layout.addWidget(enter_btn)
        layout.addStretch(1)
        layout.addLayout(switch_row)
        return page

    def _build_register_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(8)

        title = QLabel("Crear cuenta")
        title.setObjectName("formTitle")

        self._reg_name = _Field("Nombre completo", "Ej. Ana López Pérez")
        self._reg_user = _Field("Usuario", "3-30 caracteres, sin espacios")
        self._reg_pass = _Field("Contraseña", f"Mínimo {MIN_PASSWORD_LENGTH} caracteres", password=True)

        # Medidor de seguridad de la contraseña
        strength_row = QHBoxLayout()
        self._strength_bar = QProgressBar()
        self._strength_bar.setRange(0, 4)
        self._strength_bar.setValue(0)
        self._strength_bar.setTextVisible(False)
        self._strength_label = QLabel("")
        self._strength_label.setObjectName("formHint")
        self._strength_label.setFixedWidth(70)
        strength_row.addWidget(self._strength_bar, stretch=1)
        strength_row.addWidget(self._strength_label)
        self._reg_pass.edit.textChanged.connect(self._update_strength)

        self._reg_pass2 = _Field("Confirmar contraseña", "Repite la contraseña", password=True)

        create_btn = QPushButton("Crear cuenta")
        create_btn.setObjectName("primaryButton")
        create_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        create_btn.clicked.connect(self._on_register)
        for field in (self._reg_name, self._reg_user, self._reg_pass, self._reg_pass2):
            field.edit.returnPressed.connect(self._on_register)

        switch_row = QHBoxLayout()
        switch_row.addStretch(1)
        switch_row.addWidget(QLabel("¿Ya tienes cuenta?"))
        to_login = QPushButton("Inicia sesión")
        to_login.setObjectName("linkButton")
        to_login.setCursor(Qt.CursorShape.PointingHandCursor)
        to_login.clicked.connect(lambda: self._show_page(0))
        switch_row.addWidget(to_login)
        switch_row.addStretch(1)

        layout.addWidget(title)
        layout.addWidget(self._reg_name)
        layout.addWidget(self._reg_user)
        layout.addWidget(self._reg_pass)
        layout.addLayout(strength_row)
        layout.addWidget(self._reg_pass2)
        layout.addSpacing(4)
        layout.addWidget(create_btn)
        layout.addStretch(1)
        layout.addLayout(switch_row)
        return page

    def _all_fields(self) -> tuple["_Field", ...]:
        return (self._login_user, self._login_pass, self._reg_name,
                self._reg_user, self._reg_pass, self._reg_pass2)

    def _show_page(self, index: int) -> None:
        for field in self._all_fields():
            field.clear_error()
        self._show_login_error("")
        self._stack.setCurrentIndex(index)
        if index == 0:
            (self._login_pass if self._login_user.text() else self._login_user).edit.setFocus()
        else:
            self._reg_name.edit.setFocus()

    # ------------------------------------------------------ recordar usuario
    def _load_remembered_user(self) -> None:
        saved = self._settings.value("usuario_recordado", "", type=str)
        if saved:
            self._login_user.edit.setText(saved)
            self._remember.setChecked(True)
            self._login_pass.edit.setFocus()
        else:
            self._login_user.edit.setFocus()

    def _save_remembered_user(self, username: str) -> None:
        if self._remember.isChecked():
            self._settings.setValue("usuario_recordado", username)
        else:
            self._settings.remove("usuario_recordado")

    # ------------------------------------------------------------- acciones
    def _show_login_error(self, message: str, success: bool = False) -> None:
        """Muestra un mensaje debajo del formulario (rojo = error, verde = éxito)."""
        color = COLOR_OK if success else COLOR_ERROR
        self._login_error.setStyleSheet(f"color: {color}; font-size: 11px;")
        self._login_error.setText(message)
        self._login_error.setVisible(bool(message))

    def _on_login(self) -> None:
        """Valida usuario y contraseña contra la tabla usuarios."""
        self._show_login_error("")
        self._login_user.clear_error()
        self._login_pass.clear_error()
        username = self._login_user.text().strip()
        password = self._login_pass.text()

        ok = True
        if not username:
            self._login_user.set_error("Escribe tu usuario.")
            ok = False
        if not password:
            self._login_pass.set_error("Escribe tu contraseña.")
            ok = False
        if not ok:
            return

        try:
            user = self._db.authenticate(username, password)
        except DatabaseError as exc:
            self._show_login_error(str(exc))
            self._refresh_db_indicator()
            return
        self._refresh_db_indicator()

        if user is None:
            self._show_login_error("Usuario o contraseña incorrectos.")
            self._login_pass.edit.clear()
            self._login_pass.set_error()  # solo resalta el campo en rojo
            self._login_pass.edit.setFocus()
            return

        self._save_remembered_user(user.nombre_usuario)
        self.authenticated_user = user
        self._db_timer.stop()
        self.accept()

    def _update_strength(self, text: str) -> None:
        score, label, color = password_strength(text)
        # La barra muestra al menos un segmento mientras se escribe
        self._strength_bar.setValue(max(score, 1) if text else 0)
        self._strength_bar.setStyleSheet(
            f"QProgressBar::chunk {{ background-color: {color}; border-radius: 3px; }}")
        self._strength_label.setText(label)
        self._strength_label.setStyleSheet(f"color: {color}; font-size: 11px;")

    def _on_register(self) -> None:
        """Valida cada campo y registra al usuario (INSERT en usuarios)."""
        for field in (self._reg_name, self._reg_user, self._reg_pass, self._reg_pass2):
            field.clear_error()
        name = self._reg_name.text().strip()
        username = self._reg_user.text().strip()
        password = self._reg_pass.text()
        confirm = self._reg_pass2.text()

        ok = True
        if not name or len(name) > 100:
            self._reg_name.set_error("Escribe tu nombre completo (máx. 100 caracteres).")
            ok = False
        if not USERNAME_PATTERN.match(username):
            self._reg_user.set_error("3 a 30 caracteres: letras, números, '_' o '.'.")
            ok = False
        if len(password) < MIN_PASSWORD_LENGTH:
            self._reg_pass.set_error(f"Debe tener al menos {MIN_PASSWORD_LENGTH} caracteres.")
            ok = False
        if password != confirm:
            self._reg_pass2.set_error("Las contraseñas no coinciden.")
            ok = False
        if not ok:
            return

        try:
            self._db.register_user(username, password, name)
        except DuplicateUserError:
            self._reg_user.set_error("Ese nombre de usuario ya está registrado.")
            return
        except ValidationError as exc:
            self._reg_user.set_error(str(exc))
            return
        except DatabaseError as exc:
            self._reg_pass2.set_error(str(exc))
            return

        # Registro exitoso: volver al login con el usuario escrito
        for field in (self._reg_name, self._reg_user, self._reg_pass, self._reg_pass2):
            field.edit.clear()
            field.clear_error()
        self._login_user.edit.setText(username)
        self._login_pass.edit.clear()
        self._show_page(0)
        self._show_login_error("Cuenta creada. Ahora inicia sesión.", success=True)

    def done(self, result: int) -> None:  # noqa: D401
        """Detiene la animación al cerrar el diálogo."""
        self._animation._timer.stop()
        self._db_timer.stop()
        super().done(result)
