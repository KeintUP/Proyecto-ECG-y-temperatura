"""
Comunicación serial con el ESP32 + AD8232.

  - Detección automática de puertos COM.
  - Validación de cada línea recibida: número entero 0-4095 (lectura del ADC)
    o "!" (electrodo desconectado).
  - Lectura en un hilo QThread; las muestras se envían a la GUI en BLOQUES
    (~40 ms) porque a 250 muestras/s mandar una señal por muestra sería costoso.
  - Detección de desconexión inesperada del ESP32 sin cerrar la aplicación.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Optional

import serial
import serial.tools.list_ports

try:
    from PyQt6.QtCore import QObject, QThread, pyqtSignal

    PYQT6_AVAILABLE = True
except ImportError:  # pragma: no cover - permite la prueba en consola sin PyQt6
    PYQT6_AVAILABLE = False

DEFAULT_BAUDRATE = 115200
AVAILABLE_BAUDRATES = [9600, 57600, 115200, 230400, 460800, 921600]
ADC_MIN, ADC_MAX = 0, 4095
LEADS_OFF_TOKEN = "!"


class SerialCommunicationError(Exception):
    """Error general de comunicación serial."""


class SerialDisconnectedError(SerialCommunicationError):
    """El puerto desapareció (cable USB retirado, placa reiniciada...)."""


@dataclass
class SerialPortInfo:
    """Información de un puerto serial disponible."""

    device: str
    description: str

    def label(self) -> str:
        if self.description and self.description != "n/a":
            return f"{self.device} - {self.description}"
        return self.device


@dataclass
class SerialConfig:
    """Parámetros de conexión."""

    port: str
    baudrate: int = DEFAULT_BAUDRATE
    timeout: float = 0.5


class EcgLineValidator:
    """
    Interpreta una línea recibida.
    Regresa (tipo, valor): ("sample", int) | ("leads_off", None) | ("invalid", texto) | ("empty", None)
    """

    @staticmethod
    def parse(raw_line: str) -> tuple[str, object]:
        cleaned = raw_line.strip()
        if not cleaned:
            return "empty", None
        if cleaned == LEADS_OFF_TOKEN:
            return "leads_off", None
        try:
            value = int(cleaned)
        except ValueError:
            return "invalid", f"Dato no numérico: '{cleaned[:20]}'"
        if not ADC_MIN <= value <= ADC_MAX:
            return "invalid", f"Valor fuera de rango del ADC (0-4095): {value}"
        return "sample", value


class SerialConnection:
    """Conexión física con PySerial (independiente de Qt)."""

    def __init__(self) -> None:
        self._serial: Optional[serial.Serial] = None
        self._config: Optional[SerialConfig] = None
        self._lock = threading.RLock()

    @staticmethod
    def list_available_ports() -> list[SerialPortInfo]:
        ports = []
        for p in serial.tools.list_ports.comports():
            ports.append(SerialPortInfo(device=p.device, description=p.description or ""))
        return sorted(ports, key=lambda info: info.device)

    @staticmethod
    def is_port_available(port_name: str) -> bool:
        return any(p.device == port_name for p in serial.tools.list_ports.comports())

    @property
    def is_connected(self) -> bool:
        with self._lock:
            return self._serial is not None and self._serial.is_open

    @property
    def current_config(self) -> Optional[SerialConfig]:
        return self._config

    def connect(self, config: SerialConfig) -> None:
        with self._lock:
            self.disconnect()
            if not config.port:
                raise SerialCommunicationError("No se ha seleccionado ningún puerto COM.")
            if not self.is_port_available(config.port):
                raise SerialCommunicationError(f"El puerto {config.port} no está disponible.")
            try:
                ser = serial.Serial(port=config.port, baudrate=config.baudrate,
                                    timeout=config.timeout)
                ser.reset_input_buffer()
                self._serial, self._config = ser, config
            except (serial.SerialException, OSError, ValueError) as exc:
                self._serial = self._config = None
                raise SerialCommunicationError(
                    f"No se pudo abrir {config.port} a {config.baudrate} baudios: {exc}") from exc

    def disconnect(self) -> None:
        with self._lock:
            if self._serial is not None:
                try:
                    if self._serial.is_open:
                        self._serial.close()
                except (serial.SerialException, OSError):
                    pass
                finally:
                    self._serial = self._config = None

    def read_line(self) -> Optional[str]:
        """
        Lee una línea. Regresa None si hubo timeout sin datos.
        Lanza SerialDisconnectedError si el puerto desapareció.
        """
        with self._lock:
            ser, cfg = self._serial, self._config
        if ser is None or cfg is None or not ser.is_open:
            raise SerialDisconnectedError("La conexión serial no está abierta.")
        try:
            raw = ser.readline()
        except (serial.SerialException, OSError, TypeError) as exc:
            self.disconnect()
            raise SerialDisconnectedError(f"Se perdió la conexión con el ESP32 en {cfg.port}: {exc}") from exc
        if not raw:
            if not self.is_port_available(cfg.port):
                self.disconnect()
                raise SerialDisconnectedError(
                    f"Desconexión inesperada: el puerto {cfg.port} ya no está presente.")
            return None
        return raw.decode("utf-8", errors="replace")


if PYQT6_AVAILABLE:

    class _SerialReaderThread(QThread):
        """Hilo que lee el puerto y agrupa las muestras en bloques."""

        samples_received = pyqtSignal(list)   # lista de int (ADC) o None (electrodo suelto)
        leads_off_changed = pyqtSignal(bool)
        validation_warning = pyqtSignal(str)
        communication_error = pyqtSignal(str)
        unexpected_disconnect = pyqtSignal(str)

        CHUNK_PERIOD_S = 0.04
        WARNING_PERIOD_S = 2.0
        NO_DATA_TIMEOUT_S = 2.0

        def __init__(self, connection: SerialConnection, parent: Optional[QObject] = None) -> None:
            super().__init__(parent)
            self._conn = connection
            self._stop_event = threading.Event()
            self._acquiring = threading.Event()

        def set_acquiring(self, enabled: bool) -> None:
            if enabled:
                self._acquiring.set()
            else:
                self._acquiring.clear()

        def is_acquiring(self) -> bool:
            return self._acquiring.is_set()

        def stop(self) -> None:
            self._stop_event.set()

        def run(self) -> None:
            chunk: list[Optional[int]] = []
            last_emit = time.monotonic()
            last_data = time.monotonic()
            invalid_count, last_invalid_msg, last_warning = 0, "", time.monotonic()
            leads_off_state: Optional[bool] = None
            no_data_warned = False

            while not self._stop_event.is_set() and self._conn.is_connected:
                try:
                    line = self._conn.read_line()
                except SerialDisconnectedError as exc:
                    if not self._stop_event.is_set():  # no avisar si el usuario desconectó
                        self.unexpected_disconnect.emit(str(exc))
                    break
                except Exception as exc:  # red de seguridad
                    self.communication_error.emit(f"Error inesperado en lectura serial: {exc}")
                    time.sleep(0.1)
                    continue

                now = time.monotonic()
                if not self.is_acquiring():
                    chunk.clear()
                    last_data = now
                    continue

                if line is None:
                    if not no_data_warned and now - last_data > self.NO_DATA_TIMEOUT_S:
                        self.validation_warning.emit(
                            "No llegan datos del ESP32. Revisa el baudrate, el programa cargado "
                            "y que el Monitor Serie de Arduino IDE esté cerrado.")
                        no_data_warned = True
                    continue

                kind, value = EcgLineValidator.parse(line)
                if kind == "sample":
                    chunk.append(value)  # type: ignore[arg-type]
                    current_off = False
                elif kind == "leads_off":
                    chunk.append(None)
                    current_off = True
                elif kind == "invalid":
                    invalid_count += 1
                    last_invalid_msg = str(value)
                    current_off = leads_off_state or False
                else:
                    continue
                last_data, no_data_warned = now, False

                if current_off != leads_off_state and kind != "invalid":
                    leads_off_state = current_off
                    self.leads_off_changed.emit(current_off)

                # Avisos agrupados (no saturar la consola a 250 líneas/s)
                if invalid_count and now - last_warning > self.WARNING_PERIOD_S:
                    self.validation_warning.emit(
                        f"{invalid_count} líneas inválidas descartadas (última: {last_invalid_msg}).")
                    invalid_count, last_warning = 0, now

                if chunk and now - last_emit >= self.CHUNK_PERIOD_S:
                    self.samples_received.emit(chunk)
                    chunk = []
                    last_emit = now

    class SerialManager(QObject):
        """Fachada de alto nivel usada por la GUI."""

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
            self._conn = SerialConnection()
            self._reader: Optional[_SerialReaderThread] = None

        @property
        def is_connected(self) -> bool:
            return self._conn.is_connected

        @property
        def is_acquiring(self) -> bool:
            return self._reader is not None and self._reader.is_acquiring()

        def refresh_ports(self) -> list[SerialPortInfo]:
            ports = SerialConnection.list_available_ports()
            self.ports_updated.emit(ports)
            return ports

        def connect_device(self, port: str, baudrate: int = DEFAULT_BAUDRATE) -> bool:
            try:
                self.disconnect_device(emit_signal=False)
                self._conn.connect(SerialConfig(port=port, baudrate=baudrate))
            except SerialCommunicationError as exc:
                self.error_occurred.emit(str(exc))
                self.connected_changed.emit(False, "")
                return False

            reader = _SerialReaderThread(self._conn, self)
            reader.samples_received.connect(self.samples_received.emit)
            reader.leads_off_changed.connect(self.leads_off_changed.emit)
            reader.validation_warning.connect(self.validation_warning.emit)
            reader.communication_error.connect(self.error_occurred.emit)
            reader.unexpected_disconnect.connect(self._handle_unexpected_disconnect)
            reader.start()
            self._reader = reader
            self.connected_changed.emit(True, f"{port} @ {baudrate} bps")
            return True

        def disconnect_device(self, emit_signal: bool = True) -> None:
            if self._reader is not None:
                self._reader.set_acquiring(False)
                self._reader.stop()
                self._conn.disconnect()
                self._reader.wait(2000)
                self._reader.deleteLater()
                self._reader = None
            else:
                self._conn.disconnect()
            self.acquisition_changed.emit(False)
            if emit_signal:
                self.connected_changed.emit(False, "")

        def start_acquisition(self) -> bool:
            if self._reader is None or not self._conn.is_connected:
                self.error_occurred.emit("No se puede iniciar: el ESP32 no está conectado.")
                return False
            self._reader.set_acquiring(True)
            self.acquisition_changed.emit(True)
            return True

        def stop_acquisition(self) -> None:
            if self._reader is not None:
                self._reader.set_acquiring(False)
            self.acquisition_changed.emit(False)

        def _handle_unexpected_disconnect(self, message: str) -> None:
            self.disconnect_device(emit_signal=False)
            self.unexpected_disconnect.emit(message)
            self.connected_changed.emit(False, "")


def run_cli_serial_test(port: Optional[str] = None, baudrate: int = DEFAULT_BAUDRATE,
                        seconds: float = 3.0) -> int:
    """
    Prueba en consola (sin interfaz): confirma que llegan muestras del AD8232 y
    mide la frecuencia de muestreo real. Uso:  python serial_manager.py COM5 115200
    """
    ports = SerialConnection.list_available_ports()
    print("Puertos detectados:")
    for i, info in enumerate(ports, start=1):
        print(f"  [{i}] {info.label()}")
    if not ports:
        print("  (ninguno)")
        return 1

    target = port or ports[0].device
    print(f"\nConectando a {target} @ {baudrate} bps durante {seconds:g} s...")
    conn = SerialConnection()
    try:
        conn.connect(SerialConfig(port=target, baudrate=baudrate, timeout=1.0))
    except SerialCommunicationError as exc:
        print(f"Error: {exc}")
        return 1

    samples: list[int] = []
    leads_off = invalid = 0
    t0 = time.monotonic()
    try:
        conn.read_line()  # descartar una posible línea incompleta
        while time.monotonic() - t0 < seconds:
            line = conn.read_line()
            if line is None:
                continue
            kind, value = EcgLineValidator.parse(line)
            if kind == "sample":
                samples.append(value)  # type: ignore[arg-type]
            elif kind == "leads_off":
                leads_off += 1
            elif kind == "invalid":
                invalid += 1
    except SerialDisconnectedError as exc:
        print(f"Desconexión: {exc}")
        return 1
    finally:
        conn.disconnect()

    elapsed = time.monotonic() - t0
    total = len(samples) + leads_off
    print(f"\nMuestras válidas: {len(samples)} | electrodo suelto ('!'): {leads_off} | inválidas: {invalid}")
    print(f"Frecuencia medida: {total / elapsed:.1f} muestras/s (esperado: 250)")
    if samples:
        print(f"ADC mínimo={min(samples)}  máximo={max(samples)}  primeros: {samples[:10]}")
    if leads_off and not samples:
        print("Todos los datos son '!': revisa que los 3 electrodos estén bien pegados.")
    return 0 if total else 1


if __name__ == "__main__":
    import sys

    arg_port = sys.argv[1] if len(sys.argv) > 1 else None
    arg_baud = int(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_BAUDRATE
    sys.exit(run_cli_serial_test(port=arg_port, baudrate=arg_baud))
