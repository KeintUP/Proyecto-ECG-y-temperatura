"""
Ventana de acceso al sistema con animación de un termómetro.

Diseño:
  - Panel izquierdo: animación en vivo (QPainter) de un termómetro cuyo nivel
    sube y baja (azul = frío, rojo = caliente), con una mini gráfica de la señal
    original y la filtrada por Kalman, y la lectura actual en °C.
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
import random
import time
from collections import deque
from typing import Optional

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

from kalman_filter import KalmanFilter1D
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
APP_TITLE = "Monitor de Temperatura"
APP_SUBTITLE = "Adquisición y filtrado de temperatura en tiempo real (ESP32 + potenciómetro)"
FOOTER_TEXT = "Ingeniería Biomédica · Universidad Politécnica de Chiapas"

# Paleta de colores de esta ventana
COLOR_BG = "#070D1A"
COLOR_PANEL = "#0D1628"
COLOR_ACCENT = "#FB923C"      # naranja cálido (botones y enlaces)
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
    selection-background-color: #C2410C;
}}
QLineEdit:focus {{
    border: 1px solid {COLOR_ACCENT};
}}
QLineEdit[error="true"] {{
    border: 1px solid {COLOR_ERROR};
}}
QPushButton#primaryButton {{
    background-color: {COLOR_ACCENT};
    color: #431407;
    border: none;
    border-radius: 10px;
    padding: 11px;
    font-size: 14px;
    font-weight: 700;
}}
QPushButton#primaryButton:hover {{
    background-color: #FDBA74;
}}
QPushButton#primaryButton:pressed {{
    background-color: #EA580C;
}}
QPushButton#linkButton {{
    background: transparent;
    color: {COLOR_ACCENT};
    border: none;
    font-weight: 600;
    padding: 2px;
}}
QPushButton#linkButton:hover {{
    color: #FDBA74;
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
# Animación del termómetro
# ---------------------------------------------------------------------------
def _temperature_color(temp_c: float) -> QColor:
    """Color según la temperatura: azul (frío) -> ámbar (tibio) -> rojo (caliente)."""
    stops = [(0.0, QColor("#38BDF8")), (50.0, QColor("#F59E0B")), (100.0, QColor("#EF4444"))]
    t = min(max(temp_c, 0.0), 100.0)
    for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
        if t <= t1:
            k = (t - t0) / (t1 - t0)
            return QColor(
                int(c0.red() + (c1.red() - c0.red()) * k),
                int(c0.green() + (c1.green() - c0.green()) * k),
                int(c0.blue() + (c1.blue() - c0.blue()) * k),
            )
    return stops[-1][1]


class ThermometerAnimationWidget(QWidget):
    """
    Dibuja con QPainter un termómetro cuyo nivel sube y baja con una temperatura
    simulada, y a su lado una mini gráfica en vivo con la señal "cruda" (azul,
    con ruido y picos) y la señal filtrada por Kalman (roja), igual que en la
    ventana principal. Usa el mismo KalmanFilter1D del proyecto.
    """

    SAMPLE_PERIOD_S = 0.1     # 10 muestras por segundo, como el ESP32
    HISTORY = 140             # ~14 s visibles en la mini gráfica
    FPS = 60

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(380)
        self._t0 = time.monotonic()
        self._rng = random.Random(11)
        self._kalman = KalmanFilter1D(q=0.05, r=2.0)
        self._raw: deque[float] = deque(maxlen=self.HISTORY)
        self._filtered: deque[float] = deque(maxlen=self.HISTORY)
        self._next_sample = 0.0
        self._display_temp = 40.0   # nivel del termómetro (animado suavemente)
        self._pulse = 0.0

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(int(1000 / self.FPS))

    # ---------------------------------------------------------------- lógica
    def _true_temperature(self, t: float) -> float:
        """Proceso que se calienta y se enfría lentamente (entre ~15 y ~85 °C)."""
        return 50.0 + 28.0 * math.sin(t / 5.5) + 7.0 * math.sin(t / 1.9)

    def _tick(self) -> None:
        t = time.monotonic() - self._t0
        while self._next_sample <= t:
            raw = self._true_temperature(self._next_sample) + self._rng.gauss(0.0, 1.4)
            if self._rng.random() < 0.03:                      # pico falso ocasional
                raw += self._rng.choice((-1, 1)) * self._rng.uniform(8, 16)
            raw = min(max(raw, 0.0), 100.0)
            self._raw.append(raw)
            self._filtered.append(self._kalman.update(raw))
            self._next_sample += self.SAMPLE_PERIOD_S
        if self._filtered:
            # El "mercurio" se acerca suavemente al valor filtrado
            self._display_temp += (self._filtered[-1] - self._display_temp) * 0.12
        self._pulse = (self._pulse + 0.05) % (2 * math.pi)
        self.update()

    # ---------------------------------------------------------------- geometría
    def _tube_top(self) -> float:
        return 162.0

    def _tube_bottom(self) -> float:
        return self.height() - 196.0

    def _y_for(self, temp_c: float) -> float:
        top, bottom = self._tube_top(), self._tube_bottom()
        return bottom - (min(max(temp_c, 0.0), 100.0) / 100.0) * (bottom - top)

    # ---------------------------------------------------------------- dibujo
    def paintEvent(self, _event) -> None:  # noqa: N802 (nombre de Qt)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()

        grad = QLinearGradient(0, 0, w, h)
        grad.setColorAt(0.0, QColor("#0B0F1E"))
        grad.setColorAt(1.0, QColor("#1A1020"))
        p.fillRect(self.rect(), QBrush(grad))

        self._draw_chart(p, w)
        self._draw_thermometer(p)
        self._draw_texts(p, w, h)
        p.end()

    def _draw_thermometer(self, p: QPainter) -> None:
        cx = 70.0
        top, bottom = self._tube_top(), self._tube_bottom()
        tube_w = 30.0
        bulb_r = 26.0
        bulb_cy = bottom + bulb_r - 4
        color = _temperature_color(self._display_temp)

        # Vidrio del termómetro
        glass = QPainterPath()
        glass.addRoundedRect(QRectF(cx - tube_w / 2, top - 14, tube_w, bottom - top + 20), 15, 15)
        glass.addEllipse(QPointF(cx, bulb_cy), bulb_r, bulb_r)
        glass = glass.simplified()
        p.setPen(QPen(QColor("#475569"), 2))
        p.setBrush(QColor(15, 23, 42, 220))
        p.drawPath(glass)

        # Líquido: bulbo + columna hasta la temperatura actual
        level_y = self._y_for(self._display_temp)
        liquid = QPainterPath()
        liquid.addRoundedRect(QRectF(cx - 8, level_y, 16, bulb_cy - level_y), 8, 8)
        liquid.addEllipse(QPointF(cx, bulb_cy), bulb_r - 7, bulb_r - 7)
        glow = QColor(color)
        glow.setAlpha(int(50 + 30 * math.sin(self._pulse)))
        p.setPen(QPen(glow, 9))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(liquid.simplified())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawPath(liquid.simplified())

        # Brillo del vidrio
        p.setPen(QPen(QColor(255, 255, 255, 40), 3, cap=Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(cx - 7, top - 2), QPointF(cx - 7, bottom - 10))

        # Escala de 0 a 100 °C
        p.setFont(QFont("Segoe UI", 8))
        for temp in range(0, 101, 10):
            y = self._y_for(temp)
            major = temp % 20 == 0
            p.setPen(QPen(QColor("#94A3B8" if major else "#475569"), 1.2))
            p.drawLine(QPointF(cx + 19, y), QPointF(cx + (31 if major else 25), y))
            if major:
                p.setPen(QColor("#94A3B8"))
                p.drawText(QRectF(cx + 34, y - 8, 40, 16),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{temp}°")

        # Ondas de calor cuando está muy caliente
        if self._display_temp > 70:
            alpha = int(min(1.0, (self._display_temp - 70) / 20) * 160)
            p.setPen(QPen(QColor(239, 68, 68, alpha), 2, cap=Qt.PenCapStyle.RoundCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            for k, dx in enumerate((-12, 0, 12)):
                path = QPainterPath()
                y0 = top - 20 - 3 * math.sin(self._pulse + k)
                path.moveTo(cx + dx, y0)
                path.cubicTo(cx + dx - 5, y0 - 6, cx + dx + 5, y0 - 11, cx + dx, y0 - 17)
                p.drawPath(path)

    def _draw_chart(self, p: QPainter, w: int) -> None:
        left, right = 152.0, w - 28.0
        top, bottom = self._tube_top(), self._tube_bottom()

        # Líneas guía alineadas con la escala del termómetro
        p.setPen(QPen(QColor(148, 163, 184, 28), 1))
        for temp in range(0, 101, 20):
            y = self._y_for(temp)
            p.drawLine(QPointF(left, y), QPointF(right, y))

        def series_path(values: deque) -> QPainterPath:
            path = QPainterPath()
            n = len(values)
            if n < 2:
                return path
            step = (right - left) / (self.HISTORY - 1)
            x0 = right - (n - 1) * step
            for i, v in enumerate(values):
                pt = QPointF(x0 + i * step, self._y_for(v))
                if i == 0:
                    path.moveTo(pt)
                else:
                    path.lineTo(pt)
            return path

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(59, 130, 246, 170), 1.3))
        p.drawPath(series_path(self._raw))
        p.setPen(QPen(QColor("#EF4444"), 2.4, cap=Qt.PenCapStyle.RoundCap,
                      join=Qt.PenJoinStyle.RoundJoin))
        p.drawPath(series_path(self._filtered))

        if self._filtered:
            y = self._y_for(self._filtered[-1])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(239, 68, 68, 90))
            p.drawEllipse(QPointF(right, y), 7, 7)
            p.setBrush(QColor("#FECACA"))
            p.drawEllipse(QPointF(right, y), 3, 3)

        p.setFont(QFont("Segoe UI", 8))
        p.setPen(QColor("#60A5FA"))
        p.drawText(QRectF(left, bottom + 10, 120, 16), Qt.AlignmentFlag.AlignLeft, "━  Original")
        p.setPen(QColor("#F87171"))
        p.drawText(QRectF(left + 90, bottom + 10, 140, 16), Qt.AlignmentFlag.AlignLeft, "━  Kalman")

    def _draw_texts(self, p: QPainter, w: int, h: int) -> None:
        p.setPen(QColor("#F8FAFC"))
        p.setFont(QFont("Segoe UI", 20, QFont.Weight.Bold))
        p.drawText(QRectF(28, 30, w - 56, 34), Qt.AlignmentFlag.AlignLeft, APP_TITLE)
        p.setPen(QColor(COLOR_MUTED))
        p.setFont(QFont("Segoe UI", 10))
        p.drawText(QRectF(28, 66, w - 56, 40),
                   Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap, APP_SUBTITLE)

        # Tarjeta con la lectura actual
        color = _temperature_color(self._display_temp)
        card = QRectF(152, h - 128, 220, 64)
        border = QColor(color)
        border.setAlpha(170)
        p.setPen(QPen(border, 1.2))
        p.setBrush(QColor(11, 15, 30, 215))
        p.drawRoundedRect(card, 10, 10)
        p.setPen(QColor(COLOR_MUTED))
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        p.drawText(card.adjusted(14, 9, 0, 0), Qt.AlignmentFlag.AlignLeft, "TEMPERATURA (KALMAN)")
        p.setPen(color)
        p.setFont(QFont("Consolas", 19, QFont.Weight.Bold))
        p.drawText(card.adjusted(14, 24, 0, 0), Qt.AlignmentFlag.AlignLeft,
                   f"{self._display_temp:6.2f} °C")

        p.setPen(QColor("#4B5A70"))
        p.setFont(QFont("Segoe UI", 8))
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

    SETTINGS_ORG = "ProyectoTemperaturaESP32"
    SETTINGS_APP = "Login"

    def __init__(self, db: DatabaseManager, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._db = db
        self.authenticated_user: Optional[UserAccount] = None
        self._settings = QSettings(self.SETTINGS_ORG, self.SETTINGS_APP)

        self.setWindowTitle(f"Acceso al sistema | {APP_TITLE}")
        self.setFixedSize(880, 560)
        self.setStyleSheet(LOGIN_STYLESHEET)

        self._animation = ThermometerAnimationWidget()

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
