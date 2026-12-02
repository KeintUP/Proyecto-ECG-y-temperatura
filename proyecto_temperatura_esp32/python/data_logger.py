"""
Módulo de almacenamiento y exportación de mediciones de temperatura.

Registra automáticamente cada lectura original y filtrada por Kalman en un
archivo CSV con el encabezado requerido (`timestamp,temperatura_original,temperatura_kalman`),
calcula estadísticas acumuladas de la sesión y permite exportar los datos
adquiridos a otros archivos CSV.
"""

from __future__ import annotations

import csv
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional


CSV_HEADER = ["timestamp", "temperatura_original", "temperatura_kalman"]


@dataclass(frozen=True)
class TemperatureRecord:
    """Representa una medición individual almacenada en la sesión."""

    timestamp: str
    raw_temperature_c: float
    kalman_temperature_c: float


@dataclass(frozen=True)
class TemperatureStatistics:
    """Resumen estadístico en tiempo real de las mediciones adquiridas."""

    count: int = 0
    current_raw_c: Optional[float] = None
    current_kalman_c: Optional[float] = None
    min_c: Optional[float] = None
    max_c: Optional[float] = None
    average_c: Optional[float] = None


class SessionStatisticsTracker:
    """Calcula estadísticas incrementales en O(1) por muestra."""

    def __init__(self) -> None:
        self._count: int = 0
        self._sum_raw: float = 0.0
        self._min_raw: Optional[float] = None
        self._max_raw: Optional[float] = None
        self._current_raw: Optional[float] = None
        self._current_kalman: Optional[float] = None

    def update(self, raw_c: float, kalman_c: float) -> TemperatureStatistics:
        """Actualiza métricas con la nueva muestra y devuelve el resumen actual."""
        self._count += 1
        self._sum_raw += raw_c
        self._current_raw = raw_c
        self._current_kalman = kalman_c

        if self._min_raw is None or raw_c < self._min_raw:
            self._min_raw = raw_c
        if self._max_raw is None or raw_c > self._max_raw:
            self._max_raw = raw_c

        return self.snapshot()

    def snapshot(self) -> TemperatureStatistics:
        """Devuelve una instantánea inmutable de las estadísticas actuales."""
        avg = (self._sum_raw / self._count) if self._count > 0 else None
        return TemperatureStatistics(
            count=self._count,
            current_raw_c=self._current_raw,
            current_kalman_c=self._current_kalman,
            min_c=self._min_raw,
            max_c=self._max_raw,
            average_c=avg,
        )

    def reset(self) -> None:
        """Reinicia todos los acumuladores estadísticos."""
        self._count = 0
        self._sum_raw = 0.0
        self._min_raw = None
        self._max_raw = None
        self._current_raw = None
        self._current_kalman = None


class DataLogger:
    """
    Gestiona el almacenamiento automático en CSV y la exportación de mediciones.

    Cada medición recibida se guarda de forma inmediata en `datos/temperaturas.csv`
    (o la ruta configurada) con descarga de búfer (`flush`) para evitar pérdida
    de información ante desconexiones inesperadas.
    """

    def __init__(self, csv_path: Path | str) -> None:
        self._csv_path = Path(csv_path)
        self._records: list[TemperatureRecord] = []
        self._stats = SessionStatisticsTracker()
        self._file_handle = None
        self._writer = None
        self._ensure_csv_ready()

    @property
    def csv_path(self) -> Path:
        """Ruta del archivo CSV activo de registro continuo."""
        return self._csv_path

    @property
    def record_count(self) -> int:
        """Cantidad de registros capturados en la sesión actual."""
        return len(self._records)

    @property
    def statistics(self) -> TemperatureStatistics:
        """Estadísticas actuales de la sesión."""
        return self._stats.snapshot()

    def _ensure_csv_ready(self) -> None:
        """Crea el directorio destino y escribe el encabezado exacto si falta."""
        self._csv_path.parent.mkdir(parents=True, exist_ok=True)
        needs_header = (
            not self._csv_path.exists() or self._csv_path.stat().st_size == 0
        )

        self._file_handle = self._csv_path.open(
            mode="a",
            newline="",
            encoding="utf-8",
        )
        self._writer = csv.writer(self._file_handle)
        if needs_header:
            self._writer.writerow(CSV_HEADER)
            self._file_handle.flush()

    def log_measurement(
        self,
        raw_temperature_c: float,
        kalman_temperature_c: float,
        timestamp: Optional[datetime] = None,
    ) -> tuple[TemperatureRecord, TemperatureStatistics]:
        """
        Registra una medición cruda y filtrada en memoria y en el archivo CSV.

        Returns:
            Tupla (registro_creado, estadisticas_actualizadas).
        """
        if self._file_handle is None or self._file_handle.closed:
            self._ensure_csv_ready()

        ts = (timestamp or datetime.now()).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        record = TemperatureRecord(
            timestamp=ts,
            raw_temperature_c=float(raw_temperature_c),
            kalman_temperature_c=float(kalman_temperature_c),
        )
        self._records.append(record)

        assert self._writer is not None and self._file_handle is not None
        self._writer.writerow([
            record.timestamp,
            f"{record.raw_temperature_c:.2f}",
            f"{record.kalman_temperature_c:.4f}",
        ])
        self._file_handle.flush()

        updated_stats = self._stats.update(
            record.raw_temperature_c,
            record.kalman_temperature_c,
        )
        return record, updated_stats

    def clear_session(self, reset_file: bool = False) -> None:
        """
        Limpia las métricas y registros de la sesión actual en memoria.

        Args:
            reset_file: Si es True, reinicia también el archivo CSV dejando solo el encabezado.
        """
        self._records.clear()
        self._stats.reset()

        if reset_file:
            self.close()
            self._csv_path.parent.mkdir(parents=True, exist_ok=True)
            with self._csv_path.open(mode="w", newline="", encoding="utf-8") as fh:
                csv.writer(fh).writerow(CSV_HEADER)
            self._ensure_csv_ready()

    def export_csv(self, destination_path: Path | str, session_only: bool = True) -> Path:
        """
        Exporta los datos adquiridos a una ruta CSV elegida por el usuario.

        Args:
            destination_path: Ruta del archivo CSV de salida.
            session_only: Si es True exporta solo los registros de la sesión actual;
                          si es False copia el historial completo almacenado.
        """
        dest = Path(destination_path)
        dest.parent.mkdir(parents=True, exist_ok=True)

        if not session_only and self._csv_path.exists():
            if self._file_handle and not self._file_handle.closed:
                self._file_handle.flush()
            if dest.resolve() != self._csv_path.resolve():
                shutil.copy2(self._csv_path, dest)
            return dest

        with dest.open(mode="w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(CSV_HEADER)
            for rec in self._records:
                writer.writerow([
                    rec.timestamp,
                    f"{rec.raw_temperature_c:.2f}",
                    f"{rec.kalman_temperature_c:.4f}",
                ])
        return dest

    def close(self) -> None:
        """Cierra de manera segura el archivo CSV abierto."""
        if self._file_handle is not None and not self._file_handle.closed:
            try:
                self._file_handle.flush()
                self._file_handle.close()
            finally:
                self._file_handle = None
                self._writer = None
