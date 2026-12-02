"""
Simulador de ECG para pruebas y demostraciones sin hardware.

Genera una señal parecida a la salida del módulo AD8232:
  - Cada latido se forma sumando 5 ondas gaussianas (P, Q, R, S y T).
  - Frecuencia cardiaca configurable, con una pequeña variabilidad natural.
  - Ruido blanco configurable (mV).
  - Interferencia de la red eléctrica (60 Hz) configurable.
  - Deriva de la línea base (simula la respiración) configurable.
  - Opción para simular electrodos sueltos.

SimulatedSensorManager expone las MISMAS señales y métodos que SerialManager,
así la interfaz puede usar cualquiera de las dos fuentes sin cambiar su lógica.

IMPORTANTE: el simulador es una función adicional; la adquisición real con el
ESP32 + AD8232 funciona de forma independiente en serial_manager.py.
"""

from __future__ import annotations

import math
import random
import time
from typing import Optional

from PyQt6.QtCore import QObject, QThread, pyqtSignal

from ecg_processing import SAMPLE_RATE_HZ, mv_to_adc

# Valores por defecto (mV en la salida del AD8232)
DEFAULT_HEART_RATE_BPM = 72.0
DEFAULT_NOISE_MV = 15.0
DEFAULT_MAINS_MV = 60.0
DEFAULT_MAINS_HZ = 60.0
DEFAULT_BASELINE_MV = 120.0

# Morfología de un latido: (amplitud mV, centro en fracción del ciclo, ancho en s)
_WAVES = (
    (110.0, 0.16, 0.025),    # P
    (-130.0, 0.255, 0.010),  # Q
    (950.0, 0.275, 0.011),   # R
    (-260.0, 0.297, 0.012),  # S
    (260.0, 0.52, 0.045),    # T
)


class SyntheticEcgGenerator:
    """Modelo matemático de la señal simulada (independiente de Qt)."""

    def __init__(
        self,
        heart_rate_bpm: float = DEFAULT_HEART_RATE_BPM,
        noise_mv: float = DEFAULT_NOISE_MV,
        mains_mv: float = DEFAULT_MAINS_MV,
        baseline_mv: float = DEFAULT_BASELINE_MV,
        mains_hz: float = DEFAULT_MAINS_HZ,
        seed: Optional[int] = None,
    ) -> None:
        self.heart_rate_bpm = heart_rate_bpm
        self.noise_mv = noise_mv
        self.mains_mv = mains_mv
        self.baseline_mv = baseline_mv
        self.mains_hz = mains_hz
        self.leads_off = False
        self._rng = random.Random(seed)
        self._beat_start = 0.0
        self._beat_period = 60.0 / heart_rate_bpm

    def clean_sample(self, t: float) -> float:
        """ECG ideal (sin ruido) en el instante t, en mV."""
        while t - self._beat_start >= self._beat_period:
            self._beat_start += self._beat_period
            # Variabilidad de la frecuencia cardiaca (±3 %)
            base = 60.0 / max(self.heart_rate_bpm, 20.0)
            self._beat_period = base * (1.0 + self._rng.uniform(-0.03, 0.03))

        phase_s = t - self._beat_start
        # Las ondas se escalan un poco con la frecuencia (latidos rápidos = ondas más juntas)
        scale = min(1.0, self._beat_period / 0.83)
        value = 0.0
        for amp, center_frac, width in _WAVES:
            center = center_frac * 0.83 * scale
            w = width * (scale if center_frac > 0.4 else 1.0)
            value += amp * math.exp(-((phase_s - center) ** 2) / (2 * w * w))
        return value

    def sample(self, t: float) -> Optional[int]:
        """Lectura simulada del ADC (0-4095), o None si los electrodos están sueltos."""
        if self.leads_off:
            return None
        mv = self.clean_sample(t)
        mv += self.baseline_mv * math.sin(2 * math.pi * 0.25 * t)  # respiración ~15/min
        mv += self.mains_mv * math.sin(2 * math.pi * self.mains_hz * t)
        if self.noise_mv > 0:
            mv += self._rng.gauss(0.0, self.noise_mv)
        return mv_to_adc(mv)


