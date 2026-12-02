"""
Simulador de sensores para pruebas y demostraciones sin hardware.

Genera lecturas de temperatura realistas en el mismo rango que el potenciómetro
(0 a 100 °C), con:
  - Una temperatura "real" que sube y baja lentamente (como un proceso que se
    calienta y se enfría).
  - Ruido gaussiano configurable (desviación estándar en °C).
  - Picos falsos ocasionales (lecturas erróneas, como un falso contacto o ruido del ADC).

La clase SimulatedSensorManager expone EXACTAMENTE las mismas señales y métodos
públicos que SerialManager. Gracias a eso la interfaz gráfica puede usar cualquiera
de las dos fuentes de datos sin cambiar su lógica (polimorfismo).

IMPORTANTE: el simulador es una función adicional. La comunicación real con el
ESP32 sigue funcionando de forma independiente a través de serial_manager.py.
"""

from __future__ import annotations

import math
import random
import time
from typing import Optional

from PyQt6.QtCore import QObject, QThread, pyqtSignal

# Rango del potenciómetro (el mismo que usan el firmware y el validador serial)
SIM_MIN_C = 0.0
SIM_MAX_C = 100.0

# Valores por defecto del simulador
DEFAULT_NOISE_STD_C = 0.6        # Ruido gaussiano (σ) en °C
DEFAULT_SPIKE_PROBABILITY = 0.02  # 2 % de las muestras serán picos falsos
DEFAULT_SAMPLE_RATE_HZ = 10.0     # Igual que el ESP32 (una muestra cada 100 ms)


class TemperatureSignalGenerator:
    """
    Modelo matemático de la señal simulada.

    La temperatura real se obtiene como la suma de dos senoidales lentas alrededor
    de un valor central; sobre ella se agrega ruido gaussiano y, con cierta
    probabilidad, un pico falso. Esta clase no depende de Qt, por lo que puede
    probarse de forma aislada.
    """

    def __init__(
        self,
        center_c: float = 45.0,
        noise_std_c: float = DEFAULT_NOISE_STD_C,
        spike_probability: float = DEFAULT_SPIKE_PROBABILITY,
        seed: Optional[int] = None,
    ) -> None:
        self.center_c = center_c
        self.noise_std_c = noise_std_c
        self.spike_probability = spike_probability
        self._rng = random.Random(seed)

    def true_temperature(self, t_seconds: float) -> float:
        """Temperatura 'real' sin ruido en el instante t (calentamiento/enfriamiento suave)."""
        slow = 20.0 * math.sin(2.0 * math.pi * t_seconds / 30.0)   # ciclo de 30 s
        medium = 4.0 * math.sin(2.0 * math.pi * t_seconds / 8.0)   # variación de 8 s
        return self.center_c + slow + medium

    def sample(self, t_seconds: float) -> float:
        """Devuelve una lectura simulada (con ruido y posibles picos) en °C."""
        value = self.true_temperature(t_seconds)

        # Ruido gaussiano del sensor
        if self.noise_std_c > 0:
            value += self._rng.gauss(0.0, self.noise_std_c)

        # Pico falso: una lectura errónea (falso contacto, ruido en el ADC)
        if self._rng.random() < self.spike_probability:
            value += self._rng.choice([-1.0, 1.0]) * self._rng.uniform(5.0, 15.0)

        # Recortar al rango del potenciómetro (igual que el firmware del ESP32)
        return round(min(max(value, SIM_MIN_C), SIM_MAX_C), 2)


