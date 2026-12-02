"""
Módulo de comunicación serial con la placa ESP32.

Proporciona detección automática de puertos COM, validación estricta de las
mediciones recibidas desde el potenciómetro, manejo de errores
de comunicación, detección automática de desconexión inesperada y ejecución
multihilo mediante QThread para no bloquear la interfaz gráfica.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

import serial
import serial.tools.list_ports

try:
    from PyQt6.QtCore import QObject, QThread, pyqtSignal

    PYQT6_AVAILABLE = True
except ImportError:  # pragma: no cover - permite pruebas CLI previas a instalar PyQt6
    PYQT6_AVAILABLE = False
    QObject = object  # type: ignore[misc, assignment]
    QThread = object  # type: ignore[misc, assignment]

    def pyqtSignal(*_args, **_kwargs):  # type: ignore[no-redef]
        return None


DEFAULT_BAUDRATE = 115200
AVAILABLE_BAUDRATES = (9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600)
MIN_VALID_TEMPERATURE_C = 0.0     # Rango del potenciómetro (perilla al mínimo)
MAX_VALID_TEMPERATURE_C = 100.0   # Rango del potenciómetro (perilla al máximo)


class SerialCommunicationError(Exception):
    """Error general en la comunicación serial con el ESP32."""


class SerialDisconnectedError(SerialCommunicationError):
    """Se lanza cuando el ESP32 se desconecta de forma inesperada."""


@dataclass(frozen=True)
class SerialPortInfo:
    """Información descriptiva de un puerto serie disponible en el sistema."""

    device: str
    description: str
    hwid: str

    def label(self) -> str:
        """Devuelve una etiqueta legible para mostrar en la interfaz."""
        if self.description and self.description.lower() != "n/a":
            return f"{self.device} - {self.description}"
        return self.device


@dataclass
class SerialConfig:
    """Parámetros de configuración de la conexión serial."""

    port: str
    baudrate: int = DEFAULT_BAUDRATE
    timeout: float = 0.5
    min_temperature_c: float = MIN_VALID_TEMPERATURE_C
    max_temperature_c: float = MAX_VALID_TEMPERATURE_C


class TemperatureValidator:
    """Valida las líneas recibidas desde el ESP32 y extrae temperaturas en °C."""

    def __init__(
        self,
        min_c: float = MIN_VALID_TEMPERATURE_C,
        max_c: float = MAX_VALID_TEMPERATURE_C,
    ) -> None:
        self.min_c = min_c
        self.max_c = max_c

    def parse(self, raw_line: str) -> tuple[bool, Optional[float], Optional[str]]:
        """
        Analiza y valida una línea de texto recibida por puerto serie.

        Returns:
            Tupla (es_valida, temperatura_c, mensaje_error).
        """
        cleaned = raw_line.strip()
        if not cleaned:
            return False, None, None

        # Aceptar únicamente formato numérico flotante limpio (e.g. "20.45")
        try:
            value = float(cleaned)
        except ValueError:
            return False, None, f"Dato no numérico recibido: '{cleaned}'"

        if math.isnan(value) or math.isinf(value):
            return False, None, f"Valor numérico inválido: '{cleaned}'"

        if value < self.min_c or value > self.max_c:
            return (
                False,
                None,
                f"Temperatura fuera de rango ({self.min_c:.1f}-{self.max_c:.1f} °C): {value:.2f} °C",
            )

        return True, value, None


class SerialConnection:
    """
    Encapsula la conexión física mediante PySerial con el ESP32.

    Esta clase es independiente de Qt para facilitar pruebas directas en consola
    y mantener una clara separación entre transporte serial e interfaz gráfica.
    """

    def __init__(self, validator: Optional[TemperatureValidator] = None) -> None:
        self._serial: Optional[serial.Serial] = None
        self._config: Optional[SerialConfig] = None
        self._validator = validator or TemperatureValidator()
        self._lock = threading.RLock()

    @staticmethod
    def list_available_ports() -> list[SerialPortInfo]:
        """Detecta y devuelve todos los puertos COM disponibles ordenados."""
        ports = serial.tools.list_ports.comports()
        result = [
            SerialPortInfo(
                device=port.device,
                description=port.description or "",
                hwid=port.hwid or "",
            )
            for port in ports
        ]
        result.sort(key=lambda item: item.device)
        return result

    @staticmethod
    def is_port_available(port_name: str) -> bool:
        """Comprueba si un puerto COM sigue presente en el sistema operativo."""
        available = {port.device.upper() for port in serial.tools.list_ports.comports()}
        return port_name.upper() in available

    @property
    def is_connected(self) -> bool:
        """Indica si el puerto serial se encuentra abierto y operativo."""
        with self._lock:
            return self._serial is not None and self._serial.is_open

    @property
    def current_config(self) -> Optional[SerialConfig]:
        """Devuelve la configuración activa actual, si existe."""
        return self._config

    def connect(self, config: SerialConfig) -> None:
        """Abre la conexión serial con los parámetros especificados."""
        with self._lock:
            self.disconnect()

            if not config.port:
                raise SerialCommunicationError("No se ha seleccionado ningún puerto COM.")

            if not self.is_port_available(config.port):
                raise SerialCommunicationError(
                    f"El puerto {config.port} no se encuentra disponible."
                )

            try:
                ser = serial.Serial(
                    port=config.port,
                    baudrate=config.baudrate,
                    bytesize=serial.EIGHTBITS,
                    parity=serial.PARITY_NONE,
                    stopbits=serial.STOPBITS_ONE,
                    timeout=config.timeout,
                )
                # Limpiar buffers iniciales para evitar tramas parciales tras conectar
                ser.reset_input_buffer()
                self._serial = ser
                self._config = config
                self._validator = TemperatureValidator(
                    min_c=config.min_temperature_c,
                    max_c=config.max_temperature_c,
                )
            except (serial.SerialException, OSError, ValueError) as exc:
                self._serial = None
                self._config = None
                raise SerialCommunicationError(
                    f"No se pudo abrir el puerto {config.port} a {config.baudrate} baudios: {exc}"
                ) from exc

    def disconnect(self) -> None:
        """Cierra de forma segura la conexión serial si estaba abierta."""
        with self._lock:
            if self._serial is not None:
                try:
                    if self._serial.is_open:
                        self._serial.close()
                except (serial.SerialException, OSError):
                    pass
                finally:
                    self._serial = None
                    self._config = None

    def read_next_temperature(self) -> tuple[Optional[float], Optional[str]]:
        """
        Lee una línea del puerto serie y valida la medición de temperatura.

        Returns:
            (temperatura_c, aviso_validacion). Si hubo timeout sin bytes,
            devuelve (None, None).

        Raises:
            SerialDisconnectedError: Si el puerto desapareció o falló por desconexión.
            SerialCommunicationError: Si ocurre otro error de lectura.
        """
        with self._lock:
            ser = self._serial
            cfg = self._config

        if ser is None or cfg is None or not ser.is_open:
            raise SerialDisconnectedError("La conexión serial no está abierta.")

        try:
            raw_bytes = ser.readline()
        except (serial.SerialException, OSError, TypeError) as exc:
            self.disconnect()
            raise SerialDisconnectedError(
                f"Se perdió la conexión con el ESP32 en {cfg.port}: {exc}"
            ) from exc

        if not raw_bytes:
            # Verificar si el dispositivo USB fue retirado físicamente durante el timeout
            if not self.is_port_available(cfg.port):
                self.disconnect()
                raise SerialDisconnectedError(
                    f"Desconexión inesperada detectada: el puerto {cfg.port} ya no está presente."
                )
            return None, None

        try:
            decoded = raw_bytes.decode("utf-8", errors="replace")
        except Exception as exc:
            return None, f"Error al decodificar trama serial: {exc}"

        is_valid, value, warning = self._validator.parse(decoded)
        if not is_valid:
            return None, warning

        return value, None


if PYQT6_AVAILABLE:

    class _SerialReaderThread(QThread):
        """Hilo dedicado a la lectura continua sin bloquear el hilo principal de Qt."""

        temperature_received = pyqtSignal(float)
        validation_warning = pyqtSignal(str)
        unexpected_disconnect = pyqtSignal(str)
        communication_error = pyqtSignal(str)

        def __init__(self, connection: SerialConnection, parent: Optional[QObject] = None) -> None:
            super().__init__(parent)
            self._connection = connection
            self._stop_event = threading.Event()
            self._acquiring = False
            self._state_lock = threading.Lock()

        def set_acquiring(self, enabled: bool) -> None:
            """Activa o pausa la emisión de muestras hacia la interfaz."""
            with self._state_lock:
                self._acquiring = enabled

        def is_acquiring(self) -> bool:
            """Indica si el hilo está emitiendo mediciones activamente."""
            with self._state_lock:
                return self._acquiring

        def stop(self) -> None:
            """Solicita la detención ordenada del hilo de lectura."""
            self._stop_event.set()

        def run(self) -> None:
            """Bucle principal de lectura serial ejecutado en segundo plano."""
            while not self._stop_event.is_set() and self._connection.is_connected:
                try:
                    temperature, warning = self._connection.read_next_temperature()
                except SerialDisconnectedError as exc:
                    self.unexpected_disconnect.emit(str(exc))
                    break
                except SerialCommunicationError as exc:
                    self.communication_error.emit(str(exc))
                    time.sleep(0.1)
                    continue
                except Exception as exc:  # pragma: no cover - red de seguridad
                    self.communication_error.emit(f"Error inesperado en lectura serial: {exc}")
                    time.sleep(0.1)
                    continue

                if not self.is_acquiring():
                    continue

                if temperature is not None:
                    self.temperature_received.emit(temperature)
                elif warning:
                    self.validation_warning.emit(warning)

    class SerialManager(QObject):
        """
        Controlador orientado a objetos de la comunicación serial para la GUI.

        Emite señales Qt seguras entre hilos para notificar nuevas mediciones,
        cambios de estado, advertencias de validación y desconexiones inesperadas.
        """

        ports_updated = pyqtSignal(list)
        connected_changed = pyqtSignal(bool, str)
        acquisition_changed = pyqtSignal(bool)
        temperature_received = pyqtSignal(float)
        validation_warning = pyqtSignal(str)
        error_occurred = pyqtSignal(str)
        unexpected_disconnect = pyqtSignal(str)

        def __init__(self, parent: Optional[QObject] = None) -> None:
            super().__init__(parent)
            self._connection = SerialConnection()
            self._reader_thread: Optional[_SerialReaderThread] = None

        @property
        def is_connected(self) -> bool:
            """Devuelve True si el ESP32 está conectado."""
            return self._connection.is_connected

        @property
        def is_acquiring(self) -> bool:
            """Devuelve True si la adquisición en tiempo real está activa."""
            return self._reader_thread is not None and self._reader_thread.is_acquiring()

        def refresh_ports(self) -> list[SerialPortInfo]:
            """Detecta puertos disponibles y emite la lista actualizada."""
            ports = self._connection.list_available_ports()
            self.ports_updated.emit(ports)
            return ports

        def connect_device(self, port: str, baudrate: int = DEFAULT_BAUDRATE) -> bool:
            """Conecta con el ESP32 e inicia el hilo lector en segundo plano."""
            self.disconnect_device(emit_signal=False)

            config = SerialConfig(port=port, baudrate=baudrate)
            try:
                self._connection.connect(config)
            except SerialCommunicationError as exc:
                self.error_occurred.emit(str(exc))
                self.connected_changed.emit(False, "")
                return False

            thread = _SerialReaderThread(self._connection, self)
            thread.temperature_received.connect(self.temperature_received.emit)
            thread.validation_warning.connect(self.validation_warning.emit)
            thread.communication_error.connect(self.error_occurred.emit)
            thread.unexpected_disconnect.connect(self._handle_unexpected_disconnect)
            thread.start()

            self._reader_thread = thread
            self.connected_changed.emit(True, f"{port} @ {baudrate} bps")
            return True

        def disconnect_device(self, emit_signal: bool = True) -> None:
            """Detiene la adquisición, cierra el hilo lector y desconecta el puerto."""
            if self._reader_thread is not None:
                self._reader_thread.set_acquiring(False)
                self._reader_thread.stop()
                self._connection.disconnect()
                self._reader_thread.wait(1500)
                self._reader_thread.deleteLater()
                self._reader_thread = None
            else:
                self._connection.disconnect()

            self.acquisition_changed.emit(False)
            if emit_signal:
                self.connected_changed.emit(False, "")

        def start_acquisition(self) -> bool:
            """Habilita la emisión de lecturas en tiempo real."""
            if not self.is_connected or self._reader_thread is None:
                self.error_occurred.emit(
                    "No se puede iniciar la adquisición: el ESP32 no está conectado."
                )
                return False
            self._reader_thread.set_acquiring(True)
            self.acquisition_changed.emit(True)
            return True

        def stop_acquisition(self) -> None:
            """Pausa la emisión de lecturas manteniendo abierto el puerto serial."""
            if self._reader_thread is not None:
                self._reader_thread.set_acquiring(False)
            self.acquisition_changed.emit(False)

        def _handle_unexpected_disconnect(self, message: str) -> None:
            """Maneja una desconexión física repentina sin cerrar la aplicación."""
            self.disconnect_device(emit_signal=False)
            self.unexpected_disconnect.emit(message)
            self.connected_changed.emit(False, "")


def run_cli_serial_test(
    port: Optional[str] = None,
    baudrate: int = DEFAULT_BAUDRATE,
    max_samples: int = 15,
    on_sample: Optional[Callable[[int, float], None]] = None,
) -> int:
    """
    Prueba directa en consola de la comunicación serial con el ESP32.

    Permite verificar que Python detecta puertos COM y recibe temperaturas reales
    en grados Celsius antes de ejecutar la interfaz gráfica.
    """
    ports = SerialConnection.list_available_ports()
    print("Puertos seriales detectados:")
    if not ports:
        print("  (Ninguno detectado)")
        return 1

    for idx, info in enumerate(ports, start=1):
        print(f"  [{idx}] {info.label()}")

    target_port = port or ports[0].device
    print(f"\nConectando a {target_port} @ {baudrate} baudios...")

    conn = SerialConnection()
    try:
        conn.connect(SerialConfig(port=target_port, baudrate=baudrate, timeout=1.0))
    except SerialCommunicationError as exc:
        print(f"Error de conexión: {exc}")
        return 1

    received = 0
    empty_timeouts = 0
    try:
        while received < max_samples and empty_timeouts < 10:
            temperature, warning = conn.read_next_temperature()
            if temperature is not None:
                received += 1
                empty_timeouts = 0
                if on_sample is not None:
                    on_sample(received, temperature)
                else:
                    print(f"Muestra #{received:02d}: {temperature:.2f} °C")
            elif warning:
                print(f"[Aviso] {warning}")
            else:
                empty_timeouts += 1
    except SerialDisconnectedError as exc:
        print(f"Desconexión detectada: {exc}")
        return 1
    finally:
        conn.disconnect()

    if received == 0:
        print("No se recibieron mediciones válidas dentro del tiempo de espera.")
        return 1

    print(f"\nPrueba completada: {received} mediciones válidas recibidas desde {target_port}.")
    return 0


if __name__ == "__main__":
    import sys

    arg_port = sys.argv[1] if len(sys.argv) > 1 else None
    arg_baud = int(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_BAUDRATE
    sys.exit(run_cli_serial_test(port=arg_port, baudrate=arg_baud))