class _SimulatorThread(QThread):
    """Genera bloques de muestras a 250 Hz reales sin bloquear la GUI."""

    samples_received = pyqtSignal(list)
    leads_off_changed = pyqtSignal(bool)

    CHUNK_PERIOD_S = 0.04  # un bloque cada 40 ms (10 muestras)

    def __init__(self, generator: SyntheticEcgGenerator, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._gen = generator
        self._running = True
        self._acquiring = False
        self._fs = SAMPLE_RATE_HZ

    def set_acquiring(self, enabled: bool) -> None:
        self._acquiring = enabled

    def is_acquiring(self) -> bool:
        return self._acquiring

    def stop(self) -> None:
        self._running = False

    def run(self) -> None:
        t0 = time.monotonic()
        produced = 0          # muestras generadas desde que inició el hilo
        last_leads_off: Optional[bool] = None
        while self._running:
            due = int((time.monotonic() - t0) * self._fs)  # muestras que "ya deberían" existir
            if due > produced:
                chunk = [self._gen.sample(n / self._fs) for n in range(produced, due)]
                produced = due
                if self._acquiring:
                    leads_off = chunk[-1] is None
                    if leads_off != last_leads_off:
                        self.leads_off_changed.emit(leads_off)
                        last_leads_off = leads_off
                    self.samples_received.emit(chunk)
            time.sleep(self.CHUNK_PERIOD_S)


class SimulatedSensorManager(QObject):
    """Fuente de datos simulada con la misma interfaz pública que SerialManager."""

    ports_updated = pyqtSignal(list)
    connected_changed = pyqtSignal(bool, str)
    acquisition_changed = pyqtSignal(bool)
    samples_received = pyqtSignal(list)
    leads_off_changed = pyqtSignal(bool)
    validation_warning = pyqtSignal(str)
    error_occurred = pyqtSignal(str)
    unexpected_disconnect = pyqtSignal(str)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.generator = SyntheticEcgGenerator()
        self._thread: Optional[_SimulatorThread] = None

    @property
    def is_connected(self) -> bool:
        return self._thread is not None

    @property
    def is_acquiring(self) -> bool:
        return self._thread is not None and self._thread.is_acquiring()

    # Parámetros ajustables en vivo
    def set_heart_rate(self, bpm: float) -> None:
        self.generator.heart_rate_bpm = max(20.0, float(bpm))

    def set_noise(self, mv: float) -> None:
        self.generator.noise_mv = max(0.0, float(mv))

    def set_mains(self, mv: float) -> None:
        self.generator.mains_mv = max(0.0, float(mv))

    def set_mains_frequency(self, hz: float) -> None:
        self.generator.mains_hz = float(hz)

    def set_baseline(self, mv: float) -> None:
        self.generator.baseline_mv = max(0.0, float(mv))

    def set_leads_off(self, enabled: bool) -> None:
        self.generator.leads_off = bool(enabled)

    # API compatible con SerialManager
    def refresh_ports(self) -> list:
        return []

    def connect_device(self, port: str = "SIMULADOR", baudrate: int = 0) -> bool:
        self.disconnect_device(emit_signal=False)
        thread = _SimulatorThread(self.generator, self)
        thread.samples_received.connect(self.samples_received.emit)
        thread.leads_off_changed.connect(self.leads_off_changed.emit)
        thread.start()
        self._thread = thread
        self.connected_changed.emit(True, f"Simulador ECG @ {SAMPLE_RATE_HZ} Hz")
        return True

    def disconnect_device(self, emit_signal: bool = True) -> None:
        if self._thread is not None:
            self._thread.set_acquiring(False)
            self._thread.stop()
            self._thread.wait(1500)
            self._thread.deleteLater()
            self._thread = None
        self.acquisition_changed.emit(False)
        if emit_signal:
            self.connected_changed.emit(False, "")

    def start_acquisition(self) -> bool:
        if self._thread is None:
            self.error_occurred.emit("No se puede iniciar: el simulador no está activo.")
            return False
        self._thread.set_acquiring(True)
        self.acquisition_changed.emit(True)
        return True

    def stop_acquisition(self) -> None:
        if self._thread is not None:
            self._thread.set_acquiring(False)
        self.acquisition_changed.emit(False)


if __name__ == "__main__":
    gen = SyntheticEcgGenerator(seed=1, noise_mv=0, mains_mv=0, baseline_mv=0)
    for n in range(0, 250, 10):
        print(f"t={n / 250:.2f}s  adc={gen.sample(n / 250)}")
