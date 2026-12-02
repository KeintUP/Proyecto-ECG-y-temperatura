"""
Módulo de visualización en tiempo real mediante PyQtGraph.

Muestra simultáneamente la temperatura original recibida del ESP32 (curva azul)
y la temperatura suavizada mediante el Filtro de Kalman (curva roja), con soporte
para zoom, desplazamiento (pan), escalado automático, cursor interactivo de
inspección de valores y exportación de la gráfica a PNG.
"""

from __future__ import annotations

import time
from collections import deque
from pathlib import Path
from typing import Optional

import numpy as np
import pyqtgraph as pg
import pyqtgraph.exporters
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget


MAX_VISIBLE_POINTS = 600


class TemperaturePlotWidget(QWidget):
    """
    Widget interactivo de PyQtGraph para graficar temperatura vs. tiempo en modo oscuro.
    """

    def __init__(
        self,
        max_points: int = MAX_VISIBLE_POINTS,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._max_points = max_points
        self._start_time: Optional[float] = None

        self._time_buffer: deque[float] = deque(maxlen=max_points)
        self._raw_buffer: deque[float] = deque(maxlen=max_points)
        self._kalman_buffer: deque[float] = deque(maxlen=max_points)

        self._setup_ui()

    def _setup_ui(self) -> None:
        """Construye la barra de herramientas de la gráfica y el lienzo PyQtGraph."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        # Barra superior con lectura del cursor y botón de autoescalado
        header_bar = QHBoxLayout()
        header_bar.setSpacing(10)

        self._cursor_label = QLabel(
            "Cursor: pasa el puntero sobre la gráfica para inspeccionar valores"
        )
        self._cursor_label.setObjectName("cursorReadout")
        self._cursor_label.setStyleSheet(
            "color: #CBD5E1; font-family: 'Consolas', monospace; font-size: 12px;"
        )

        self._auto_range_btn = QPushButton("Auto-escalar ejes")
        self._auto_range_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._auto_range_btn.clicked.connect(self.enable_auto_range)

        header_bar.addWidget(self._cursor_label, stretch=1)
        header_bar.addWidget(self._auto_range_btn)
        layout.addLayout(header_bar)

        # Configuración global oscura de PyQtGraph
        pg.setConfigOptions(antialias=True)

        self._plot_widget = pg.PlotWidget()
        self._plot_widget.setBackground("#0B1120")
        self._plot_widget.setTitle(
            "Medición de Temperatura en Tiempo Real",
            color="#F8FAFC",
            size="12pt",
        )

        # Etiquetas con unidades solicitadas
        label_style = {"color": "#CBD5E1", "font-size": "11pt"}
        self._plot_widget.setLabel("bottom", "Tiempo", units="s", **label_style)
        self._plot_widget.setLabel("left", "Temperatura", units="°C", **label_style)

        # Cuadrícula sutil y leyenda
        self._plot_widget.showGrid(x=True, y=True, alpha=0.22)
        self._legend = self._plot_widget.addLegend(offset=(12, 12))
        self._legend.setBrush(pg.mkBrush(15, 23, 42, 210))
        self._legend.setPen(pg.mkPen("#334155"))

        # Estilizar ejes
        for axis_name in ("bottom", "left"):
            axis = self._plot_widget.getAxis(axis_name)
            axis.setPen(pg.mkPen("#475569"))
            axis.setTextPen(pg.mkPen("#94A3B8"))
            axis.enableAutoSIPrefix(False)  # evita prefijos raros como "m°C" o "k°C"

        # Curva azul: temperatura original recibida del ESP32
        self._raw_curve = self._plot_widget.plot(
            [],
            [],
            name="Temperatura original (potenciómetro)",
            pen=pg.mkPen(color="#38BDF8", width=2.0),
            symbol="o",
            symbolSize=4,
            symbolBrush=pg.mkBrush("#38BDF8"),
            symbolPen=None,
        )

        # Curva roja: temperatura estimada y suavizada mediante Filtro de Kalman
        self._kalman_curve = self._plot_widget.plot(
            [],
            [],
            name="Temperatura filtrada (Kalman)",
            pen=pg.mkPen(color="#EF4444", width=2.8),
        )

        # Habilitar interacción completa (zoom con rueda / pan con arrastre) y autoescalado
        plot_item = self._plot_widget.getPlotItem()
        view_box = plot_item.getViewBox()
        view_box.setMouseEnabled(x=True, y=True)
        view_box.enableAutoRange(axis=pg.ViewBox.XYAxes, enable=True)

        # Cursor de inspección de valores (líneas guía + evento de movimiento)
        cursor_pen = pg.mkPen(color="#94A3B8", width=1.0, style=Qt.PenStyle.DashLine)
        self._v_line = pg.InfiniteLine(angle=90, movable=False, pen=cursor_pen)
        self._h_line = pg.InfiniteLine(angle=0, movable=False, pen=cursor_pen)
        self._v_line.hide()
        self._h_line.hide()
        self._plot_widget.addItem(self._v_line, ignoreBounds=True)
        self._plot_widget.addItem(self._h_line, ignoreBounds=True)

        self._mouse_proxy = pg.SignalProxy(
            self._plot_widget.scene().sigMouseMoved,
            rateLimit=60,
            slot=self._on_mouse_moved,
        )

        layout.addWidget(self._plot_widget, stretch=1)

    def add_sample(self, raw_c: float, kalman_c: float) -> float:
        """
        Agrega una nueva pareja de mediciones y actualiza ambas curvas en tiempo real.

        Returns:
            Tiempo relativo en segundos correspondiente a la muestra añadida.
        """
        now = time.perf_counter()
        if self._start_time is None:
            self._start_time = now
        elapsed_s = now - self._start_time

        self._time_buffer.append(elapsed_s)
        self._raw_buffer.append(raw_c)
        self._kalman_buffer.append(kalman_c)

        t_arr = np.fromiter(self._time_buffer, dtype=float)
        raw_arr = np.fromiter(self._raw_buffer, dtype=float)
        kalman_arr = np.fromiter(self._kalman_buffer, dtype=float)

        self._raw_curve.setData(t_arr, raw_arr)
        self._kalman_curve.setData(t_arr, kalman_arr)
        return elapsed_s

    def enable_auto_range(self) -> None:
        """Reactiva el escalado automático en los ejes X e Y."""
        view_box = self._plot_widget.getPlotItem().getViewBox()
        view_box.enableAutoRange(axis=pg.ViewBox.XYAxes, enable=True)
        view_box.autoRange()

    def clear_plot(self) -> None:
        """Limpia todas las muestras graficadas y reinicia el origen temporal."""
        self._start_time = None
        self._time_buffer.clear()
        self._raw_buffer.clear()
        self._kalman_buffer.clear()
        self._raw_curve.setData([], [])
        self._kalman_curve.setData([], [])
        self._v_line.hide()
        self._h_line.hide()
        self._cursor_label.setText(
            "Cursor: pasa el puntero sobre la gráfica para inspeccionar valores"
        )
        self.enable_auto_range()

    def export_png(self, file_path: Path | str) -> Path:
        """Exporta la gráfica actual a una imagen PNG de alta resolución."""
        dest = Path(file_path)
        dest.parent.mkdir(parents=True, exist_ok=True)

        # Ocultar temporalmente el cursor de inspección para obtener una imagen limpia
        was_visible = self._v_line.isVisible()
        self._v_line.hide()
        self._h_line.hide()
        try:
            exporter = pg.exporters.ImageExporter(self._plot_widget.getPlotItem())
            exporter.parameters()["width"] = 1600
            exporter.export(str(dest))
        except Exception:
            pixmap = self._plot_widget.grab()
            pixmap.save(str(dest), "PNG")
        finally:
            if was_visible:
                self._v_line.show()
                self._h_line.show()

        return dest

    def _on_mouse_moved(self, event) -> None:
        """Actualiza el cursor de inspección y muestra los valores del punto más cercano."""
        pos = event[0]
        plot_item = self._plot_widget.getPlotItem()
        if not self._plot_widget.sceneBoundingRect().contains(pos):
            self._v_line.hide()
            self._h_line.hide()
            return

        mouse_point = plot_item.getViewBox().mapSceneToView(pos)
        x_val = mouse_point.x()
        y_val = mouse_point.y()

        self._v_line.setPos(x_val)
        self._h_line.setPos(y_val)
        self._v_line.show()
        self._h_line.show()

        if not self._time_buffer:
            self._cursor_label.setText(
                f"Cursor: t = {x_val:.2f} s | y = {y_val:.2f} °C"
            )
            return

        # Buscar la muestra temporal más cercana a la posición del puntero
        t_arr = np.fromiter(self._time_buffer, dtype=float)
        idx = int(np.argmin(np.abs(t_arr - x_val)))
        nearest_t = self._time_buffer[idx]
        nearest_raw = self._raw_buffer[idx]
        nearest_kalman = self._kalman_buffer[idx]

        self._cursor_label.setText(
            f"Inspección -> t: {nearest_t:.2f} s | "
            f"Original: {nearest_raw:.2f} °C | "
            f"Kalman: {nearest_kalman:.2f} °C"
        )
