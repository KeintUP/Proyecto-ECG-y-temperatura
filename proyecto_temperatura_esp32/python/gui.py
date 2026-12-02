"""
Interfaz gráfica de escritorio en PyQt6 (modo oscuro) para monitoreo de temperatura.

Arquitectura orientada a objetos distribuida en cuatro zonas funcionales:
  - Panel izquierdo: Usuario/BD, fuente de datos (ESP32 o simulador), control serial
    (COM, baudrate, conexión), adquisición, Q/R y exportación.
  - Panel central: Visualización en tiempo real mediante PyQtGraph.
  - Panel derecho: Métricas numéricas en tiempo real y estado del ESP32.
  - Panel inferior: Consola cronológica de eventos del sistema.

Integración con la base de datos:
  - Al iniciar la adquisición se crea un registro en la tabla `sesiones`.
  - Cada muestra se guarda en el CSV y también en la tabla `mediciones`
    (por lotes, en un hilo aparte, con el mismo timestamp que el CSV).
  - Al detener la adquisición (o si el ESP32 se desconecta) se cierra la sesión.
"""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QCloseEvent, QColor, QFont, QTextCharFormat, QTextCursor
from PyQt6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from data_logger import DataLogger, TemperatureStatistics
from database import DatabaseError, DatabaseManager, MeasurementDbWriter, UserAccount
from kalman_filter import KalmanFilter1D
from plotting import TemperaturePlotWidget
from sensor_simulator import (
    DEFAULT_NOISE_STD_C,
    DEFAULT_SAMPLE_RATE_HZ,
    DEFAULT_SPIKE_PROBABILITY,
    SimulatedSensorManager,
)
from serial_manager import (
    AVAILABLE_BAUDRATES,
    DEFAULT_BAUDRATE,
    SerialManager,
    SerialPortInfo,
)

# Valores del selector de fuente de datos
SOURCE_ESP32 = "esp32"
SOURCE_SIMULATOR = "simulador"


DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #0F172A;
    color: #E2E8F0;
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 13px;
}
QGroupBox {
    background-color: #1E293B;
    border: 1px solid #334155;
    border-radius: 8px;
    margin-top: 12px;
    padding: 12px 10px 10px 10px;
    font-weight: 600;
    color: #F8FAFC;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
    color: #93C5FD;
}
QFrame#metricCard {
    background-color: #1E293B;
    border: 1px solid #334155;
    border-radius: 8px;
}
QFrame#panelCard {
    background-color: #111827;
    border: 1px solid #1E293B;
    border-radius: 8px;
}
QComboBox, QDoubleSpinBox {
    background-color: #0F172A;
    color: #F8FAFC;
    border: 1px solid #475569;
    border-radius: 6px;
    padding: 5px 8px;
    min-height: 24px;
}
QComboBox:hover, QDoubleSpinBox:hover {
    border-color: #38BDF8;
}
QComboBox:disabled, QDoubleSpinBox:disabled {
    background-color: #1E293B;
    color: #64748B;
    border-color: #334155;
}
QComboBox QAbstractItemView {
    background-color: #0F172A;
    color: #F8FAFC;
    selection-background-color: #2563EB;
}
QPushButton {
    background-color: #334155;
    color: #F8FAFC;
    border: 1px solid #475569;
    border-radius: 6px;
    padding: 7px 12px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #475569;
    border-color: #64748B;
}
QPushButton:pressed {
    background-color: #1E293B;
}
QPushButton:disabled {
    background-color: #1E293B;
    color: #64748B;
    border-color: #334155;
}
QPushButton#btnConnect {
    background-color: #059669;
    border-color: #10B981;
}
QPushButton#btnConnect:hover {
    background-color: #10B981;
}
QPushButton#btnConnect:disabled {
    background-color: #1E293B;
    border-color: #334155;
}
QPushButton#btnDisconnect {
    background-color: #B91C1C;
    border-color: #DC2626;
}
QPushButton#btnDisconnect:hover {
    background-color: #DC2626;
}
QPushButton#btnDisconnect:disabled {
    background-color: #1E293B;
    border-color: #334155;
}
QPushButton#btnStart {
    background-color: #0284C7;
    border-color: #0EA5E9;
}
QPushButton#btnStart:hover {
    background-color: #0EA5E9;
}
QPushButton#btnStart:disabled {
    background-color: #1E293B;
    border-color: #334155;
}
QPushButton#btnStop {
    background-color: #D97706;
    border-color: #F59E0B;
}
QPushButton#btnStop:hover {
    background-color: #F59E0B;
}
QPushButton#btnStop:disabled {
    background-color: #1E293B;
    border-color: #334155;
}
QPlainTextEdit#eventConsole {
    background-color: #0B1120;
    color: #E2E8F0;
    border: 1px solid #334155;
    border-radius: 6px;
    font-family: "Consolas", "Courier New", monospace;
    font-size: 12px;
    padding: 6px;
}
QSplitter::handle {
    background-color: #1E293B;
}
QLineEdit {
    background-color: #0F172A;
    color: #F8FAFC;
    border: 1px solid #475569;
    border-radius: 6px;
    padding: 6px 8px;
    min-height: 22px;
}
QLineEdit:focus {
    border-color: #38BDF8;
}
QTabWidget::pane {
    border: 1px solid #334155;
    border-radius: 6px;
    background-color: #1E293B;
}
QTabBar::tab {
    background-color: #0F172A;
    color: #94A3B8;
    padding: 8px 16px;
    border: 1px solid #334155;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
}
QTabBar::tab:selected {
    background-color: #1E293B;
    color: #F8FAFC;
}
QTableWidget {
    background-color: #0B1120;
    alternate-background-color: #111827;
    gridline-color: #334155;
    border: 1px solid #334155;
    selection-background-color: #2563EB;
}
QHeaderView::section {
    background-color: #1E293B;
    color: #93C5FD;
    border: 1px solid #334155;
    padding: 4px;
    font-weight: 600;
}
QScrollArea {
    border: none;
    background: transparent;
}
QLabel {
    background: transparent;
}
QScrollBar:vertical {
    background: #0F172A;
    width: 10px;
    margin: 0;
}
QScrollBar::handle:vertical {
    background: #334155;
    border-radius: 5px;
    min-height: 30px;
}
QScrollBar::handle:vertical:hover {
    background: #475569;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: none;
}
"""


class MetricCard(QFrame):
    """Tarjeta visual para mostrar una métrica numérica en el panel derecho."""

    def __init__(
        self,
        title: str,
        initial_value: str = "--",
        accent_color: str = "#F8FAFC",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("metricCard")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(4)

        self._title_label = QLabel(title)
        self._title_label.setStyleSheet("color: #94A3B8; font-size: 11px; font-weight: 600;")

        self._value_label = QLabel(initial_value)
        self._value_label.setStyleSheet(
            f"color: {accent_color}; font-size: 20px; font-weight: 700;"
        )

        layout.addWidget(self._title_label)
        layout.addWidget(self._value_label)

    def set_value(self, text: str, color: Optional[str] = None) -> None:
        """Actualiza el valor mostrado y opcionalmente su color de acento."""
        self._value_label.setText(text)
        if color is not None:
            self._value_label.setStyleSheet(
                f"color: {color}; font-size: 20px; font-weight: 700;"
            )


class EventConsole(QPlainTextEdit):
    """Consola cronológica de eventos con niveles de severidad diferenciados por color."""

    LEVEL_COLORS = {
        "INFO": "#CBD5E1",
        "OK": "#34D399",
        "WARN": "#FBBF24",
        "ERROR": "#F87171",
    }

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("eventConsole")
        self.setReadOnly(True)
        self.setMaximumBlockCount(1000)

    def append_log(self, message: str, level: str = "INFO") -> None:
        """Agrega un mensaje con marca de tiempo y color acorde al nivel."""
        timestamp = datetime.now().strftime("%H:%M:%S")
        color_hex = self.LEVEL_COLORS.get(level.upper(), "#CBD5E1")
        formatted = f"[{timestamp}] [{level.upper()}] {message}"

        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)

        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color_hex))
        cursor.insertText(formatted + "\n", fmt)

        self.setTextCursor(cursor)
        self.ensureCursorVisible()


class MainWindow(QMainWindow):
    """Ventana principal de la aplicación de adquisición y filtrado de temperatura."""

    def __init__(
        self,
        project_root: Path,
        db: Optional[DatabaseManager] = None,
        user: Optional[UserAccount] = None,
    ) -> None:
        super().__init__()
        self._project_root = project_root
        self._default_csv_path = project_root / "datos" / "temperaturas.csv"

        # Base de datos y usuario autenticado (None si se ejecuta con --sin-bd)
        self._db = db
        self._user = user
        self._session_id: Optional[int] = None
        self._db_writer: Optional[MeasurementDbWriter] = None

        # Componentes del dominio (separación de responsabilidades)
        # Dos fuentes de datos con la MISMA interfaz: ESP32 real o simulador
        self._serial_manager = SerialManager(self)
        self._simulator = SimulatedSensorManager(self)
        self._kalman = KalmanFilter1D(q=0.05, r=2.0)
        self._data_logger = DataLogger(self._default_csv_path)

        # Control para evitar saturar la consola si llegan ráfagas de tramas inválidas
        self._last_warning_text: str = ""
        self._last_warning_ts: float = 0.0
        self._cached_port_devices: list[str] = []

        self.setWindowTitle("Monitor de Temperatura ESP32 + Potenciómetro | Filtro de Kalman")
        self.resize(1360, 820)
        self.setMinimumSize(1080, 680)
        self.setStyleSheet(DARK_STYLESHEET)

        self._build_ui()
        self._connect_signals()
        self._refresh_serial_ports(log_result=True)
        self._setup_port_monitor_timer()

        self._console.append_log(
            f"Sistema inicializado. Guardado automático activo en: {self._default_csv_path}",
            "INFO",
        )
        if self._db is not None and self._user is not None:
            self._console.append_log(
                f"Sesión iniciada como '{self._user.nombre_usuario}'. "
                f"Las mediciones también se guardarán en la BD '{self._db.config.database}'.",
                "OK",
            )
        else:
            self._console.append_log(
                "Modo sin base de datos (--sin-bd): solo se guardará el CSV.", "WARN"
            )

    # ------------------------------------------------------------------
    # Fuente de datos activa (polimorfismo: SerialManager o SimulatedSensorManager)
    # ------------------------------------------------------------------
    @property
    def _source_mode(self) -> str:
        return self._source_combo.currentData()

    @property
    def _active_source(self):
        """Devuelve el gestor de la fuente seleccionada (ambos tienen la misma interfaz)."""
        return self._simulator if self._source_mode == SOURCE_SIMULATOR else self._serial_manager

    def _build_ui(self) -> None:
        """Construye los cuatro paneles principales de la interfaz gráfica."""
        central = QWidget(self)
        self.setCentralWidget(central)

        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(12, 12, 12, 12)
        root_layout.setSpacing(10)

        # Divisor vertical: área superior (3 paneles) + área inferior (consola)
        main_vertical_splitter = QSplitter(Qt.Orientation.Vertical)

        top_container = QWidget()
        top_layout = QHBoxLayout(top_container)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(12)

        left_panel = self._create_left_control_panel()
        center_panel = self._create_center_plot_panel()
        right_panel = self._create_right_metrics_panel()

        top_layout.addWidget(left_panel)
        top_layout.addWidget(center_panel, stretch=1)
        top_layout.addWidget(right_panel)

        bottom_panel = self._create_bottom_console_panel()

        main_vertical_splitter.addWidget(top_container)
        main_vertical_splitter.addWidget(bottom_panel)
        main_vertical_splitter.setStretchFactor(0, 4)
        main_vertical_splitter.setStretchFactor(1, 1)

        root_layout.addWidget(main_vertical_splitter)

    def _create_left_control_panel(self) -> QWidget:
        """Panel izquierdo: puerto COM, baudrate, conexión, adquisición, Kalman y exportación."""
        panel = QFrame()
        panel.setObjectName("panelCard")
        panel.setFixedWidth(310)

        # El contenido va dentro de un QScrollArea para que quepa en pantallas pequeñas
        outer_layout = QVBoxLayout(panel)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        scroll.setWidget(content)
        outer_layout.addWidget(scroll)

        layout = QVBoxLayout(content)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        # Grupo 0: Usuario y base de datos
        user_group = QGroupBox("Usuario y Base de Datos")
        user_layout = QVBoxLayout(user_group)
        user_layout.setSpacing(6)
        if self._user is not None and self._db is not None:
            self._user_label = QLabel(
                f"{self._user.nombre_completo}\n@{self._user.nombre_usuario}")
            self._db_status_label = QLabel(f"BD: {self._db.config.database} (conectada)")
            self._db_status_label.setStyleSheet("color: #34D399; font-size: 11px;")
        else:
            self._user_label = QLabel("Sin usuario (modo sin BD)")
            self._db_status_label = QLabel("BD: desactivada")
            self._db_status_label.setStyleSheet("color: #FBBF24; font-size: 11px;")
        self._user_label.setStyleSheet("font-weight: 600;")
        user_layout.addWidget(self._user_label)
        user_layout.addWidget(self._db_status_label)

        user_btn_row = QHBoxLayout()
        self._profile_btn = QPushButton("Mi perfil")
        self._history_btn = QPushButton("Historial")
        user_btn_row.addWidget(self._profile_btn)
        user_btn_row.addWidget(self._history_btn)
        user_layout.addLayout(user_btn_row)
        has_db = self._db is not None and self._user is not None
        self._profile_btn.setEnabled(has_db)
        self._history_btn.setEnabled(has_db)
        layout.addWidget(user_group)

        # Grupo 0.5: Fuente de datos (ESP32 real o simulador de sensores)
        source_group = QGroupBox("Fuente de Datos")
        source_grid = QGridLayout(source_group)
        source_grid.setSpacing(8)

        self._source_combo = QComboBox()
        self._source_combo.addItem("ESP32 + potenciómetro (serial real)", SOURCE_ESP32)
        self._source_combo.addItem("Simulador de sensores", SOURCE_SIMULATOR)

        self._noise_spin = QDoubleSpinBox()
        self._noise_spin.setRange(0.0, 30.0)
        self._noise_spin.setDecimals(2)
        self._noise_spin.setSingleStep(0.5)
        self._noise_spin.setSuffix(" °C")
        self._noise_spin.setValue(DEFAULT_NOISE_STD_C)
        self._noise_spin.setToolTip("Desviación estándar del ruido gaussiano simulado.")

        self._spike_spin = QDoubleSpinBox()
        self._spike_spin.setRange(0.0, 50.0)
        self._spike_spin.setDecimals(1)
        self._spike_spin.setSingleStep(1.0)
        self._spike_spin.setSuffix(" %")
        self._spike_spin.setValue(DEFAULT_SPIKE_PROBABILITY * 100)
        self._spike_spin.setToolTip("Probabilidad de que una muestra sea un pico falso.")

        self._rate_spin = QDoubleSpinBox()
        self._rate_spin.setRange(1.0, 50.0)
        self._rate_spin.setDecimals(0)
        self._rate_spin.setSuffix(" Hz")
        self._rate_spin.setValue(DEFAULT_SAMPLE_RATE_HZ)
        self._rate_spin.setToolTip("Muestras por segundo generadas por el simulador.")

        source_grid.addWidget(self._source_combo, 0, 0, 1, 2)
        source_grid.addWidget(QLabel("Ruido (σ):"), 1, 0)
        source_grid.addWidget(self._noise_spin, 1, 1)
        source_grid.addWidget(QLabel("Picos falsos:"), 2, 0)
        source_grid.addWidget(self._spike_spin, 2, 1)
        source_grid.addWidget(QLabel("Frecuencia:"), 3, 0)
        source_grid.addWidget(self._rate_spin, 3, 1)
        layout.addWidget(source_group)

        # Grupo 1: Conexión Serial
        serial_group = QGroupBox("Conexión Serial ESP32")
        serial_layout = QVBoxLayout(serial_group)
        serial_layout.setSpacing(8)

        port_row = QHBoxLayout()
        self._port_combo = QComboBox()
        self._refresh_ports_btn = QPushButton("Actualizar")
        self._refresh_ports_btn.setFixedWidth(86)
        port_row.addWidget(self._port_combo, stretch=1)
        port_row.addWidget(self._refresh_ports_btn)

        serial_layout.addWidget(QLabel("Puerto COM:"))
        serial_layout.addLayout(port_row)

        serial_layout.addWidget(QLabel("Velocidad (Baudrate):"))
        self._baud_combo = QComboBox()
        for baud in AVAILABLE_BAUDRATES:
            self._baud_combo.addItem(f"{baud} bps", baud)
        default_idx = self._baud_combo.findData(DEFAULT_BAUDRATE)
        if default_idx >= 0:
            self._baud_combo.setCurrentIndex(default_idx)
        serial_layout.addWidget(self._baud_combo)

        conn_btn_row = QHBoxLayout()
        self._connect_btn = QPushButton("Conectar")
        self._connect_btn.setObjectName("btnConnect")
        self._disconnect_btn = QPushButton("Desconectar")
        self._disconnect_btn.setObjectName("btnDisconnect")
        self._disconnect_btn.setEnabled(False)
        conn_btn_row.addWidget(self._connect_btn)
        conn_btn_row.addWidget(self._disconnect_btn)
        serial_layout.addLayout(conn_btn_row)

        # Indicador visual del estado de comunicación
        status_row = QHBoxLayout()
        self._status_dot = QLabel("●")
        self._status_dot.setStyleSheet("color: #EF4444; font-size: 16px;")
        self._status_text = QLabel("Desconectado")
        self._status_text.setStyleSheet("color: #FCA5A5; font-weight: 600;")
        status_row.addWidget(self._status_dot)
        status_row.addWidget(self._status_text, stretch=1)
        serial_layout.addLayout(status_row)

        layout.addWidget(serial_group)

        # Grupo 2: Adquisición en tiempo real
        acq_group = QGroupBox("Control de Adquisición")
        acq_layout = QVBoxLayout(acq_group)
        acq_layout.setSpacing(8)

        self._start_acq_btn = QPushButton("Iniciar adquisición")
        self._start_acq_btn.setObjectName("btnStart")
        self._start_acq_btn.setEnabled(False)

        self._stop_acq_btn = QPushButton("Detener adquisición")
        self._stop_acq_btn.setObjectName("btnStop")
        self._stop_acq_btn.setEnabled(False)

        acq_layout.addWidget(self._start_acq_btn)
        acq_layout.addWidget(self._stop_acq_btn)
        layout.addWidget(acq_group)

        # Grupo 3: Parámetros del Filtro de Kalman
        kalman_group = QGroupBox("Filtro de Kalman (Q y R)")
        kalman_grid = QGridLayout(kalman_group)
        kalman_grid.setSpacing(8)

        self._q_spin = QDoubleSpinBox()
        self._q_spin.setRange(0.0001, 50.0)
        self._q_spin.setDecimals(4)
        self._q_spin.setSingleStep(0.01)
        self._q_spin.setValue(self._kalman.q)
        self._q_spin.setToolTip(
            "Ruido de proceso (Q): valores altos siguen cambios rápidos; bajos suavizan más."
        )

        self._r_spin = QDoubleSpinBox()
        self._r_spin.setRange(0.01, 200.0)
        self._r_spin.setDecimals(3)
        self._r_spin.setSingleStep(0.1)
        self._r_spin.setValue(self._kalman.r)
        self._r_spin.setToolTip(
            "Ruido de medición (R): valores altos confían menos en lecturas bruscas del sensor."
        )

        self._reset_kalman_btn = QPushButton("Restablecer Q/R")

        kalman_grid.addWidget(QLabel("Ruido de proceso (Q):"), 0, 0)
        kalman_grid.addWidget(self._q_spin, 0, 1)
        kalman_grid.addWidget(QLabel("Ruido de medición (R):"), 1, 0)
        kalman_grid.addWidget(self._r_spin, 1, 1)
        kalman_grid.addWidget(self._reset_kalman_btn, 2, 0, 1, 2)
        layout.addWidget(kalman_group)

        # Grupo 4: Almacenamiento y exportación
        export_group = QGroupBox("Datos y Exportación")
        export_layout = QVBoxLayout(export_group)
        export_layout.setSpacing(8)

        self._export_csv_btn = QPushButton("Exportar datos (.CSV)")
        self._export_png_btn = QPushButton("Exportar gráfica (.PNG)")
        self._clear_session_btn = QPushButton("Limpiar gráfica y métricas")

        export_layout.addWidget(self._export_csv_btn)
        export_layout.addWidget(self._export_png_btn)
        export_layout.addWidget(self._clear_session_btn)
        layout.addWidget(export_group)

        layout.addStretch(1)
        self._apply_source_mode_to_controls()
        return panel

    def _create_center_plot_panel(self) -> QWidget:
        """Panel central: gráfica en tiempo real de PyQtGraph."""
        panel = QFrame()
        panel.setObjectName("panelCard")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 12, 12, 12)

        self._plot_widget = TemperaturePlotWidget(parent=panel)
        layout.addWidget(self._plot_widget)
        return panel

    def _create_right_metrics_panel(self) -> QWidget:
        """Panel derecho: indicadores numéricos en tiempo real y estado del ESP32."""
        panel = QFrame()
        panel.setObjectName("panelCard")
        panel.setFixedWidth(260)

        layout = QVBoxLayout(panel)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        header = QLabel("Métricas en Tiempo Real")
        header.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        header.setStyleSheet("color: #F8FAFC; padding: 2px 4px;")
        layout.addWidget(header)

        self._card_raw = MetricCard("Temperatura actual (potenciómetro)", "-- °C", "#38BDF8")
        self._card_kalman = MetricCard("Temperatura filtrada (Kalman)", "-- °C", "#F87171")
        self._card_min = MetricCard("Temperatura mínima registrada", "-- °C", "#34D399")
        self._card_max = MetricCard("Temperatura máxima registrada", "-- °C", "#FBBF24")
        self._card_avg = MetricCard("Temperatura promedio", "-- °C", "#A78BFA")
        self._card_conn = MetricCard("Estado de conexión ESP32", "Desconectado", "#F87171")

        for card in (
            self._card_raw,
            self._card_kalman,
            self._card_min,
            self._card_max,
            self._card_avg,
            self._card_conn,
        ):
            layout.addWidget(card)

        self._samples_footer = QLabel("Muestras: 0 | Ganancia K: --")
        self._samples_footer.setStyleSheet("color: #94A3B8; font-size: 11px; padding: 4px;")
        layout.addWidget(self._samples_footer)

        layout.addStretch(1)
        return panel

    def _create_bottom_console_panel(self) -> QWidget:
        """Panel inferior: consola de eventos cronológicos."""
        panel = QFrame()
        panel.setObjectName("panelCard")
        panel.setMinimumHeight(140)

        layout = QVBoxLayout(panel)
        layout.setContentsMargins(10, 8, 10, 10)
        layout.setSpacing(6)

        header_row = QHBoxLayout()
        title = QLabel("Consola de Eventos del Sistema")
        title.setStyleSheet("color: #93C5FD; font-weight: 600;")
        clear_log_btn = QPushButton("Limpiar consola")
        clear_log_btn.setFixedWidth(130)
        clear_log_btn.clicked.connect(self._on_clear_console)

        header_row.addWidget(title)
        header_row.addStretch(1)
        header_row.addWidget(clear_log_btn)

        self._console = EventConsole(panel)
        layout.addLayout(header_row)
        layout.addWidget(self._console, stretch=1)
        return panel

    def _connect_signals(self) -> None:
        """Conecta señales de controles UI con los módulos de lógica y serial."""
        self._refresh_ports_btn.clicked.connect(
            lambda: self._refresh_serial_ports(log_result=True)
        )
        self._connect_btn.clicked.connect(self._on_connect_clicked)
        self._disconnect_btn.clicked.connect(self._on_disconnect_clicked)
        self._start_acq_btn.clicked.connect(self._on_start_acquisition)
        self._stop_acq_btn.clicked.connect(self._on_stop_acquisition)

        self._q_spin.valueChanged.connect(self._on_kalman_params_changed)
        self._r_spin.valueChanged.connect(self._on_kalman_params_changed)
        self._reset_kalman_btn.clicked.connect(self._on_reset_kalman_params)

        self._export_csv_btn.clicked.connect(self._on_export_csv)
        self._export_png_btn.clicked.connect(self._on_export_png)
        self._clear_session_btn.clicked.connect(self._on_clear_session)

        # Fuente de datos y parámetros del simulador
        self._source_combo.currentIndexChanged.connect(self._on_source_changed)
        self._noise_spin.valueChanged.connect(self._simulator.set_noise_std)
        self._spike_spin.valueChanged.connect(
            lambda v: self._simulator.set_spike_probability(v / 100.0))
        self._rate_spin.valueChanged.connect(self._simulator.set_sample_rate)

        # Usuario y base de datos
        self._profile_btn.clicked.connect(self._on_profile_clicked)
        self._history_btn.clicked.connect(self._on_history_clicked)

        # Señales de AMBAS fuentes (seguras entre hilos). Solo una está activa a la vez.
        for source in (self._serial_manager, self._simulator):
            source.connected_changed.connect(self._on_connected_changed)
            source.acquisition_changed.connect(self._on_acquisition_changed)
            source.temperature_received.connect(self._on_temperature_received)
            source.validation_warning.connect(self._on_validation_warning)
            source.error_occurred.connect(self._on_serial_error)
            source.unexpected_disconnect.connect(self._on_unexpected_disconnect)

    def _setup_port_monitor_timer(self) -> None:
        """Supervisa cambios en puertos USB disponibles cuando no hay conexión activa."""
        self._port_timer = QTimer(self)
        self._port_timer.setInterval(2000)
        self._port_timer.timeout.connect(self._auto_check_ports)
        self._port_timer.start()

    def _auto_check_ports(self) -> None:
        """Actualiza automáticamente el listado COM si se conecta un nuevo dispositivo."""
        if self._serial_manager.is_connected:
            return
        ports = self._serial_manager.refresh_ports()
        devices = [p.device for p in ports]
        if devices != self._cached_port_devices:
            self._populate_ports_combo(ports)

    def _refresh_serial_ports(self, log_result: bool = False) -> None:
        """Consulta puertos COM disponibles y los carga en el selector."""
        ports = self._serial_manager.refresh_ports()
        self._populate_ports_combo(ports)
        if log_result:
            if ports:
                names = ", ".join(p.device for p in ports)
                self._console.append_log(f"Puertos COM detectados: {names}", "INFO")
            else:
                self._console.append_log(
                    "No se detectaron puertos COM disponibles.", "WARN"
                )

    def _populate_ports_combo(self, ports: list[SerialPortInfo]) -> None:
        """Rellena el QComboBox preservando la selección anterior cuando sea posible."""
        previous = self._port_combo.currentData()
        self._cached_port_devices = [p.device for p in ports]

        self._port_combo.blockSignals(True)
        self._port_combo.clear()
        if not ports:
            self._port_combo.addItem("Sin puertos detectados", "")
        else:
            for info in ports:
                self._port_combo.addItem(info.label(), info.device)
            if previous:
                idx = self._port_combo.findData(previous)
                if idx >= 0:
                    self._port_combo.setCurrentIndex(idx)
        self._port_combo.blockSignals(False)

    # ------------------------------------------------------------------
    # Fuente de datos
    # ------------------------------------------------------------------
    def _apply_source_mode_to_controls(self) -> None:
        """Habilita los controles que corresponden a la fuente elegida."""
        is_sim = self._source_mode == SOURCE_SIMULATOR
        connected = self._active_source.is_connected
        for w in (self._noise_spin, self._spike_spin, self._rate_spin):
            w.setEnabled(is_sim)
        serial_editable = (not is_sim) and not connected
        self._port_combo.setEnabled(serial_editable)
        self._baud_combo.setEnabled(serial_editable)
        self._refresh_ports_btn.setEnabled(serial_editable)
        self._source_combo.setEnabled(not connected)

    def _on_source_changed(self) -> None:
        """Cambia entre ESP32 real y simulador (solo cuando no hay conexión)."""
        self._apply_source_mode_to_controls()
        if self._source_mode == SOURCE_SIMULATOR:
            self._console.append_log(
                "Fuente cambiada a SIMULADOR de sensores (datos generados por software).", "INFO")
        else:
            self._console.append_log("Fuente cambiada a ESP32 + potenciómetro (serial real).", "INFO")

    def _on_connect_clicked(self) -> None:
        """Conecta la fuente elegida: ESP32 por serial o el simulador."""
        if self._source_mode == SOURCE_SIMULATOR:
            self._console.append_log("Activando simulador de sensores...", "INFO")
            self._simulator.connect_device()
            return

        port = self._port_combo.currentData()
        baudrate = int(self._baud_combo.currentData())

        if not port:
            self._console.append_log(
                "Selecciona un puerto COM válido antes de conectar.", "WARN"
            )
            return

        self._console.append_log(
            f"Conectando con ESP32 en {port} a {baudrate} baudios...", "INFO"
        )
        self._serial_manager.connect_device(port, baudrate)

    def _on_disconnect_clicked(self) -> None:
        """Cierra ordenadamente la conexión con la fuente activa."""
        self._active_source.disconnect_device()
        self._console.append_log("Conexión cerrada por el usuario.", "INFO")

    def _on_start_acquisition(self) -> None:
        """Comienza la recepción, filtrado y graficación de mediciones."""
        if self._active_source.start_acquisition():
            self._console.append_log(
                "Adquisición en tiempo real iniciada.", "OK"
            )

    def _on_stop_acquisition(self) -> None:
        """Detiene la adquisición manteniendo abierta la conexión."""
        self._active_source.stop_acquisition()
        self._console.append_log("Adquisición detenida.", "WARN")

    def _on_connected_changed(self, connected: bool, detail: str) -> None:
        """Actualiza controles e indicadores tras conectar o desconectar."""
        self._connect_btn.setEnabled(not connected)
        self._disconnect_btn.setEnabled(connected)
        self._apply_source_mode_to_controls()

        self._start_acq_btn.setEnabled(connected)
        self._stop_acq_btn.setEnabled(False)

        if connected:
            is_sim = self._source_mode == SOURCE_SIMULATOR
            self._status_dot.setStyleSheet("color: #10B981; font-size: 16px;")
            self._status_text.setText(f"Conectado ({detail})")
            self._status_text.setStyleSheet("color: #34D399; font-weight: 600;")
            self._card_conn.set_value("Simulador" if is_sim else "Conectado", "#34D399")
            if is_sim:
                self._console.append_log(f"Simulador activo ({detail}).", "OK")
            else:
                self._console.append_log(f"ESP32 conectado correctamente en {detail}.", "OK")
        else:
            self._status_dot.setStyleSheet("color: #EF4444; font-size: 16px;")
            self._status_text.setText("Desconectado")
            self._status_text.setStyleSheet("color: #FCA5A5; font-weight: 600;")
            self._card_conn.set_value("Desconectado", "#F87171")
            self._refresh_serial_ports(log_result=False)

    def _on_acquisition_changed(self, active: bool) -> None:
        """Actualiza botones e indicadores y abre/cierra la sesión en la base de datos."""
        # Base de datos: abrir sesión al iniciar, cerrarla al detener o desconectar
        if active:
            self._begin_db_session()
        else:
            self._end_db_session()

        if self._active_source.is_connected:
            self._start_acq_btn.setEnabled(not active)
            self._stop_acq_btn.setEnabled(active)
            if active:
                self._status_dot.setStyleSheet("color: #38BDF8; font-size: 16px;")
                self._status_text.setText("Adquiriendo datos")
                self._status_text.setStyleSheet("color: #38BDF8; font-weight: 600;")
                self._card_conn.set_value("Adquiriendo", "#38BDF8")
            else:
                self._status_dot.setStyleSheet("color: #10B981; font-size: 16px;")
                self._status_text.setText("Conectado (en espera)")
                self._status_text.setStyleSheet("color: #34D399; font-weight: 600;")
                self._card_conn.set_value("Conectado", "#34D399")

    def _on_kalman_params_changed(self) -> None:
        """Actualiza dinámicamente Q y R en el Filtro de Kalman."""
        q_val = self._q_spin.value()
        r_val = self._r_spin.value()
        self._kalman.set_parameters(q_val, r_val)
        self._console.append_log(
            f"Parámetros de Kalman actualizados -> Q={q_val:.4f}, R={r_val:.3f}",
            "INFO",
        )

    def _on_reset_kalman_params(self) -> None:
        """Restaura valores recomendados por defecto para Q y R."""
        self._q_spin.blockSignals(True)
        self._r_spin.blockSignals(True)
        self._q_spin.setValue(0.05)
        self._r_spin.setValue(2.0)
        self._q_spin.blockSignals(False)
        self._r_spin.blockSignals(False)
        self._kalman.set_parameters(0.05, 2.0)
        self._console.append_log(
            "Parámetros de Kalman restablecidos a valores iniciales (Q=0.0500, R=2.000).",
            "INFO",
        )

    def _on_temperature_received(self, raw_c: float) -> None:
        """Procesa cada muestra recibida: filtra, grafica, guarda CSV y actualiza KPIs."""
        # Ignorar una muestra que llegue justo después de presionar "Detener"
        # (así el CSV y la base de datos siempre tienen las mismas filas)
        if not self._active_source.is_acquiring:
            return
        kalman_c = self._kalman.update(raw_c)
        self._plot_widget.add_sample(raw_c, kalman_c)
        record, stats = self._data_logger.log_measurement(raw_c, kalman_c)
        self._update_metrics_cards(stats)

        # Misma muestra (y mismo timestamp) hacia la tabla `mediciones`
        if self._db_writer is not None:
            self._db_writer.enqueue(
                record.timestamp, record.raw_temperature_c, record.kalman_temperature_c)

    # ------------------------------------------------------------------
    # Base de datos: sesiones y mediciones
    # ------------------------------------------------------------------
    def _begin_db_session(self) -> None:
        """INSERT en `sesiones` y arranque del hilo que guarda las mediciones."""
        if self._db is None or self._user is None or self._session_id is not None:
            return
        is_sim = self._source_mode == SOURCE_SIMULATOR
        try:
            self._session_id = self._db.create_session(
                id_usuario=self._user.id_usuario,
                fuente=SOURCE_SIMULATOR if is_sim else SOURCE_ESP32,
                q=self._kalman.q,
                r=self._kalman.r,
                puerto=None if is_sim else self._port_combo.currentData(),
                baudrate=None if is_sim else int(self._baud_combo.currentData()),
            )
        except DatabaseError as exc:
            self._session_id = None
            self._console.append_log(
                f"No se pudo crear la sesión en la BD (solo se guardará el CSV): {exc}", "ERROR")
            self._set_db_status(False)
            return

        self._db_writer = MeasurementDbWriter(self._db.config, self._session_id, self)
        self._db_writer.error_occurred.connect(
            lambda msg: self._console.append_log(msg, "ERROR"))
        self._db_writer.start()
        self._set_db_status(True)
        self._console.append_log(
            f"Sesión #{self._session_id} registrada en la base de datos.", "OK")

    def _end_db_session(self) -> None:
        """Guarda las mediciones pendientes y marca la hora de fin de la sesión."""
        if self._session_id is None:
            return
        saved = 0
        if self._db_writer is not None:
            self._db_writer.stop()       # guarda lo que quede en la cola
            self._db_writer.wait(5000)
            saved = self._db_writer.total_saved
            self._db_writer.deleteLater()
            self._db_writer = None
        try:
            assert self._db is not None
            self._db.close_session(self._session_id)
            self._console.append_log(
                f"Sesión #{self._session_id} cerrada: {saved} mediciones guardadas en la BD.",
                "OK")
        except DatabaseError as exc:
            self._console.append_log(f"No se pudo cerrar la sesión en la BD: {exc}", "ERROR")
        self._session_id = None

    def _set_db_status(self, ok: bool) -> None:
        """Actualiza la etiqueta de estado de la BD en el panel izquierdo."""
        if self._db is None:
            return
        if ok:
            self._db_status_label.setText(f"BD: {self._db.config.database} (conectada)")
            self._db_status_label.setStyleSheet("color: #34D399; font-size: 11px;")
        else:
            self._db_status_label.setText(f"BD: {self._db.config.database} (error)")
            self._db_status_label.setStyleSheet("color: #F87171; font-size: 11px;")

    def _on_profile_clicked(self) -> None:
        """Abre la ventana para modificar nombre y contraseña del usuario."""
        from user_dialogs import ProfileDialog  # importación local: solo se usa aquí

        if self._db is None or self._user is None:
            return
        ProfileDialog(self._db, self._user, self).exec()
        self._user_label.setText(f"{self._user.nombre_completo}\n@{self._user.nombre_usuario}")

    def _on_history_clicked(self) -> None:
        """Abre la ventana de consulta/modificación de sesiones guardadas."""
        from user_dialogs import SessionHistoryDialog

        if self._db is None or self._user is None:
            return
        SessionHistoryDialog(self._db, self._user, lambda: self._session_id, self).exec()

    def _update_metrics_cards(self, stats: TemperatureStatistics) -> None:
        """Refresca las tarjetas numéricas del panel derecho."""
        if stats.count == 0:
            self._card_raw.set_value("-- °C")
            self._card_kalman.set_value("-- °C")
            self._card_min.set_value("-- °C")
            self._card_max.set_value("-- °C")
            self._card_avg.set_value("-- °C")
            self._samples_footer.setText("Muestras: 0 | Ganancia K: --")
            return

        assert stats.current_raw_c is not None
        assert stats.current_kalman_c is not None
        assert stats.min_c is not None
        assert stats.max_c is not None
        assert stats.average_c is not None

        self._card_raw.set_value(f"{stats.current_raw_c:.2f} °C")
        self._card_kalman.set_value(f"{stats.current_kalman_c:.2f} °C")
        self._card_min.set_value(f"{stats.min_c:.2f} °C")
        self._card_max.set_value(f"{stats.max_c:.2f} °C")
        self._card_avg.set_value(f"{stats.average_c:.2f} °C")
        self._samples_footer.setText(
            f"Muestras: {stats.count} | Ganancia K: {self._kalman.gain:.3f}"
        )

    def _on_validation_warning(self, message: str) -> None:
        """Registra advertencias de tramas inválidas evitando inundar la consola."""
        now = time.monotonic()
        if message == self._last_warning_text and (now - self._last_warning_ts) < 3.0:
            return
        self._last_warning_text = message
        self._last_warning_ts = now
        self._console.append_log(message, "WARN")

    def _on_serial_error(self, message: str) -> None:
        """Muestra errores de comunicación serial en la consola sin cerrar la app."""
        self._console.append_log(message, "ERROR")

    def _on_unexpected_disconnect(self, message: str) -> None:
        """Maneja desconexiones físicas inesperadas del ESP32."""
        self._console.append_log(message, "ERROR")
        self._status_dot.setStyleSheet("color: #F59E0B; font-size: 16px;")
        self._status_text.setText("Desconexión inesperada")
        self._status_text.setStyleSheet("color: #FBBF24; font-weight: 600;")
        self._card_conn.set_value("Desconectado", "#FBBF24")

    def _on_export_csv(self) -> None:
        """Abre un diálogo para exportar las mediciones adquiridas a un CSV."""
        if self._data_logger.record_count == 0:
            QMessageBox.information(
                self,
                "Exportar CSV",
                "Aún no hay mediciones capturadas en la sesión actual.",
            )
            return

        default_name = str(
            self._project_root
            / "datos"
            / f"export_temperaturas_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        )
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "Exportar mediciones a CSV",
            default_name,
            "Archivos CSV (*.csv)",
        )
        if not file_path:
            return

        try:
            saved_path = self._data_logger.export_csv(file_path, session_only=True)
            self._console.append_log(
                f"Datos exportados correctamente a CSV: {saved_path}", "OK"
            )
        except OSError as exc:
            self._console.append_log(f"Error al exportar CSV: {exc}", "ERROR")
            QMessageBox.critical(self, "Error de exportación", str(exc))

    def _on_export_png(self) -> None:
        """Abre un diálogo para guardar la gráfica actual en formato PNG."""
        default_name = str(
            self._project_root
            / "datos"
            / f"grafica_temperatura_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        )
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "Exportar gráfica a PNG",
            default_name,
            "Imágenes PNG (*.png)",
        )
        if not file_path:
            return

        try:
            saved_path = self._plot_widget.export_png(file_path)
            self._console.append_log(
                f"Gráfica exportada correctamente en PNG: {saved_path}", "OK"
            )
        except Exception as exc:
            self._console.append_log(f"Error al exportar PNG: {exc}", "ERROR")
            QMessageBox.critical(self, "Error de exportación", str(exc))

    def _on_clear_session(self) -> None:
        """Reinicia la gráfica, el estado interno de Kalman y las métricas de sesión."""
        self._plot_widget.clear_plot()
        self._kalman.reset()
        self._data_logger.clear_session(reset_file=False)
        self._update_metrics_cards(self._data_logger.statistics)
        self._console.append_log(
            "Gráfica, métricas y estado del Filtro de Kalman reiniciados.", "INFO"
        )

    def _on_clear_console(self) -> None:
        """Limpia el historial visible de la consola inferior."""
        self._console.clear()
        self._console.append_log("Consola limpiada.", "INFO")

    def closeEvent(self, event: QCloseEvent) -> None:
        """Detiene hilos seriales y cierra archivos antes de finalizar la aplicación."""
        self._port_timer.stop()
        self._serial_manager.disconnect_device(emit_signal=False)
        self._simulator.disconnect_device(emit_signal=False)
        self._end_db_session()  # por si se cerró la ventana adquiriendo
        self._data_logger.close()
        if self._db is not None:
            self._db.close()
        event.accept()
