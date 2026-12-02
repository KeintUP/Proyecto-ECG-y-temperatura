"""
Interfaz gráfica principal (PyQt6) del monitor de ECG con ESP32 + AD8232.

Cuatro zonas funcionales, en modo oscuro:
  - Panel izquierdo (Control): usuario/BD, fuente de datos (ESP32 o simulador),
    conexión serial, adquisición, filtros (notch, pasa-banda, Kalman Q/R) y exportación.
  - Panel central (Visualización): ECG en tiempo real con PyQtGraph.
  - Panel derecho (Métricas): BPM actual, promedio, mínimo/máximo, intervalo RR,
    latidos detectados, ritmo, estado de electrodos y de conexión.
  - Panel inferior (Consola): registro cronológico de eventos.

Integración con la base de datos:
  - Al iniciar la adquisición se crea un registro en `sesiones`.
  - Cada muestra se guarda en el CSV y en `muestras_ecg`; cada pico R en `latidos`
    (por lotes, en un hilo aparte, con los mismos timestamps que el CSV).
  - Al detener (o si el ESP32 se desconecta) se cierra la sesión.
"""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QCloseEvent, QColor, QFont, QTextCharFormat, QTextCursor
from PyQt6.QtWidgets import (
    QCheckBox,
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

from data_logger import EcgDataLogger
from database import DatabaseError, DatabaseManager, EcgDbWriter, UserAccount
from ecg_processing import (
    DEFAULT_BAND_HIGH_HZ,
    DEFAULT_BAND_LOW_HZ,
    SAMPLE_RATE_HZ,
    EcgProcessor,
)
from plotting import DEFAULT_WINDOW_S, EcgPlotWidget
from sensor_simulator import (
    DEFAULT_BASELINE_MV,
    DEFAULT_HEART_RATE_BPM,
    DEFAULT_MAINS_MV,
    DEFAULT_NOISE_MV,
    SimulatedSensorManager,
)
from serial_manager import (
    AVAILABLE_BAUDRATES,
    DEFAULT_BAUDRATE,
    SerialConnection,
    SerialManager,
    SerialPortInfo,
)

SOURCE_ESP32 = "esp32"
SOURCE_SIMULATOR = "simulador"
DEFAULT_Q = 50.0     # Kalman: ruido de proceso
DEFAULT_R = 10.0     # Kalman: ruido de medición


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
QComboBox, QDoubleSpinBox, QSpinBox {
    background-color: #0F172A;
    color: #F8FAFC;
    border: 1px solid #475569;
    border-radius: 6px;
    padding: 5px 8px;
    min-height: 24px;
}
QComboBox:hover, QDoubleSpinBox:hover, QSpinBox:hover {
    border-color: #38BDF8;
}
QComboBox:disabled, QDoubleSpinBox:disabled, QSpinBox:disabled {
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
QCheckBox {
    background: transparent;
    spacing: 8px;
}
QCheckBox::indicator {
    width: 15px;
    height: 15px;
    border-radius: 4px;
    border: 1px solid #475569;
    background-color: #0F172A;
}
QCheckBox::indicator:checked {
    background-color: #10B981;
    border-color: #10B981;
}
QCheckBox:disabled {
    color: #64748B;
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
    """Ventana principal: adquisición, filtrado, visualización y registro del ECG."""

    def __init__(
        self,
        project_root: Path,
        db: Optional[DatabaseManager] = None,
        user: Optional[UserAccount] = None,
    ) -> None:
        super().__init__()
        self._project_root = project_root
        self._default_csv_path = project_root / "datos" / "registros_ecg.csv"

        # Base de datos y usuario (None si se ejecuta con --sin-bd)
        self._db = db
        self._user = user
        self._session_id: Optional[int] = None
        self._db_writer: Optional[EcgDbWriter] = None

        # Componentes del dominio (separación de responsabilidades)
        self._serial_manager = SerialManager(self)
        self._simulator = SimulatedSensorManager(self)
        self._processor = EcgProcessor(fs=SAMPLE_RATE_HZ, q=DEFAULT_Q, r=DEFAULT_R)
        self._data_logger = EcgDataLogger(self._default_csv_path, fs=SAMPLE_RATE_HZ)

        self._cached_port_devices: list[str] = []
        self._last_warning_text = ""
        self._last_warning_ts = 0.0
        self._rate_count = 0
        self._rate_t0 = time.monotonic()
        self._measured_rate: Optional[float] = None

        self.setWindowTitle("Monitor de ECG | ESP32 + AD8232 + Filtros digitales + Kalman")
        self.setMinimumSize(1320, 780)
        self.setStyleSheet(DARK_STYLESHEET)

        self._build_ui()
        self._connect_signals()
        self._setup_port_monitor_timer()
        self._refresh_serial_ports(log_result=False)

        self._console.append_log(
            f"Sistema iniciado. Guardado automático en: {self._default_csv_path}", "INFO")
        if self._db is not None and self._user is not None:
            self._console.append_log(
                f"Sesión iniciada como '{self._user.nombre_usuario}'. La señal y los latidos "
                f"también se guardarán en la BD '{self._db.config.database}'.", "OK")
        else:
            self._console.append_log("Modo sin base de datos (--sin-bd): solo se guardará el CSV.", "WARN")
        self._console.append_log(
            "Aviso: herramienta académica, no es un dispositivo médico. Si la usas en una persona, "
            "desconecta la laptop del cargador mientras los electrodos estén colocados.", "WARN")

    # ------------------------------------------------------------------
    # Fuente activa (polimorfismo: SerialManager o SimulatedSensorManager)
    # ------------------------------------------------------------------
    @property
    def _source_mode(self) -> str:
        return self._source_combo.currentData()

    @property
    def _active_source(self):
        return self._simulator if self._source_mode == SOURCE_SIMULATOR else self._serial_manager

    # ------------------------------------------------------------------
    # Construcción de la interfaz
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 12, 12, 12)

        splitter = QSplitter(Qt.Orientation.Vertical)
        top = QWidget()
        top_layout = QHBoxLayout(top)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(12)
        top_layout.addWidget(self._create_left_control_panel())
        top_layout.addWidget(self._create_center_plot_panel(), stretch=1)
        top_layout.addWidget(self._create_right_metrics_panel())

        splitter.addWidget(top)
        splitter.addWidget(self._create_bottom_console_panel())
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 1)
        root.addWidget(splitter)

    @staticmethod
    def _scroll_panel(width: int) -> tuple[QFrame, QVBoxLayout]:
        """Crea un panel con barra de desplazamiento vertical."""
        panel = QFrame()
        panel.setObjectName("panelCard")
        panel.setFixedWidth(width)
        outer = QVBoxLayout(panel)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        scroll.setWidget(content)
        outer.addWidget(scroll)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)
        return panel, layout

    @staticmethod
    def _spin(minimum: float, maximum: float, value: float, decimals: int = 1,
              step: float = 1.0, suffix: str = "") -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(minimum, maximum)
        spin.setDecimals(decimals)
        spin.setSingleStep(step)
        spin.setValue(value)
        if suffix:
            spin.setSuffix(suffix)
        return spin

    def _create_left_control_panel(self) -> QWidget:
        panel, layout = self._scroll_panel(320)

        # --- Usuario y base de datos
        user_group = QGroupBox("Usuario y Base de Datos")
        ul = QVBoxLayout(user_group)
        has_db = self._db is not None and self._user is not None
        if has_db:
            assert self._user is not None and self._db is not None
            self._user_label = QLabel(f"{self._user.nombre_completo}\n@{self._user.nombre_usuario}")
            self._db_status_label = QLabel(f"BD: {self._db.config.database} (conectada)")
            self._db_status_label.setStyleSheet("color: #34D399; font-size: 11px;")
        else:
            self._user_label = QLabel("Sin usuario (modo sin BD)")
            self._db_status_label = QLabel("BD: desactivada")
            self._db_status_label.setStyleSheet("color: #FBBF24; font-size: 11px;")
        self._user_label.setStyleSheet("font-weight: 600;")
        row = QHBoxLayout()
        self._profile_btn = QPushButton("Mi perfil")
        self._history_btn = QPushButton("Historial")
        self._profile_btn.setEnabled(has_db)
        self._history_btn.setEnabled(has_db)
        row.addWidget(self._profile_btn)
        row.addWidget(self._history_btn)
        ul.addWidget(self._user_label)
        ul.addWidget(self._db_status_label)
        ul.addLayout(row)
        layout.addWidget(user_group)

        # --- Fuente de datos y simulador
        src_group = QGroupBox("Fuente de Datos")
        sg = QGridLayout(src_group)
        self._source_combo = QComboBox()
        self._source_combo.addItem("ESP32 + AD8232 (serial real)", SOURCE_ESP32)
        self._source_combo.addItem("Simulador de ECG", SOURCE_SIMULATOR)
        self._sim_bpm = self._spin(30, 200, DEFAULT_HEART_RATE_BPM, 0, 1, " BPM")
        self._sim_noise = self._spin(0, 200, DEFAULT_NOISE_MV, 0, 5, " mV")
        self._sim_mains = self._spin(0, 500, DEFAULT_MAINS_MV, 0, 10, " mV")
        self._sim_baseline = self._spin(0, 500, DEFAULT_BASELINE_MV, 0, 10, " mV")
        self._sim_leads_off = QCheckBox("Simular electrodo suelto")
        self._sim_widgets = (self._sim_bpm, self._sim_noise, self._sim_mains,
                             self._sim_baseline, self._sim_leads_off)
        sg.addWidget(self._source_combo, 0, 0, 1, 2)
        for r, (text, w) in enumerate((("Frecuencia:", self._sim_bpm), ("Ruido (σ):", self._sim_noise),
                                       ("Interferencia 60 Hz:", self._sim_mains),
                                       ("Deriva línea base:", self._sim_baseline)), start=1):
            sg.addWidget(QLabel(text), r, 0)
            sg.addWidget(w, r, 1)
        sg.addWidget(self._sim_leads_off, 5, 0, 1, 2)
        layout.addWidget(src_group)

        # --- Conexión serial
        conn_group = QGroupBox("Conexión Serial ESP32")
        cg = QGridLayout(conn_group)
        self._port_combo = QComboBox()
        self._refresh_ports_btn = QPushButton("Actualizar")
        self._baud_combo = QComboBox()
        for b in AVAILABLE_BAUDRATES:
            self._baud_combo.addItem(f"{b} bps", b)
        self._baud_combo.setCurrentIndex(AVAILABLE_BAUDRATES.index(DEFAULT_BAUDRATE))
        self._connect_btn = QPushButton("Conectar")
        self._connect_btn.setObjectName("btnConnect")
        self._disconnect_btn = QPushButton("Desconectar")
        self._disconnect_btn.setObjectName("btnDisconnect")
        self._disconnect_btn.setEnabled(False)
        status_row = QHBoxLayout()
        self._status_dot = QLabel("●")
        self._status_dot.setStyleSheet("color: #EF4444; font-size: 16px;")
        self._status_text = QLabel("Desconectado")
        self._status_text.setStyleSheet("color: #F87171; font-weight: 600;")
        status_row.addWidget(self._status_dot)
        status_row.addWidget(self._status_text, stretch=1)
        cg.addWidget(QLabel("Puerto COM:"), 0, 0)
        cg.addWidget(self._port_combo, 0, 1)
        cg.addWidget(self._refresh_ports_btn, 1, 1)
        cg.addWidget(QLabel("Baudrate:"), 2, 0)
        cg.addWidget(self._baud_combo, 2, 1)
        cg.addWidget(self._connect_btn, 3, 0)
        cg.addWidget(self._disconnect_btn, 3, 1)
        cg.addLayout(status_row, 4, 0, 1, 2)
        layout.addWidget(conn_group)

        # --- Adquisición
        acq_group = QGroupBox("Adquisición")
        al = QHBoxLayout(acq_group)
        self._start_acq_btn = QPushButton("Iniciar")
        self._start_acq_btn.setObjectName("btnStart")
        self._start_acq_btn.setEnabled(False)
        self._stop_acq_btn = QPushButton("Detener")
        self._stop_acq_btn.setObjectName("btnStop")
        self._stop_acq_btn.setEnabled(False)
        al.addWidget(self._start_acq_btn)
        al.addWidget(self._stop_acq_btn)
        layout.addWidget(acq_group)

        # --- Procesamiento de señal
        proc_group = QGroupBox("Procesamiento de Señal")
        pg_ = QGridLayout(proc_group)
        self._notch_combo = QComboBox()
        self._notch_combo.addItem("60 Hz (México)", 60)
        self._notch_combo.addItem("50 Hz", 50)
        self._notch_combo.addItem("Desactivado", None)
        self._band_chk = QCheckBox("Pasa-banda")
        self._band_chk.setChecked(True)
        self._band_low = self._spin(0.05, 5.0, DEFAULT_BAND_LOW_HZ, 2, 0.1, " Hz")
        self._band_high = self._spin(10.0, 120.0, DEFAULT_BAND_HIGH_HZ, 1, 5.0, " Hz")
        self._q_spin = self._spin(0.01, 10000.0, DEFAULT_Q, 2, 5.0)
        self._r_spin = self._spin(0.01, 10000.0, DEFAULT_R, 2, 1.0)
        self._q_spin.setToolTip("Ruido de proceso: mayor Q = sigue más rápido al QRS (menos suavizado).")
        self._r_spin.setToolTip("Ruido de medición: mayor R = más suavizado (puede achatar el QRS).")
        self._reset_kalman_btn = QPushButton("Restablecer filtros")
        pg_.addWidget(QLabel("Notch:"), 0, 0)
        pg_.addWidget(self._notch_combo, 0, 1)
        pg_.addWidget(self._band_chk, 1, 0, 1, 2)
        pg_.addWidget(QLabel("Corte bajo:"), 2, 0)
        pg_.addWidget(self._band_low, 2, 1)
        pg_.addWidget(QLabel("Corte alto:"), 3, 0)
        pg_.addWidget(self._band_high, 3, 1)
        pg_.addWidget(QLabel("Kalman Q:"), 4, 0)
        pg_.addWidget(self._q_spin, 4, 1)
        pg_.addWidget(QLabel("Kalman R:"), 5, 0)
        pg_.addWidget(self._r_spin, 5, 1)
        pg_.addWidget(self._reset_kalman_btn, 6, 0, 1, 2)
        layout.addWidget(proc_group)

        # --- Visualización y exportación
        exp_group = QGroupBox("Visualización y Exportación")
        eg = QGridLayout(exp_group)
        self._window_spin = self._spin(2, 20, DEFAULT_WINDOW_S, 0, 1, " s")
        self._export_csv_btn = QPushButton("Exportar señal CSV")
        self._export_beats_btn = QPushButton("Exportar latidos CSV")
        self._export_png_btn = QPushButton("Exportar gráfica PNG")
        self._clear_session_btn = QPushButton("Limpiar gráfica y métricas")
        eg.addWidget(QLabel("Ventana visible:"), 0, 0)
        eg.addWidget(self._window_spin, 0, 1)
        eg.addWidget(self._export_csv_btn, 1, 0, 1, 2)
        eg.addWidget(self._export_beats_btn, 2, 0, 1, 2)
        eg.addWidget(self._export_png_btn, 3, 0, 1, 2)
        eg.addWidget(self._clear_session_btn, 4, 0, 1, 2)
        layout.addWidget(exp_group)

        layout.addStretch(1)
        self._apply_source_mode_to_controls()
        return panel

    def _create_center_plot_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("panelCard")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 12, 12, 12)
        self._plot_widget = EcgPlotWidget(fs=SAMPLE_RATE_HZ, parent=panel)
        layout.addWidget(self._plot_widget)
        return panel

    def _create_right_metrics_panel(self) -> QWidget:
        panel, layout = self._scroll_panel(270)
        header = QLabel("Métricas en Tiempo Real")
        header.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        layout.addWidget(header)

        self._card_bpm = MetricCard("Frecuencia cardiaca", "-- BPM", "#F43F5E")
        self._card_avg = MetricCard("BPM promedio (últimos 8 latidos)", "-- BPM", "#38BDF8")
        self._card_minmax = MetricCard("BPM mínimo / máximo de la sesión", "-- / --", "#A78BFA")
        self._card_rr = MetricCard("Intervalo R-R", "-- ms", "#FBBF24")
        self._card_beats = MetricCard("Latidos detectados", "0", "#34D399")
        self._card_rhythm = MetricCard("Ritmo (referencial)", "--", "#94A3B8")
        self._card_leads = MetricCard("Electrodos", "--", "#94A3B8")
        self._card_conn = MetricCard("Estado de conexión", "Desconectado", "#F87171")
        for card in (self._card_bpm, self._card_avg, self._card_minmax, self._card_rr,
                     self._card_beats, self._card_rhythm, self._card_leads, self._card_conn):
            layout.addWidget(card)

        self._footer = QLabel("Muestras: 0 | K: -- | Fs real: --")
        self._footer.setStyleSheet("color: #94A3B8; font-size: 11px;")
        self._footer.setWordWrap(True)
        layout.addWidget(self._footer)
        layout.addStretch(1)
        return panel

    def _create_bottom_console_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("panelCard")
        panel.setMinimumHeight(130)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(10, 8, 10, 10)
        header = QHBoxLayout()
        title = QLabel("Consola de Eventos del Sistema")
        title.setStyleSheet("color: #93C5FD; font-weight: 600;")
        clear_btn = QPushButton("Limpiar consola")
        clear_btn.setFixedWidth(130)
        clear_btn.clicked.connect(lambda: (self._console.clear(),
                                           self._console.append_log("Consola limpiada.", "INFO")))
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(clear_btn)
        self._console = EventConsole(panel)
        layout.addLayout(header)
        layout.addWidget(self._console, stretch=1)
        return panel

    # ------------------------------------------------------------------
    # Señales
    # ------------------------------------------------------------------
    def _connect_signals(self) -> None:
        self._refresh_ports_btn.clicked.connect(lambda: self._refresh_serial_ports(log_result=True))
        self._connect_btn.clicked.connect(self._on_connect_clicked)
        self._disconnect_btn.clicked.connect(self._on_disconnect_clicked)
        self._start_acq_btn.clicked.connect(self._on_start_acquisition)
        self._stop_acq_btn.clicked.connect(self._on_stop_acquisition)

        self._source_combo.currentIndexChanged.connect(self._on_source_changed)
        self._sim_bpm.valueChanged.connect(self._simulator.set_heart_rate)
        self._sim_noise.valueChanged.connect(self._simulator.set_noise)
        self._sim_mains.valueChanged.connect(self._simulator.set_mains)
        self._sim_baseline.valueChanged.connect(self._simulator.set_baseline)
        self._sim_leads_off.toggled.connect(self._simulator.set_leads_off)

        self._notch_combo.currentIndexChanged.connect(self._on_filters_changed)
        self._band_chk.toggled.connect(self._on_filters_changed)
        self._band_low.valueChanged.connect(self._on_filters_changed)
        self._band_high.valueChanged.connect(self._on_filters_changed)
        self._q_spin.valueChanged.connect(self._on_kalman_changed)
        self._r_spin.valueChanged.connect(self._on_kalman_changed)
        self._reset_kalman_btn.clicked.connect(self._on_reset_filters)

        self._window_spin.valueChanged.connect(self._plot_widget.set_window_seconds)
        self._export_csv_btn.clicked.connect(self._on_export_csv)
        self._export_beats_btn.clicked.connect(self._on_export_beats)
        self._export_png_btn.clicked.connect(self._on_export_png)
        self._clear_session_btn.clicked.connect(self._on_clear_session)

        self._profile_btn.clicked.connect(self._on_profile_clicked)
        self._history_btn.clicked.connect(self._on_history_clicked)

        for source in (self._serial_manager, self._simulator):
            source.connected_changed.connect(self._on_connected_changed)
            source.acquisition_changed.connect(self._on_acquisition_changed)
            source.samples_received.connect(self._on_samples_received)
            source.leads_off_changed.connect(self._on_leads_off_changed)
            source.validation_warning.connect(self._on_validation_warning)
            source.error_occurred.connect(lambda msg: self._console.append_log(msg, "ERROR"))
            source.unexpected_disconnect.connect(self._on_unexpected_disconnect)

    # ------------------------------------------------------------------
    # Puertos
    # ------------------------------------------------------------------
    def _setup_port_monitor_timer(self) -> None:
        self._port_timer = QTimer(self)
        self._port_timer.setInterval(2000)
        self._port_timer.timeout.connect(self._auto_check_ports)
        self._port_timer.start()

    def _auto_check_ports(self) -> None:
        if self._serial_manager.is_connected:
            return
        ports = SerialConnection.list_available_ports()
        if [p.device for p in ports] != self._cached_port_devices:
            self._populate_ports_combo(ports)

    def _refresh_serial_ports(self, log_result: bool = False) -> None:
        ports = self._serial_manager.refresh_ports()
        self._populate_ports_combo(ports)
        if log_result:
            if ports:
                self._console.append_log(
                    "Puertos detectados: " + ", ".join(p.device for p in ports), "INFO")
            else:
                self._console.append_log("No se detectaron puertos COM.", "WARN")

    def _populate_ports_combo(self, ports: list[SerialPortInfo]) -> None:
        current = self._port_combo.currentData()
        self._port_combo.clear()
        for info in ports:
            self._port_combo.addItem(info.label(), info.device)
        self._cached_port_devices = [p.device for p in ports]
        if current in self._cached_port_devices:
            self._port_combo.setCurrentIndex(self._cached_port_devices.index(current))

    # ------------------------------------------------------------------
    # Fuente, conexión y adquisición
    # ------------------------------------------------------------------
    def _apply_source_mode_to_controls(self) -> None:
        is_sim = self._source_mode == SOURCE_SIMULATOR
        connected = self._active_source.is_connected
        for w in self._sim_widgets:
            w.setEnabled(is_sim)
        serial_editable = (not is_sim) and not connected
        for w in (self._port_combo, self._baud_combo, self._refresh_ports_btn):
            w.setEnabled(serial_editable)
        self._source_combo.setEnabled(not connected)

    def _on_source_changed(self) -> None:
        self._apply_source_mode_to_controls()
        if self._source_mode == SOURCE_SIMULATOR:
            self._console.append_log("Fuente: SIMULADOR de ECG (señal generada por software).", "INFO")
        else:
            self._console.append_log("Fuente: ESP32 + AD8232 (serial real).", "INFO")

    def _on_connect_clicked(self) -> None:
        if self._source_mode == SOURCE_SIMULATOR:
            self._simulator.connect_device()
            return
        port = self._port_combo.currentData()
        if not port:
            QMessageBox.warning(self, "Sin puerto", "Selecciona un puerto COM para conectar el ESP32.")
            return
        baud = int(self._baud_combo.currentData())
        self._console.append_log(f"Conectando a {port} @ {baud} bps...", "INFO")
        self._serial_manager.connect_device(port, baud)

    def _on_disconnect_clicked(self) -> None:
        self._active_source.disconnect_device()
        self._console.append_log("Conexión cerrada por el usuario.", "INFO")

    def _on_start_acquisition(self) -> None:
        # Cada adquisición es una sesión nueva: reiniciar procesamiento y métricas
        self._processor.reset()
        self._data_logger.clear_session()
        self._data_logger.start_session(datetime.now())
        self._plot_widget.clear()
        self._update_metrics()
        self._rate_count, self._rate_t0, self._measured_rate = 0, time.monotonic(), None
        if self._active_source.start_acquisition():
            self._console.append_log(
                "Adquisición iniciada. Los primeros ~2 s el detector aprende la amplitud del QRS.", "OK")

    def _on_stop_acquisition(self) -> None:
        self._active_source.stop_acquisition()
        self._console.append_log("Adquisición detenida.", "WARN")

    def _on_connected_changed(self, connected: bool, detail: str) -> None:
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
            self._console.append_log(
                f"Simulador activo ({detail})." if is_sim else f"ESP32 conectado en {detail}.", "OK")
        else:
            self._status_dot.setStyleSheet("color: #EF4444; font-size: 16px;")
            self._status_text.setText("Desconectado")
            self._status_text.setStyleSheet("color: #F87171; font-weight: 600;")
            self._card_conn.set_value("Desconectado", "#F87171")
            self._card_leads.set_value("--", "#94A3B8")

    def _on_acquisition_changed(self, active: bool) -> None:
        if active:
            self._begin_db_session()
        else:
            self._end_db_session()
        connected = self._active_source.is_connected
        self._start_acq_btn.setEnabled(connected and not active)
        self._stop_acq_btn.setEnabled(connected and active)

    def _on_unexpected_disconnect(self, message: str) -> None:
        self._console.append_log(message, "ERROR")
        self._status_dot.setStyleSheet("color: #F59E0B; font-size: 16px;")
        self._status_text.setText("Desconexión inesperada")
        self._status_text.setStyleSheet("color: #FBBF24; font-weight: 600;")
        self._card_conn.set_value("Desconectado", "#FBBF24")

    def _on_validation_warning(self, message: str) -> None:
        now = time.monotonic()
        if message == self._last_warning_text and now - self._last_warning_ts < 3.0:
            return
        self._last_warning_text, self._last_warning_ts = message, now
        self._console.append_log(message, "WARN")

    def _on_leads_off_changed(self, leads_off: bool) -> None:
        if leads_off:
            self._card_leads.set_value("Desconectados", "#F87171")
            self._console.append_log(
                "Electrodo desconectado (LO+/LO-). Revisa que los 3 electrodos estén bien pegados.", "WARN")
        else:
            self._card_leads.set_value("Conectados", "#34D399")
            self._console.append_log("Electrodos conectados: señal válida.", "OK")

    # ------------------------------------------------------------------
    # Procesamiento de datos
    # ------------------------------------------------------------------
    def _on_samples_received(self, samples: list) -> None:
        """Bloque de muestras (ADC o None): procesar, graficar, guardar en CSV y BD."""
        if not self._active_source.is_acquiring:
            return
        chunk = self._processor.process(samples)
        self._plot_widget.add_chunk(chunk)
        rows, beat_rows = self._data_logger.log_chunk(chunk, self._processor.detector.average_bpm)
        if self._db_writer is not None:
            self._db_writer.enqueue_samples(rows)
            self._db_writer.enqueue_beats(beat_rows)

        # Frecuencia de muestreo real (útil para verificar el firmware)
        self._rate_count += len(samples)
        elapsed = time.monotonic() - self._rate_t0
        if elapsed >= 2.0:
            self._measured_rate = self._rate_count / elapsed
            self._rate_count, self._rate_t0 = 0, time.monotonic()
        self._update_metrics()

    def _on_filters_changed(self) -> None:
        notch = self._notch_combo.currentData()
        band_on = self._band_chk.isChecked()
        self._band_low.setEnabled(band_on)
        self._band_high.setEnabled(band_on)
        try:
            self._processor.filters.configure(
                notch, band_on, self._band_low.value(), self._band_high.value())
        except ValueError as exc:
            self._console.append_log(str(exc), "WARN")
            return
        band = f"{self._band_low.value():g}-{self._band_high.value():g} Hz" if band_on else "apagado"
        self._console.append_log(
            f"Filtros actualizados: notch {'apagado' if notch is None else f'{notch} Hz'}, "
            f"pasa-banda {band}.", "INFO")

    def _on_kalman_changed(self) -> None:
        self._processor.kalman.set_parameters(self._q_spin.value(), self._r_spin.value())
        self._console.append_log(
            f"Kalman actualizado: Q = {self._q_spin.value():g}, R = {self._r_spin.value():g}.", "INFO")

    def _on_reset_filters(self) -> None:
        for w in (self._q_spin, self._r_spin, self._notch_combo, self._band_chk,
                  self._band_low, self._band_high):
            w.blockSignals(True)
        self._q_spin.setValue(DEFAULT_Q)
        self._r_spin.setValue(DEFAULT_R)
        self._notch_combo.setCurrentIndex(0)
        self._band_chk.setChecked(True)
        self._band_low.setValue(DEFAULT_BAND_LOW_HZ)
        self._band_high.setValue(DEFAULT_BAND_HIGH_HZ)
        for w in (self._q_spin, self._r_spin, self._notch_combo, self._band_chk,
                  self._band_low, self._band_high):
            w.blockSignals(False)
        self._on_filters_changed()
        self._on_kalman_changed()

    def _update_metrics(self) -> None:
        s = self._data_logger.statistics

        def fmt(v: Optional[float], unit: str = "", dec: int = 0) -> str:
            return "--" + unit if v is None else f"{v:.{dec}f}{unit}"

        bpm = s.current_bpm
        if bpm is None:
            color, rhythm, rhythm_color = "#F43F5E", "--", "#94A3B8"
        elif bpm < 60:
            color, rhythm, rhythm_color = "#FBBF24", "Lento (< 60 BPM)", "#FBBF24"
        elif bpm > 100:
            color, rhythm, rhythm_color = "#F87171", "Rápido (> 100 BPM)", "#F87171"
        else:
            color, rhythm, rhythm_color = "#F43F5E", "En rango (60-100)", "#34D399"
        self._card_bpm.set_value(fmt(bpm, " BPM"), color)
        self._card_avg.set_value(fmt(s.average_bpm, " BPM"))
        self._card_minmax.set_value(f"{fmt(s.min_bpm)} / {fmt(s.max_bpm)}")
        self._card_rr.set_value(fmt(s.last_rr_ms, " ms"))
        self._card_beats.set_value(str(s.beat_count))
        self._card_rhythm.set_value(rhythm, rhythm_color)
        rate = "--" if self._measured_rate is None else f"{self._measured_rate:.1f} Hz"
        self._footer.setText(
            f"Muestras: {s.sample_count} | K Kalman: {self._processor.kalman.gain:.3f} | Fs real: {rate}")

    # ------------------------------------------------------------------
    # Base de datos
    # ------------------------------------------------------------------
    def _begin_db_session(self) -> None:
        """INSERT en `sesiones` y arranque del hilo que guarda muestras y latidos."""
        if self._db is None or self._user is None or self._session_id is not None:
            return
        is_sim = self._source_mode == SOURCE_SIMULATOR
        f = self._processor.filters
        try:
            self._session_id = self._db.create_session(
                id_usuario=self._user.id_usuario,
                fuente=SOURCE_SIMULATOR if is_sim else SOURCE_ESP32,
                q=self._processor.kalman.q,
                r=self._processor.kalman.r,
                frecuencia_muestreo_hz=SAMPLE_RATE_HZ,
                notch_hz=f.notch_hz,
                pasa_banda=(f.low_hz, f.high_hz) if f.bandpass_enabled else None,
                puerto=None if is_sim else self._port_combo.currentData(),
                baudrate=None if is_sim else int(self._baud_combo.currentData()),
                fecha_inicio=self._data_logger.timestamp_for(0),
            )
        except DatabaseError as exc:
            self._session_id = None
            self._console.append_log(f"No se pudo crear la sesión en la BD (solo CSV): {exc}", "ERROR")
            self._set_db_status(False)
            return
        self._db_writer = EcgDbWriter(self._db.config, self._session_id, self)
        self._db_writer.error_occurred.connect(lambda msg: self._console.append_log(msg, "ERROR"))
        self._db_writer.start()
        self._set_db_status(True)
        self._console.append_log(f"Sesión #{self._session_id} registrada en la base de datos.", "OK")

    def _end_db_session(self) -> None:
        if self._session_id is None:
            return
        samples = beats = 0
        if self._db_writer is not None:
            self._db_writer.stop()
            self._db_writer.wait(10000)
            samples, beats = self._db_writer.samples_saved, self._db_writer.beats_saved
            self._db_writer.deleteLater()
            self._db_writer = None
        try:
            assert self._db is not None
            self._db.close_session(self._session_id)
            self._console.append_log(
                f"Sesión #{self._session_id} cerrada: {samples} muestras y {beats} latidos "
                "guardados en la BD.", "OK")
        except DatabaseError as exc:
            self._console.append_log(f"No se pudo cerrar la sesión en la BD: {exc}", "ERROR")
        self._session_id = None

    def _set_db_status(self, ok: bool) -> None:
        if self._db is None:
            return
        text, color = ("conectada", "#34D399") if ok else ("error", "#F87171")
        self._db_status_label.setText(f"BD: {self._db.config.database} ({text})")
        self._db_status_label.setStyleSheet(f"color: {color}; font-size: 11px;")

    def _on_profile_clicked(self) -> None:
        from user_dialogs import ProfileDialog

        if self._db is None or self._user is None:
            return
        ProfileDialog(self._db, self._user, self).exec()
        self._user_label.setText(f"{self._user.nombre_completo}\n@{self._user.nombre_usuario}")

    def _on_history_clicked(self) -> None:
        from user_dialogs import SessionHistoryDialog

        if self._db is None or self._user is None:
            return
        SessionHistoryDialog(self._db, self._user, lambda: self._session_id, self).exec()

    # ------------------------------------------------------------------
    # Exportación
    # ------------------------------------------------------------------
    def _ask_path(self, title: str, prefix: str, ext: str, filt: str) -> Optional[str]:
        default = self._project_root / "datos" / f"{prefix}_{datetime.now():%Y%m%d_%H%M%S}.{ext}"
        path, _ = QFileDialog.getSaveFileName(self, title, str(default), filt)
        return path or None

    def _on_export_csv(self) -> None:
        if self._data_logger.session_row_count == 0:
            QMessageBox.information(self, "Exportar CSV", "Aún no hay muestras en la sesión actual.")
            return
        path = self._ask_path("Exportar señal a CSV", "export_ecg", "csv", "Archivos CSV (*.csv)")
        if path:
            try:
                saved = self._data_logger.export_csv(path)
                self._console.append_log(f"Señal exportada a CSV: {saved}", "OK")
            except OSError as exc:
                QMessageBox.critical(self, "Error de exportación", str(exc))

    def _on_export_beats(self) -> None:
        if self._data_logger.statistics.beat_count == 0:
            QMessageBox.information(self, "Exportar latidos", "Aún no se han detectado latidos.")
            return
        path = self._ask_path("Exportar latidos a CSV", "export_latidos", "csv", "Archivos CSV (*.csv)")
        if path:
            try:
                saved = self._data_logger.export_beats_csv(path)
                self._console.append_log(f"Latidos exportados a CSV: {saved}", "OK")
            except OSError as exc:
                QMessageBox.critical(self, "Error de exportación", str(exc))

    def _on_export_png(self) -> None:
        path = self._ask_path("Exportar gráfica a PNG", "grafica_ecg", "png", "Imágenes PNG (*.png)")
        if path:
            try:
                saved = self._plot_widget.export_png(path)
                self._console.append_log(f"Gráfica exportada en PNG: {saved}", "OK")
            except Exception as exc:
                QMessageBox.critical(self, "Error de exportación", str(exc))

    def _on_clear_session(self) -> None:
        self._plot_widget.clear()
        self._processor.detector.clear_history()
        # Si se está adquiriendo, conservar la hora de inicio para que los timestamps sigan correctos
        self._data_logger.clear_session(keep_start=self._active_source.is_acquiring)
        self._update_metrics()
        self._console.append_log("Gráfica y métricas reiniciadas.", "INFO")

    def closeEvent(self, event: QCloseEvent) -> None:
        self._port_timer.stop()
        self._serial_manager.disconnect_device(emit_signal=False)
        self._simulator.disconnect_device(emit_signal=False)
        self._end_db_session()
        self._data_logger.close()
        if self._db is not None:
            self._db.close()
        event.accept()
