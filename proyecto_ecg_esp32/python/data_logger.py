"""
Almacenamiento de las muestras de ECG en CSV y cálculo de estadísticas.

  - Cada muestra válida se guarda automáticamente en datos/registros_ecg.csv con
    el encabezado exacto:  timestamp,ecg_original,ecg_filtrada   (valores en mV).
  - El timestamp se calcula con el reloj de la PC al iniciar la adquisición más
    n / 250 s por cada muestra, así el tiempo entre muestras es exactamente 4 ms
    aunque los datos lleguen por bloques.
  - Lleva las estadísticas de la sesión (BPM actual, promedio, mínimo, máximo...).
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import numpy as np

from ecg_processing import SAMPLE_RATE_HZ, Beat, ProcessedChunk

CSV_HEADER = ["timestamp", "ecg_original", "ecg_filtrada"]
TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S.%f"


def format_timestamp(dt: datetime) -> str:
    """Fecha y hora con milisegundos: 2026-11-27 10:15:03.124"""
    return dt.strftime(TIMESTAMP_FORMAT)[:-3]


@dataclass
class EcgStatistics:
    """Métricas de la sesión que se muestran en el panel derecho."""

    current_bpm: Optional[float] = None
    average_bpm: Optional[float] = None
    min_bpm: Optional[float] = None
    max_bpm: Optional[float] = None
    last_rr_ms: Optional[float] = None
    beat_count: int = 0
    last_amplitude_mv: Optional[float] = None
    sample_count: int = 0


class EcgDataLogger:
    """Guarda muestras en CSV y lleva las estadísticas de la sesión."""

    def __init__(self, csv_path: Path | str, fs: float = SAMPLE_RATE_HZ) -> None:
        self._csv_path = Path(csv_path)
        self._fs = float(fs)
        self._session_start: Optional[datetime] = None
        self._session_rows: list[tuple[str, float, float]] = []
        self._beat_rows: list[tuple[str, Optional[float], Optional[float]]] = []
        self._stats = EcgStatistics()
        self._file = None
        self._writer = None
        self._ensure_csv_ready()

    # ---------------------------------------------------------------- propiedades
    @property
    def csv_path(self) -> Path:
        return self._csv_path

    @property
    def statistics(self) -> EcgStatistics:
        return self._stats

    @property
    def session_row_count(self) -> int:
        return len(self._session_rows)

    # ---------------------------------------------------------------- archivo
    def _ensure_csv_ready(self) -> None:
        """Crea la carpeta y el archivo con encabezado si no existen."""
        self._csv_path.parent.mkdir(parents=True, exist_ok=True)
        new_file = not self._csv_path.exists() or self._csv_path.stat().st_size == 0
        self._file = self._csv_path.open("a", newline="", encoding="utf-8")
        self._writer = csv.writer(self._file)
        if new_file:
            self._writer.writerow(CSV_HEADER)
            self._file.flush()

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None

    # ---------------------------------------------------------------- sesión
    def start_session(self, start: Optional[datetime] = None) -> None:
        """Marca el instante de la muestra 0 de una nueva adquisición."""
        self._session_start = start or datetime.now()

    def timestamp_for(self, sample_index: int) -> datetime:
        """Fecha y hora de una muestra según su índice."""
        if self._session_start is None:
            self.start_session()
        assert self._session_start is not None
        return self._session_start + timedelta(seconds=sample_index / self._fs)

    def log_chunk(
        self, chunk: ProcessedChunk, average_bpm: Optional[float]
    ) -> tuple[list[tuple[str, float, float]], list[tuple[str, Optional[float], Optional[float]]]]:
        """
        Escribe en el CSV las muestras válidas del bloque y actualiza estadísticas.
        Regresa (filas_de_muestras, filas_de_latidos) para enviarlas a la BD.
        """
        rows: list[tuple[str, float, float]] = []
        valid = ~np.isnan(chunk.raw_mv)
        for k in np.flatnonzero(valid):
            ts = format_timestamp(self.timestamp_for(chunk.start_index + int(k)))
            # "+ 0.0" convierte -0.0 en 0.0 para que el CSV se vea limpio
            rows.append((ts, round(float(chunk.raw_mv[k]), 2) + 0.0,
                         round(float(chunk.filtered_mv[k]), 2) + 0.0))

        if rows and self._writer is not None:
            self._writer.writerows(rows)
            self._file.flush()
        self._session_rows.extend(rows)

        beat_rows = [self._register_beat(b) for b in chunk.beats]
        self._stats.average_bpm = average_bpm
        self._stats.sample_count += len(rows)
        return rows, beat_rows

    def _register_beat(self, beat: Beat) -> tuple[str, Optional[float], Optional[float]]:
        s = self._stats
        s.beat_count += 1
        s.last_amplitude_mv = beat.amplitude_mv
        if beat.bpm is not None:
            s.current_bpm = beat.bpm
            s.last_rr_ms = beat.rr_ms
            s.min_bpm = beat.bpm if s.min_bpm is None else min(s.min_bpm, beat.bpm)
            s.max_bpm = beat.bpm if s.max_bpm is None else max(s.max_bpm, beat.bpm)
        row = (format_timestamp(self.timestamp_for(beat.sample_index)),
               None if beat.rr_ms is None else round(beat.rr_ms, 1),
               None if beat.bpm is None else round(beat.bpm, 1))
        self._beat_rows.append(row)
        return row

    def clear_session(self, keep_start: bool = False) -> None:
        """Borra los datos en memoria y las estadísticas (el CSV histórico se conserva)."""
        self._session_rows.clear()
        self._beat_rows.clear()
        self._stats = EcgStatistics()
        if not keep_start:
            self._session_start = None

    # ---------------------------------------------------------------- exportación
    def export_csv(self, destination: Path | str) -> Path:
        """Exporta las muestras de la sesión actual a otro CSV."""
        dest = Path(destination)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(CSV_HEADER)
            w.writerows(self._session_rows)
        return dest

    def export_beats_csv(self, destination: Path | str) -> Path:
        """Exporta los latidos detectados (timestamp, intervalo RR, BPM)."""
        dest = Path(destination)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["timestamp", "intervalo_rr_ms", "bpm"])
            w.writerows(self._beat_rows)
        return dest
