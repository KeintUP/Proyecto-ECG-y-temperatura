"""
Procesamiento digital de la señal de ECG en tiempo real.

Cadena de procesamiento (por cada bloque de muestras recibido):

    ADC (0-4095) ──► mV ──► Notch 60 Hz ──► Pasa-banda 0.5-40 Hz ──► Kalman ──► señal filtrada
                                                     │
                                                     └──► Detector de picos R ──► BPM / intervalo RR

Clases:
  - DigitalFilterChain: filtros IIR (notch + pasa-banda Butterworth) con estado,
    para filtrar bloque a bloque sin discontinuidades.
  - RPeakDetector: detector de complejos QRS en línea, basado en el algoritmo de
    Pan-Tompkins simplificado (derivada, cuadrado, integración en ventana móvil y
    umbral adaptativo).
  - EcgProcessor: une todo y maneja los huecos cuando un electrodo se suelta.

Nota: este software es una herramienta académica, NO un dispositivo médico.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Optional, Sequence

import numpy as np
from scipy import signal

from kalman_filter import KalmanFilter1D

# ---------------------------------------------------------------------------
# Constantes del sistema de adquisición
# ---------------------------------------------------------------------------
SAMPLE_RATE_HZ = 250          # Debe coincidir con el firmware del ESP32
ADC_MAX = 4095                # ADC de 12 bits del ESP32
ADC_VREF_MV = 3300.0          # Rango de entrada del ADC (atenuación 11 dB)
ADC_MIDPOINT_MV = ADC_VREF_MV / 2  # El AD8232 centra su salida en ~1.65 V

DEFAULT_NOTCH_HZ = 60         # Frecuencia de la red eléctrica en México
DEFAULT_BAND_LOW_HZ = 0.5     # Elimina la deriva de la línea base (respiración, movimiento)
DEFAULT_BAND_HIGH_HZ = 40.0   # Elimina ruido muscular y de alta frecuencia

# Límites fisiológicos usados por el detector
MIN_RR_S = 60.0 / 240.0       # 240 BPM
MAX_RR_S = 60.0 / 30.0        # 30 BPM


def adc_to_mv(adc_value: float) -> float:
    """Convierte la lectura del ADC a mV centrados en 0 (salida del AD8232)."""
    return float(adc_value) * ADC_VREF_MV / ADC_MAX - ADC_MIDPOINT_MV


def mv_to_adc(mv: float) -> int:
    """Conversión inversa (la usa el simulador)."""
    adc = round((mv + ADC_MIDPOINT_MV) * ADC_MAX / ADC_VREF_MV)
    return int(min(max(adc, 0), ADC_MAX))


# ---------------------------------------------------------------------------
# Filtros digitales
# ---------------------------------------------------------------------------
class DigitalFilterChain:
    """
    Notch (rechaza banda) + pasa-banda Butterworth, implementados como secciones
    de segundo orden (SOS). Conserva el estado interno entre bloques, por lo que
    filtrar en pedazos da el mismo resultado que filtrar la señal completa.
    """

    NOTCH_QUALITY = 30.0     # Q del notch: ancho de banda = f0 / Q (2 Hz a 60 Hz)
    BANDPASS_ORDER = 2       # Orden por cada borde (respuesta total de 4.º orden)

    def __init__(
        self,
        fs: float = SAMPLE_RATE_HZ,
        notch_hz: Optional[float] = DEFAULT_NOTCH_HZ,
        bandpass_enabled: bool = True,
        low_hz: float = DEFAULT_BAND_LOW_HZ,
        high_hz: float = DEFAULT_BAND_HIGH_HZ,
    ) -> None:
        self.fs = float(fs)
        self.notch_hz = notch_hz
        self.bandpass_enabled = bandpass_enabled
        self.low_hz = low_hz
        self.high_hz = high_hz
        self._sos: Optional[np.ndarray] = None
        self._zi: Optional[np.ndarray] = None
        self._last_input = 0.0
        self._design()

    def _design(self) -> None:
        """Calcula los coeficientes de los filtros activos."""
        sections = []
        if self.notch_hz:
            b, a = signal.iirnotch(self.notch_hz, self.NOTCH_QUALITY, fs=self.fs)
            sections.append(signal.tf2sos(b, a))
        if self.bandpass_enabled:
            high = min(self.high_hz, self.fs / 2 * 0.95)
            sections.append(
                signal.butter(self.BANDPASS_ORDER, [self.low_hz, high],
                              btype="bandpass", fs=self.fs, output="sos"))
        self._sos = np.vstack(sections) if sections else None
        self._zi = None  # se inicializa con la siguiente muestra

    def configure(
        self,
        notch_hz: Optional[float],
        bandpass_enabled: bool,
        low_hz: float,
        high_hz: float,
    ) -> None:
        """Cambia la configuración en vivo (rediseña los filtros)."""
        if low_hz >= high_hz:
            raise ValueError("La frecuencia de corte baja debe ser menor que la alta.")
        self.notch_hz = notch_hz
        self.bandpass_enabled = bandpass_enabled
        self.low_hz = low_hz
        self.high_hz = high_hz
        self._design()

    def reset(self) -> None:
        """Olvida el estado interno (por ejemplo, tras reconectar un electrodo)."""
        self._zi = None

    def process(self, x: np.ndarray) -> np.ndarray:
        """Filtra un bloque de muestras (en mV)."""
        if x.size == 0:
            return x.copy()
        if self._sos is None:
            self._last_input = float(x[-1])
            return x.copy()
        if self._zi is None:
            # Arrancar en "estado estable" con la primera muestra (sin transitorio enorme)
            self._zi = signal.sosfilt_zi(self._sos) * x[0]
        y, self._zi = signal.sosfilt(self._sos, x, zi=self._zi)
        self._last_input = float(x[-1])
        return y


# ---------------------------------------------------------------------------
# Detector de picos R
# ---------------------------------------------------------------------------
@dataclass
class Beat:
    """Un latido detectado (pico R)."""

    sample_index: int              # índice absoluto de la muestra del pico R
    amplitude_mv: float            # amplitud de la señal filtrada en el pico
    rr_ms: Optional[float] = None  # intervalo desde el latido anterior
    bpm: Optional[float] = None    # frecuencia instantánea (60 / RR)


class RPeakDetector:
    """
    Detector de QRS en línea (Pan-Tompkins simplificado):
      1. Derivada: resalta las pendientes pronunciadas del QRS.
      2. Cuadrado: todo positivo y enfatiza las pendientes grandes.
      3. Integración en ventana móvil de 150 ms: una "joroba" por cada QRS.
      4. Umbral adaptativo con periodo refractario de 250 ms.
      5. El pico R es el máximo |señal| cerca de la joroba detectada.
    """

    INTEGRATION_WINDOW_S = 0.150
    LEARNING_TIME_S = 2.0
    THRESHOLD_FACTOR = 0.35
    SEARCH_BACK_S = 0.20
    RR_AVERAGE_BEATS = 8

    def __init__(self, fs: float = SAMPLE_RATE_HZ) -> None:
        self.fs = float(fs)
        self._win = max(1, int(self.INTEGRATION_WINDOW_S * self.fs))
        self._refractory = int(MIN_RR_S * self.fs)
        self._learning_samples = int(self.LEARNING_TIME_S * self.fs)
        self._recent: deque[tuple[int, float]] = deque(maxlen=int(0.5 * self.fs))
        self._rr_history: deque[float] = deque(maxlen=self.RR_AVERAGE_BEATS)
        self.reset()

    def reset(self, keep_threshold: bool = False) -> None:
        """
        Reinicia el detector. Con keep_threshold=True (tras un electrodo suelto)
        conserva el umbral aprendido para no esperar otros 2 s de aprendizaje.
        """
        learned = keep_threshold and getattr(self, "_spk", 0.0) > 0
        self._prev: Optional[float] = None
        self._sq_window: deque[float] = deque(maxlen=self._win)
        self._sq_sum = 0.0
        # Si se conserva el umbral, solo se "llena" la ventana de integración
        self._seen = self._learning_samples if learned else 0
        self._learn_max = 0.0
        if not learned:
            self._spk = 0.0        # nivel típico de la joroba de un QRS
        self._in_peak = False
        self._run_max = 0.0
        self._run_max_idx = 0
        self._last_r: Optional[int] = None
        self._last_decay = 0
        self._recent.clear()

    def clear_history(self) -> None:
        """Reinicio completo, incluido el promedio de BPM."""
        self.reset()
        self._rr_history.clear()

    @property
    def average_bpm(self) -> Optional[float]:
        """BPM promedio de los últimos latidos válidos."""
        if not self._rr_history:
            return None
        return 60.0 / (sum(self._rr_history) / len(self._rr_history))

    def _threshold(self) -> float:
        return self.THRESHOLD_FACTOR * self._spk

    def process_sample(self, index: int, x: float) -> Optional[Beat]:
        """Procesa una muestra filtrada; regresa un Beat si se confirmó un latido."""
        self._recent.append((index, x))

        # 1-3. Derivada, cuadrado e integración en ventana móvil (suma corrida)
        d = 0.0 if self._prev is None else x - self._prev
        self._prev = x
        sq = d * d
        if len(self._sq_window) == self._win:
            self._sq_sum -= self._sq_window[0]
        self._sq_window.append(sq)
        self._sq_sum += sq
        integ = self._sq_sum / self._win
        self._seen += 1

        # Fase de aprendizaje: estimar el tamaño típico de un QRS
        if self._seen <= self._learning_samples:
            self._learn_max = max(self._learn_max, integ)
            if self._seen == self._learning_samples:
                self._spk = 0.6 * self._learn_max
            return None

        beat: Optional[Beat] = None
        thr = self._threshold()

        if self._in_peak:
            if integ > self._run_max:
                self._run_max, self._run_max_idx = integ, index
            if integ < 0.5 * thr:  # histéresis: la joroba terminó
                self._in_peak = False
                beat = self._confirm_peak()
        elif integ > thr and (self._last_r is None or index - self._last_r > self._refractory):
            self._in_peak = True
            self._run_max, self._run_max_idx = integ, index

        # Si no hay latidos en 2 s (señal más pequeña), bajar el umbral poco a poco
        ref = self._last_r if self._last_r is not None else self._learning_samples
        if not self._in_peak and index - ref > 2 * self.fs and index - self._last_decay > self.fs:
            self._spk *= 0.7
            self._last_decay = index
        return beat

    def _confirm_peak(self) -> Optional[Beat]:
        """Ubica el pico R real y calcula RR/BPM."""
        start = self._run_max_idx - int(self.SEARCH_BACK_S * self.fs)
        candidates = [(i, v) for i, v in self._recent if start <= i <= self._run_max_idx]
        if not candidates:
            return None
        r_idx, r_val = max(candidates, key=lambda iv: abs(iv[1]))

        if self._last_r is not None and r_idx - self._last_r < self._refractory:
            return None

        # Actualizar el nivel de referencia (promedio exponencial)
        self._spk = 0.125 * self._run_max + 0.875 * self._spk

        beat = Beat(sample_index=r_idx, amplitude_mv=float(r_val))
        if self._last_r is not None:
            rr_s = (r_idx - self._last_r) / self.fs
            if MIN_RR_S <= rr_s <= MAX_RR_S:
                beat.rr_ms = rr_s * 1000.0
                beat.bpm = 60.0 / rr_s
                self._rr_history.append(rr_s)
        self._last_r = r_idx
        return beat


# ---------------------------------------------------------------------------
# Procesador completo
# ---------------------------------------------------------------------------
@dataclass
class ProcessedChunk:
    """Resultado de procesar un bloque de muestras."""

    start_index: int                 # índice absoluto de la primera muestra del bloque
    raw_mv: np.ndarray               # señal original en mV (NaN = electrodo suelto)
    filtered_mv: np.ndarray          # señal filtrada en mV (NaN = electrodo suelto)
    beats: list[Beat] = field(default_factory=list)


class EcgProcessor:
    """Une conversión, filtros, Kalman y detector de latidos."""

    def __init__(self, fs: float = SAMPLE_RATE_HZ, q: float = 50.0, r: float = 10.0) -> None:
        self.fs = float(fs)
        self.filters = DigitalFilterChain(fs=self.fs)
        self.kalman = KalmanFilter1D(q=q, r=r)
        self.detector = RPeakDetector(fs=self.fs)
        self._next_index = 0
        self._contact = True

    @property
    def total_samples(self) -> int:
        """Muestras recibidas desde el inicio (incluye las de electrodo suelto)."""
        return self._next_index

    def reset(self) -> None:
        """Reinicio completo (nueva sesión)."""
        self.filters.reset()
        self.kalman.reset()
        self.detector.clear_history()
        self._next_index = 0
        self._contact = True

    def _restart_after_gap(self) -> None:
        """Tras reconectar un electrodo, reiniciar estados para evitar transitorios."""
        self.filters.reset()
        self.kalman.reset()
        self.detector.reset(keep_threshold=True)

    def process(self, adc_samples: Sequence[Optional[float]]) -> ProcessedChunk:
        """
        Procesa un bloque. Cada elemento es una lectura del ADC (0-4095) o None
        si en ese instante había un electrodo suelto (el tiempo sigue avanzando).
        """
        start = self._next_index
        n = len(adc_samples)
        raw = np.full(n, np.nan)
        filtered = np.full(n, np.nan)
        beats: list[Beat] = []

        # Procesar por tramos continuos de muestras válidas
        i = 0
        while i < n:
            if adc_samples[i] is None:
                self._contact = False
                i += 1
                continue
            j = i
            while j < n and adc_samples[j] is not None:
                j += 1
            if not self._contact:
                self._restart_after_gap()
                self._contact = True

            seg_raw = np.array([adc_to_mv(v) for v in adc_samples[i:j]])  # type: ignore[arg-type]
            seg_band = self.filters.process(seg_raw)
            seg_out = np.array([self.kalman.update(v) for v in seg_band])

            for k, value in enumerate(seg_band):
                beat = self.detector.process_sample(start + i + k, float(value))
                if beat is not None:
                    # Reportar la amplitud de la señal que se ve en pantalla (Kalman)
                    local = beat.sample_index - start
                    if 0 <= local < n and i <= local < j:
                        beat.amplitude_mv = float(seg_out[local - i])
                    beats.append(beat)

            raw[i:j] = seg_raw
            filtered[i:j] = seg_out
            i = j

        self._next_index += n
        return ProcessedChunk(start_index=start, raw_mv=raw, filtered_mv=filtered, beats=beats)