class _SimulatorThread(QThread):
    """Hilo que genera muestras a la frecuencia configurada sin bloquear la GUI."""

    temperature_received = pyqtSignal(float)

    def __init__(self, generator: TemperatureSignalGenerator, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._generator = generator
        self._running = True
        self._acquiring = False
        self.sample_rate_hz = DEFAULT_SAMPLE_RATE_HZ

    def set_acquiring(self, enabled: bool) -> None:
        """Activa o pausa la emisión de muestras."""
        self._acquiring = enabled

    def is_acquiring(self) -> bool:
        """Indica si el hilo está emitiendo muestras."""
        return self._acquiring

    def stop(self) -> None:
        """Solicita la terminación ordenada del hilo."""
        self._running = False

    def run(self) -> None:
        """Bucle principal: genera una muestra cada 1/f segundos mientras esté activo."""
        t0 = time.monotonic()
        while self._running:
            period = 1.0 / max(self.sample_rate_hz, 0.5)
            if self._acquiring:
                t = time.monotonic() - t0
                self.temperature_received.emit(self._generator.sample(t))
            time.sleep(period)


class SimulatedSensorManager(QObject):
    """
    Fuente de datos simulada con la misma interfaz pública que SerialManager.

    "Conectar" arranca el hilo generador; "Iniciar adquisición" habilita la
    emisión de muestras; "Detener" la pausa; "Desconectar" termina el hilo.
    """

    # Mismas señales que SerialManager (contrato común para la GUI)
    ports_updated = pyqtSignal(list)
    connected_changed = pyqtSignal(bool, str)
    acquisition_changed = pyqtSignal(bool)
    temperature_received = pyqtSignal(float)
    validation_warning = pyqtSignal(str)
    error_occurred = pyqtSignal(str)
    unexpected_disconnect = pyqtSignal(str)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._generator = TemperatureSignalGenerator()
        self._thread: Optional[_SimulatorThread] = None
        self._sample_rate_hz = DEFAULT_SAMPLE_RATE_HZ

    # ------------------------------------------------------------------ estado
    @property
    def is_connected(self) -> bool:
        """True si el simulador está activo (equivalente a 'conectado')."""
        return self._thread is not None

    @property
    def is_acquiring(self) -> bool:
        """True si el simulador está emitiendo muestras."""
        return self._thread is not None and self._thread.is_acquiring()

    # ------------------------------------------------------------- parámetros
    @property
    def noise_std_c(self) -> float:
        return self._generator.noise_std_c

    def set_noise_std(self, std_c: float) -> None:
        """Cambia la desviación estándar del ruido gaussiano (°C) en caliente."""
        self._generator.noise_std_c = max(0.0, float(std_c))

    def set_spike_probability(self, probability: float) -> None:
        """Cambia la probabilidad (0 a 1) de generar un pico falso en cada muestra."""
        self._generator.spike_probability = min(max(float(probability), 0.0), 1.0)

    def set_sample_rate(self, hz: float) -> None:
        """Cambia la frecuencia de muestreo simulada (Hz)."""
        self._sample_rate_hz = max(0.5, float(hz))
        if self._thread is not None:
            self._thread.sample_rate_hz = self._sample_rate_hz

    # ------------------------------------------- API compatible con SerialManager
    def refresh_ports(self) -> list:
        """El simulador no usa puertos; se mantiene por compatibilidad."""
        return []

    def connect_device(self, port: str = "SIMULADOR", baudrate: int = 0) -> bool:
        """Arranca el hilo generador (los argumentos se ignoran)."""
        self.disconnect_device(emit_signal=False)
        thread = _SimulatorThread(self._generator, self)
        thread.sample_rate_hz = self._sample_rate_hz
        thread.temperature_received.connect(self.temperature_received.emit)
        thread.start()
        self._thread = thread
        self.connected_changed.emit(True, f"Simulador @ {self._sample_rate_hz:g} Hz")
        return True

    def disconnect_device(self, emit_signal: bool = True) -> None:
        """Detiene y libera el hilo generador."""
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
        """Habilita la emisión de muestras simuladas."""
        if self._thread is None:
            self.error_occurred.emit("No se puede iniciar: el simulador no está activo.")
            return False
        self._thread.set_acquiring(True)
        self.acquisition_changed.emit(True)
        return True

    def stop_acquisition(self) -> None:
        """Pausa la emisión de muestras simuladas."""
        if self._thread is not None:
            self._thread.set_acquiring(False)
        self.acquisition_changed.emit(False)


if __name__ == "__main__":
    # Prueba rápida en consola del generador (sin interfaz gráfica)
    gen = TemperatureSignalGenerator(seed=1)
    for i in range(10):
        print(f"t={i * 0.1:.1f}s -> {gen.sample(i * 0.1):.2f} °C")
