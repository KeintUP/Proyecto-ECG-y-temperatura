"""
Visualización del ECG en tiempo real con PyQtGraph.

  - Curva azul: señal original (mV en la salida del AD8232).
  - Curva roja: señal filtrada (notch + pasa-banda + Kalman).
  - Puntos amarillos: picos R detectados.
  - Ventana deslizante configurable (segundos), zoom, desplazamiento (pan),
    cursor de inspección, auto-escalado y exportación a PNG.

La gráfica NO se redibuja con cada bloque de datos: se marca como "pendiente"
y un temporizador la refresca ~30 veces por segundo (fluido y ligero).
"""

from __future__ import annotations

from collections import deque
from pathlib import Path
from typing import Optional

import numpy as np
import pyqtgraph as pg
import pyqtgraph.exporters
from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ecg_processing import SAMPLE_RATE_HZ, ProcessedChunk

MAX_HISTORY_S = 30          # segundos guardados para poder desplazarse hacia atrás
DEFAULT_WINDOW_S = 5.0      # segundos visibles en modo "seguir"
REFRESH_MS = 33             # ~30 cuadros por segundo


class EcgPlotWidget(QWidget):
    """Gráfica interactiva de ECG en modo oscuro."""

    follow_changed = pyqtSignal(bool)

    def __init__(self, fs: float = SAMPLE_RATE_HZ, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._fs = float(fs)
        capacity = int(MAX_HISTORY_S * self._fs)
        self._t = np.full(capacity, np.nan)
        self._raw = np.full(capacity, np.nan)
        self._filt = np.full(capacity, np.nan)
        self._count = 0                      # muestras válidas en el búfer
        self._beats: deque[tuple[float, float]] = deque(maxlen=400)
        self._window_s = DEFAULT_WINDOW_S
        self._follow = True
        self._dirty = False
        self._setting_range = False

        self._build_ui()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh)
        self._timer.start(REFRESH_MS)

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        bar = QHBoxLayout()
        self._cursor_label = QLabel("Cursor: pasa el puntero sobre la gráfica para inspeccionar valores")
        self._cursor_label.setStyleSheet(
            "color: #CBD5E1; font-family: 'Consolas', monospace; font-size: 12px;")
        self._show_raw = QCheckBox("Mostrar original")
        self._show_raw.setChecked(True)
        self._show_raw.toggled.connect(lambda on: self._raw_curve.setVisible(on))
        self._follow_chk = QCheckBox("Seguir en tiempo real")
        self._follow_chk.setChecked(True)
        self._follow_chk.toggled.connect(self.set_follow)
        auto_btn = QPushButton("Auto-escalar")
        auto_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        auto_btn.clicked.connect(self.enable_auto_range)
        bar.addWidget(self._cursor_label, stretch=1)
        bar.addWidget(self._show_raw)
        bar.addWidget(self._follow_chk)
        bar.addWidget(auto_btn)
        layout.addLayout(bar)

        pg.setConfigOptions(antialias=True)
        self._plot = pg.PlotWidget()
        self._plot.setBackground("#0B1120")
        self._plot.setTitle("Electrocardiograma (AD8232) en Tiempo Real", color="#F8FAFC", size="13pt")
        self._plot.showGrid(x=True, y=True, alpha=0.18)
        label_style = {"color": "#CBD5E1", "font-size": "12px"}
        self._plot.setLabel("bottom", "Tiempo", units="s", **label_style)
        self._plot.setLabel("left", "Amplitud", units="mV", **label_style)
        self._plot.getAxis("left").enableAutoSIPrefix(False)
        self._plot.getAxis("bottom").enableAutoSIPrefix(False)
        self._plot.addLegend(offset=(12, 12), labelTextColor="#E2E8F0")

        self._raw_curve = self._plot.plot(
            pen=pg.mkPen("#3B82F6", width=1.4), name="ECG original", connect="finite")
        self._filt_curve = self._plot.plot(
            pen=pg.mkPen("#EF4444", width=2.0), name="ECG filtrado (Kalman)", connect="finite")
        self._beat_scatter = pg.ScatterPlotItem(
            size=9, brush=pg.mkBrush("#FACC15"), pen=pg.mkPen("#0B1120", width=1), name="Picos R")
        self._plot.addItem(self._beat_scatter)

        vb = self._plot.getViewBox()
        vb.setMouseEnabled(x=True, y=True)
        vb.setAutoVisible(y=True)
        vb.sigRangeChangedManually.connect(self._on_manual_range)

        # Cursor de inspección (línea vertical)
        self._vline = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen("#94A3B8", style=Qt.PenStyle.DashLine))
        self._plot.addItem(self._vline, ignoreBounds=True)
        self._mouse_proxy = pg.SignalProxy(self._plot.scene().sigMouseMoved, rateLimit=30,
                                           slot=self._on_mouse_moved)
        layout.addWidget(self._plot, stretch=1)

    # ------------------------------------------------------------------ datos
    def add_chunk(self, chunk: ProcessedChunk) -> None:
        """Agrega un bloque procesado (las muestras con NaN dejan un hueco en la curva)."""
        n = len(chunk.raw_mv)
        if n == 0:
            return
        t = (chunk.start_index + np.arange(n)) / self._fs
        cap = self._t.size
        if n >= cap:
            t, raw, filt = t[-cap:], chunk.raw_mv[-cap:], chunk.filtered_mv[-cap:]
            n = cap
        else:
            raw, filt = chunk.raw_mv, chunk.filtered_mv
        if self._count + n > cap:
            shift = self._count + n - cap
            for arr in (self._t, self._raw, self._filt):
                arr[:-shift] = arr[shift:]
            self._count -= shift
        self._t[self._count:self._count + n] = t
        self._raw[self._count:self._count + n] = raw
        self._filt[self._count:self._count + n] = filt
        self._count += n
        for b in chunk.beats:
            self._beats.append((b.sample_index / self._fs, b.amplitude_mv))
        self._dirty = True

    def clear(self) -> None:
        for arr in (self._t, self._raw, self._filt):
            arr[:] = np.nan
        self._count = 0
        self._beats.clear()
        self._dirty = True
        self._refresh()

    # ------------------------------------------------------------------ vista
    def set_window_seconds(self, seconds: float) -> None:
        self._window_s = max(1.0, float(seconds))
        self._dirty = True

    def set_follow(self, enabled: bool) -> None:
        if self._follow == enabled:
            return
        self._follow = enabled
        if self._follow_chk.isChecked() != enabled:
            self._follow_chk.setChecked(enabled)
        self.follow_changed.emit(enabled)
        self._dirty = True

    def enable_auto_range(self) -> None:
        self.set_follow(True)
        self._plot.enableAutoRange(axis="y")
        self._dirty = True

    def _on_manual_range(self, *_args) -> None:
        # Si el usuario hace zoom o arrastra, dejamos de seguir la señal
        if not self._setting_range:
            self.set_follow(False)

    def _refresh(self) -> None:
        if not self._dirty:
            return
        self._dirty = False
        t = self._t[:self._count]
        self._raw_curve.setData(t, self._raw[:self._count], connect="finite")
        self._filt_curve.setData(t, self._filt[:self._count], connect="finite")

        if self._count and self._follow:
            t_end = float(np.nanmax(t)) if np.isfinite(t).any() else 0.0
            t_start = max(0.0, t_end - self._window_s)
            if self._beats:
                bt = np.array([b[0] for b in self._beats])
                ba = np.array([b[1] for b in self._beats])
                mask = bt >= t_start
                self._beat_scatter.setData(bt[mask], ba[mask])
            self._setting_range = True
            self._plot.setXRange(t_start, max(t_end, t_start + self._window_s), padding=0)
            self._plot.enableAutoRange(axis="y")
            self._setting_range = False
        elif self._beats:
            self._beat_scatter.setData([b[0] for b in self._beats], [b[1] for b in self._beats])
        else:
            self._beat_scatter.clear()

    def _on_mouse_moved(self, event) -> None:
        pos = event[0]
        if not self._plot.sceneBoundingRect().contains(pos) or self._count == 0:
            return
        x = self._plot.getViewBox().mapSceneToView(pos).x()
        self._vline.setPos(x)
        t = self._t[:self._count]
        idx = int(np.nanargmin(np.abs(t - x))) if np.isfinite(t).any() else None
        if idx is None:
            return
        raw, filt = self._raw[idx], self._filt[idx]
        if np.isnan(raw):
            self._cursor_label.setText(f"Cursor: t = {t[idx]:.3f} s | electrodo desconectado")
        else:
            self._cursor_label.setText(
                f"Cursor: t = {t[idx]:.3f} s | Original = {raw:8.1f} mV | Filtrado = {filt:8.1f} mV")

    # ------------------------------------------------------------------ exportar
    def export_png(self, file_path: Path | str) -> Path:
        path = Path(file_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._refresh()
        exporter = pg.exporters.ImageExporter(self._plot.plotItem)
        exporter.parameters()["width"] = 1600
        exporter.export(str(path))
        return path
