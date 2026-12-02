"""
Implementación del Filtro de Kalman unidimensional en tiempo real.

Suaviza las mediciones de temperatura provenientes del potenciómetro,
reduciendo el ruido de medición y atenuando picos falsos sin introducir el retardo
excesivo de una media móvil simple. Permite ajustar dinámicamente el ruido de
proceso (Q) y el ruido de medición (R) durante la ejecución.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Optional


MIN_NOISE_VALUE = 1e-6


@dataclass
class KalmanParameters:
    """Parámetros configurables del Filtro de Kalman 1D."""

    q: float = 0.05
    r: float = 2.0
    initial_p: float = 1.0


class KalmanFilter1D:
    """
    Filtro de Kalman escalar (1D) orientado a objetos para estimación de temperatura.

    Modelo de estado:
        x_k = x_{k-1} + w_k,   w_k ~ N(0, Q)
        z_k = x_k + v_k,       v_k ~ N(0, R)

    Donde:
        - Q (ruido de proceso): controla qué tan rápido sigue cambios reales de temperatura.
        - R (ruido de medición): modela la varianza del ruido de la lectura (ADC del ESP32).
    """

    def __init__(
        self,
        q: float = 0.05,
        r: float = 2.0,
        initial_p: float = 1.0,
    ) -> None:
        self._initial_p = max(float(initial_p), MIN_NOISE_VALUE)
        self._q = self._validate_noise(q, "Q")
        self._r = self._validate_noise(r, "R")

        self._x: Optional[float] = None
        self._p: float = self._initial_p
        self._gain: float = 0.0

    @staticmethod
    def _validate_noise(value: float, name: str) -> float:
        """Valida que Q o R sean valores finitos y positivos."""
        numeric = float(value)
        if math.isnan(numeric) or math.isinf(numeric):
            raise ValueError(f"El parámetro {name} debe ser un número finito.")
        return max(numeric, MIN_NOISE_VALUE)

    @property
    def q(self) -> float:
        """Varianza actual del ruido de proceso (Q)."""
        return self._q

    @property
    def r(self) -> float:
        """Varianza actual del ruido de medición (R)."""
        return self._r

    @property
    def estimate(self) -> Optional[float]:
        """Última temperatura estimada en °C (None si aún no hay muestras)."""
        return self._x

    @property
    def covariance(self) -> float:
        """Covarianza actual del error de estimación (P)."""
        return self._p

    @property
    def gain(self) -> float:
        """Última ganancia de Kalman calculada (K)."""
        return self._gain

    @property
    def is_initialized(self) -> bool:
        """Indica si el filtro ya recibió al menos una medición."""
        return self._x is not None

    def set_q(self, q: float) -> None:
        """Actualiza dinámicamente el ruido de proceso (Q) en tiempo real."""
        self._q = self._validate_noise(q, "Q")

    def set_r(self, r: float) -> None:
        """Actualiza dinámicamente el ruido de medición (R) en tiempo real."""
        self._r = self._validate_noise(r, "R")

    def set_parameters(self, q: float, r: float) -> None:
        """Actualiza Q y R de forma conjunta."""
        self.set_q(q)
        self.set_r(r)

    def reset(self) -> None:
        """Reinicia el estado interno del filtro conservando Q y R actuales."""
        self._x = None
        self._p = self._initial_p
        self._gain = 0.0

    def update(self, measurement_c: float) -> float:
        """
        Procesa una nueva medición en grados Celsius y devuelve la temperatura filtrada.

        Args:
            measurement_c: Temperatura cruda recibida del ESP32 en °C.

        Returns:
            Temperatura suavizada y estimada en °C.
        """
        z = float(measurement_c)
        if math.isnan(z) or math.isinf(z):
            raise ValueError("La medición debe ser un número real finito.")

        if self._x is None:
            # Inicialización directa con la primera lectura válida para evitar transitorios
            self._x = z
            self._p = self._initial_p
            self._gain = 1.0
            return self._x

        # Fase de predicción
        x_pred = self._x
        p_pred = self._p + self._q

        # Fase de corrección / actualización
        kalman_gain = p_pred / (p_pred + self._r)
        self._x = x_pred + kalman_gain * (z - x_pred)
        self._p = (1.0 - kalman_gain) * p_pred
        self._gain = kalman_gain

        return self._x

    def filter_batch(self, measurements: Iterable[float]) -> list[float]:
        """Aplica el filtro secuencialmente sobre una colección de mediciones."""
        return [self.update(value) for value in measurements]


def verify_kalman_filter() -> None:
    """Comprobación unitaria independiente del comportamiento del Filtro de Kalman."""
    import statistics

    # Serie con temperatura real ~20.0 °C + ruido + un pico falso aislado
    noisy_samples = [
        20.45, 20.51, 19.98, 21.10, 20.32,
        19.65, 20.20, 35.00, 20.15, 19.88,
        20.40, 20.05, 19.92, 20.18, 20.02,
    ]
    kf = KalmanFilter1D(q=0.05, r=2.0)
    filtered = kf.filter_batch(noisy_samples)

    raw_std = statistics.stdev(noisy_samples)
    filtered_std = statistics.stdev(filtered)
    spike_raw = noisy_samples[7]
    spike_filtered = filtered[7]

    assert filtered_std < raw_std, "La desviación estándar filtrada debe ser menor que la original."
    assert abs(spike_filtered - 20.0) < abs(spike_raw - 20.0), (
        "El pico falso debe quedar fuertemente atenuado."
    )

    # Verificar ajuste dinámico de Q y R
    kf.set_parameters(q=0.5, r=0.2)
    assert math.isclose(kf.q, 0.5)
    assert math.isclose(kf.r, 0.2)
    responsive = kf.update(25.0)
    assert responsive > filtered[-1], "Mayor Q y menor R deben responder más rápido."

    print(
        f"Filtro de Kalman verificado OK | std cruda={raw_std:.3f} °C -> "
        f"std Kalman={filtered_std:.3f} °C | pico {spike_raw:.2f} -> {spike_filtered:.2f} °C"
    )


if __name__ == "__main__":
    verify_kalman_filter()
