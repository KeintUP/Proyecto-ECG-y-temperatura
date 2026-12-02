"""
Filtro de Kalman unidimensional en tiempo real para la señal de ECG.

Se aplica muestra por muestra DESPUÉS de los filtros notch y pasa-banda, como
etapa final de suavizado: reduce el ruido residual de alta frecuencia sin
introducir el retardo de una media móvil. Q y R se ajustan en vivo desde la GUI.

Modelo (caminata aleatoria):
    x_k = x_{k-1} + w_k,   w_k ~ N(0, Q)   (Q: qué tan rápido puede cambiar la señal)
    z_k = x_k + v_k,       v_k ~ N(0, R)   (R: varianza del ruido de medición)

Regla práctica para ECG:
    - Q grande / R pequeño  -> sigue fielmente el QRS (poco suavizado).
    - Q pequeño / R grande  -> suaviza más, pero achata y retrasa el QRS.
"""

from __future__ import annotations

import math
from typing import Iterable, Optional

MIN_NOISE_VALUE = 1e-6


class KalmanFilter1D:
    """Filtro de Kalman escalar (1D) orientado a objetos."""

    def __init__(self, q: float = 50.0, r: float = 10.0, initial_p: float = 1.0) -> None:
        self._initial_p = max(float(initial_p), MIN_NOISE_VALUE)
        self._q = self._validate_noise(q, "Q")
        self._r = self._validate_noise(r, "R")
        self._x: Optional[float] = None
        self._p: float = self._initial_p
        self._gain: float = 0.0

    @staticmethod
    def _validate_noise(value: float, name: str) -> float:
        """Valida que Q o R sean números finitos y positivos."""
        numeric = float(value)
        if math.isnan(numeric) or math.isinf(numeric):
            raise ValueError(f"El parámetro {name} debe ser un número finito.")
        return max(numeric, MIN_NOISE_VALUE)

    # ---------------------------------------------------------------- propiedades
    @property
    def q(self) -> float:
        """Varianza del ruido de proceso (Q)."""
        return self._q

    @property
    def r(self) -> float:
        """Varianza del ruido de medición (R)."""
        return self._r

    @property
    def gain(self) -> float:
        """Última ganancia de Kalman calculada (K, entre 0 y 1)."""
        return self._gain

    @property
    def estimate(self) -> Optional[float]:
        """Última estimación (None si aún no hay muestras)."""
        return self._x

    # ---------------------------------------------------------------- operaciones
    def set_parameters(self, q: float, r: float) -> None:
        """Actualiza Q y R en tiempo real."""
        self._q = self._validate_noise(q, "Q")
        self._r = self._validate_noise(r, "R")

    def reset(self) -> None:
        """Reinicia el estado interno conservando Q y R."""
        self._x = None
        self._p = self._initial_p
        self._gain = 0.0

    def update(self, measurement: float) -> float:
        """Procesa una muestra y devuelve la estimación filtrada."""
        z = float(measurement)
        if math.isnan(z) or math.isinf(z):
            raise ValueError("La muestra debe ser un número real finito.")

        if self._x is None:
            # La primera muestra inicializa el estado (evita un transitorio desde 0)
            self._x = z
            self._p = self._initial_p
            self._gain = 1.0
            return z

        # Predicción
        p_pred = self._p + self._q
        # Corrección
        k = p_pred / (p_pred + self._r)
        self._x = self._x + k * (z - self._x)
        self._p = (1.0 - k) * p_pred
        self._gain = k
        return self._x

    def filter_batch(self, samples: Iterable[float]) -> list[float]:
        """Aplica el filtro a una secuencia de muestras (en orden)."""
        return [self.update(v) for v in samples]


if __name__ == "__main__":
    # Prueba rápida: una señal escalón con ruido
    import random

    kf = KalmanFilter1D(q=1.0, r=25.0)
    rng = random.Random(0)
    for i in range(20):
        real = 0.0 if i < 10 else 100.0
        z = real + rng.gauss(0, 5)
        print(f"{i:02d}  medido={z:7.2f}  kalman={kf.update(z):7.2f}  K={kf.gain:.3f}")
