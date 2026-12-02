"""
Módulo de acceso a la base de datos MySQL/MariaDB administrada con phpMyAdmin.

Contiene:
  - DatabaseConfig: parámetros de conexión (host, usuario, contraseña, BD, puerto).
  - UserAccount: datos del usuario autenticado.
  - DatabaseManager: TODAS las consultas SQL del sistema (login, registro,
    sesiones, mediciones, consultas y modificaciones). Ninguna otra clase
    escribe SQL; así la interfaz queda separada del acceso a datos.
  - MeasurementDbWriter: hilo (QThread) que guarda las mediciones por lotes
    para no bloquear la interfaz gráfica mientras se adquiere en tiempo real.

Seguridad:
  - Todas las consultas usan parámetros (%s) -> evita errores de comillas e
    inyección SQL.
  - Las contraseñas se guardan como hash bcrypt, nunca en texto plano.
"""

from __future__ import annotations

import os
import queue
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

import bcrypt
import mysql.connector
from mysql.connector import errorcode
from PyQt6.QtCore import QObject, QThread, pyqtSignal


# ---------------------------------------------------------------------------
# Excepciones propias del módulo
# ---------------------------------------------------------------------------
class DatabaseError(Exception):
    """Error general de base de datos con un mensaje entendible para el usuario."""


class DuplicateUserError(DatabaseError):
    """El nombre de usuario ya existe en la tabla usuarios."""


class ValidationError(DatabaseError):
    """Los datos capturados no cumplen las reglas (longitud, formato, etc.)."""


# ---------------------------------------------------------------------------
# Configuración y modelos
# ---------------------------------------------------------------------------
@dataclass
class DatabaseConfig:
    """
    Parámetros de conexión. Por defecto coinciden con una instalación de XAMPP
    (usuario root sin contraseña). Se pueden cambiar con variables de entorno:
    TEMP_DB_HOST, TEMP_DB_PORT, TEMP_DB_USER, TEMP_DB_PASSWORD, TEMP_DB_NAME.
    """

    host: str = "localhost"
    port: int = 3306
    user: str = "root"
    password: str = ""
    database: str = "temperatura_db"

    @classmethod
    def from_env(cls) -> "DatabaseConfig":
        """Crea la configuración leyendo variables de entorno (si existen)."""
        return cls(
            host=os.getenv("TEMP_DB_HOST", cls.host),
            port=int(os.getenv("TEMP_DB_PORT", cls.port)),
            user=os.getenv("TEMP_DB_USER", cls.user),
            password=os.getenv("TEMP_DB_PASSWORD", cls.password),
            database=os.getenv("TEMP_DB_NAME", cls.database),
        )

    def as_connector_kwargs(self) -> dict[str, Any]:
        """Convierte la configuración al formato que espera mysql.connector.connect()."""
        return dict(
            host=self.host,
            port=self.port,
            user=self.user,
            password=self.password,
            database=self.database,
            charset="utf8mb4",
            collation="utf8mb4_unicode_ci",
            connection_timeout=5,
            autocommit=False,
        )


@dataclass
class UserAccount:
    """Usuario que inició sesión en la aplicación."""

    id_usuario: int
    nombre_usuario: str
    nombre_completo: str


# Reglas de validación de datos de usuario
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.]{3,30}$")
MIN_PASSWORD_LENGTH = 6


def _friendly_error(exc: mysql.connector.Error) -> str:
    """Traduce los errores más comunes de MySQL a mensajes claros en español."""
    if exc.errno == errorcode.ER_ACCESS_DENIED_ERROR:
        return "Usuario o contraseña de MySQL incorrectos (revisa DatabaseConfig)."
    if exc.errno == errorcode.ER_BAD_DB_ERROR:
        return ("La base de datos 'temperatura_db' no existe. Importa el archivo "
                "docs/base_datos/temperatura_db.sql en phpMyAdmin.")
    if exc.errno in (errorcode.CR_CONN_HOST_ERROR, errorcode.CR_CONNECTION_ERROR, 2003):
        return "No se pudo conectar con MySQL. ¿Está encendido MySQL en XAMPP?"
    return f"Error de base de datos ({exc.errno}): {exc.msg}"


# ---------------------------------------------------------------------------
# Gestor principal de base de datos
# ---------------------------------------------------------------------------
class DatabaseManager:
    """Encapsula la conexión a MySQL y todas las operaciones del sistema."""

    def __init__(self, config: Optional[DatabaseConfig] = None) -> None:
        self.config = config or DatabaseConfig.from_env()
        self._conn: Optional[mysql.connector.MySQLConnection] = None

    # ------------------------------------------------------------- conexión
    def connect(self) -> None:
        """Abre la conexión. Lanza DatabaseError con un mensaje claro si falla."""
        try:
            self._conn = mysql.connector.connect(**self.config.as_connector_kwargs())
        except mysql.connector.Error as exc:
            raise DatabaseError(_friendly_error(exc)) from exc

    def close(self) -> None:
        """Cierra la conexión si está abierta."""
        if self._conn is not None:
            try:
                self._conn.close()
            except mysql.connector.Error:
                pass
            self._conn = None

    @property
    def is_connected(self) -> bool:
        return self._conn is not None and self._conn.is_connected()

    def _cursor(self, dictionary: bool = False):
        """Devuelve un cursor; si la conexión se cayó, intenta reconectar una vez."""
        if self._conn is None:
            self.connect()
        try:
            self._conn.ping(reconnect=True, attempts=1, delay=0)
        except mysql.connector.Error as exc:
            raise DatabaseError(_friendly_error(exc)) from exc
        return self._conn.cursor(dictionary=dictionary)

    def _execute_write(self, sql: str, params: tuple) -> int:
        """Ejecuta INSERT/UPDATE/DELETE con commit; regresa lastrowid o filas afectadas."""
        cur = self._cursor()
        try:
            cur.execute(sql, params)
            self._conn.commit()
            return cur.lastrowid if sql.lstrip().upper().startswith("INSERT") else cur.rowcount
        except mysql.connector.Error as exc:
            self._conn.rollback()
            if exc.errno == errorcode.ER_DUP_ENTRY:
                raise DuplicateUserError("Ese nombre de usuario ya está registrado.") from exc
            raise DatabaseError(_friendly_error(exc)) from exc
        finally:
            cur.close()

    # ------------------------------------------------------------- usuarios
    @staticmethod
    def _hash_password(password: str) -> str:
        return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

    @staticmethod
    def _check_password(password: str, password_hash: str) -> bool:
        try:
            return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
        except ValueError:  # hash con formato inválido
            return False

    @staticmethod
    def validate_new_user(username: str, password: str, full_name: str) -> None:
        """Valida los datos antes de tocar la base de datos."""
        if not USERNAME_PATTERN.match(username):
            raise ValidationError(
                "El usuario debe tener de 3 a 30 caracteres: letras, números, '_' o '.'.")
        if len(password) < MIN_PASSWORD_LENGTH:
            raise ValidationError(
                f"La contraseña debe tener al menos {MIN_PASSWORD_LENGTH} caracteres.")
        if not full_name.strip() or len(full_name.strip()) > 100:
            raise ValidationError("Escribe tu nombre completo (máximo 100 caracteres).")

    def register_user(self, username: str, password: str, full_name: str) -> int:
        """INSERT de un nuevo usuario. Regresa su id. Lanza DuplicateUserError si existe."""
        username = username.strip()
        self.validate_new_user(username, password, full_name)
        return self._execute_write(
            "INSERT INTO usuarios (nombre_usuario, password_hash, nombre_completo) "
            "VALUES (%s, %s, %s)",
            (username, self._hash_password(password), full_name.strip()),
        )

    def authenticate(self, username: str, password: str) -> Optional[UserAccount]:
        """
        Valida las credenciales contra la tabla usuarios.
        Regresa el UserAccount si son correctas, o None si no lo son.
        """
        cur = self._cursor(dictionary=True)
        try:
            cur.execute(
                "SELECT id_usuario, nombre_usuario, nombre_completo, password_hash "
                "FROM usuarios WHERE nombre_usuario = %s",
                (username.strip(),),
            )
            row = cur.fetchone()
        except mysql.connector.Error as exc:
            raise DatabaseError(_friendly_error(exc)) from exc
        finally:
            cur.close()

        if row is None or not self._check_password(password, row["password_hash"]):
            return None

        self._execute_write(
            "UPDATE usuarios SET ultimo_acceso = NOW() WHERE id_usuario = %s",
            (row["id_usuario"],),
        )
        return UserAccount(row["id_usuario"], row["nombre_usuario"], row["nombre_completo"])

    def update_full_name(self, id_usuario: int, full_name: str) -> None:
        """UPDATE del nombre completo del usuario."""
        full_name = full_name.strip()
        if not full_name or len(full_name) > 100:
            raise ValidationError("Escribe tu nombre completo (máximo 100 caracteres).")
        self._execute_write(
            "UPDATE usuarios SET nombre_completo = %s WHERE id_usuario = %s",
            (full_name, id_usuario),
        )

    def change_password(self, id_usuario: int, current: str, new: str) -> None:
        """UPDATE de la contraseña verificando primero la contraseña actual."""
        cur = self._cursor(dictionary=True)
        try:
            cur.execute("SELECT password_hash FROM usuarios WHERE id_usuario = %s", (id_usuario,))
            row = cur.fetchone()
        finally:
            cur.close()
        if row is None or not self._check_password(current, row["password_hash"]):
            raise ValidationError("La contraseña actual no es correcta.")
        if len(new) < MIN_PASSWORD_LENGTH:
            raise ValidationError(
                f"La nueva contraseña debe tener al menos {MIN_PASSWORD_LENGTH} caracteres.")
        self._execute_write(
            "UPDATE usuarios SET password_hash = %s WHERE id_usuario = %s",
            (self._hash_password(new), id_usuario),
        )

    # ------------------------------------------------------------- sesiones
    def create_session(
        self,
        id_usuario: int,
        fuente: str,
        q: float,
        r: float,
        puerto: Optional[str] = None,
        baudrate: Optional[int] = None,
    ) -> int:
        """INSERT de una sesión de adquisición. Regresa id_sesion."""
        if fuente not in ("esp32", "simulador"):
            raise ValidationError("La fuente debe ser 'esp32' o 'simulador'.")
        return self._execute_write(
            "INSERT INTO sesiones (id_usuario, fuente, puerto, baudrate, q_inicial, r_inicial, fecha_inicio) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            # La hora se toma de la PC (igual que el timestamp del CSV y de las mediciones)
            (id_usuario, fuente, puerto, baudrate, float(q), float(r), datetime.now()),
        )

    def close_session(self, id_sesion: int) -> None:
        """UPDATE: marca la hora de fin de la sesión."""
        self._execute_write(
            "UPDATE sesiones SET fecha_fin = %s WHERE id_sesion = %s AND fecha_fin IS NULL",
            (datetime.now(), id_sesion),
        )

    def update_session_notes(self, id_sesion: int, id_usuario: int, notas: str) -> None:
        """UPDATE de las notas (solo si la sesión pertenece al usuario)."""
        notas = notas.strip()
        if len(notas) > 255:
            raise ValidationError("Las notas no pueden pasar de 255 caracteres.")
        self._execute_write(
            "UPDATE sesiones SET notas = %s WHERE id_sesion = %s AND id_usuario = %s",
            (notas or None, id_sesion, id_usuario),
        )

    def delete_session(self, id_sesion: int, id_usuario: int) -> int:
        """DELETE de una sesión propia; sus mediciones se borran por ON DELETE CASCADE."""
        return self._execute_write(
            "DELETE FROM sesiones WHERE id_sesion = %s AND id_usuario = %s",
            (id_sesion, id_usuario),
        )

    def list_sessions(self, id_usuario: int) -> list[dict[str, Any]]:
        """SELECT del resumen de sesiones del usuario (vista v_resumen_sesiones)."""
        cur = self._cursor(dictionary=True)
        try:
            cur.execute(
                "SELECT * FROM v_resumen_sesiones WHERE id_usuario = %s "
                "ORDER BY fecha_inicio DESC",
                (id_usuario,),
            )
            return cur.fetchall()
        except mysql.connector.Error as exc:
            raise DatabaseError(_friendly_error(exc)) from exc
        finally:
            cur.close()

    # ----------------------------------------------------------- mediciones
    def insert_measurements(self, id_sesion: int, rows: list[tuple[str, float, float]]) -> int:
        """
        INSERT por lotes. rows = [(timestamp 'YYYY-MM-DD HH:MM:SS.mmm', original, kalman), ...]
        Se hace en UNA transacción: o se guardan todas o ninguna.
        """
        if not rows:
            return 0
        cur = self._cursor()
        try:
            cur.executemany(
                "INSERT INTO mediciones (id_sesion, marca_tiempo, temperatura_original, temperatura_kalman) "
                "VALUES (%s, %s, %s, %s)",
                [(id_sesion, ts, round(raw, 2), round(kal, 4)) for ts, raw, kal in rows],
            )
            self._conn.commit()
            return len(rows)
        except mysql.connector.Error as exc:
            self._conn.rollback()
            raise DatabaseError(_friendly_error(exc)) from exc
        finally:
            cur.close()


# ---------------------------------------------------------------------------
# Hilo de escritura de mediciones
# ---------------------------------------------------------------------------
class MeasurementDbWriter(QThread):
    """
    Guarda mediciones en segundo plano, por lotes, durante una sesión.

    La GUI solo llama a enqueue() (operación instantánea). El hilo junta las
    muestras y las inserta cada BATCH_SIZE muestras o cada FLUSH_INTERVAL_S
    segundos. Usa SU PROPIA conexión, porque una conexión MySQL no debe
    compartirse entre hilos.
    """

    BATCH_SIZE = 50
    FLUSH_INTERVAL_S = 1.0
    _STOP = object()  # marcador para terminar el hilo

    batch_saved = pyqtSignal(int)       # número de filas guardadas en el lote
    error_occurred = pyqtSignal(str)

    def __init__(self, config: DatabaseConfig, id_sesion: int, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._config = config
        self._id_sesion = id_sesion
        self._queue: "queue.Queue[object]" = queue.Queue()
        self.total_saved = 0

    def enqueue(self, timestamp: str, raw_c: float, kalman_c: float) -> None:
        """Agrega una medición a la cola (llamado desde la GUI)."""
        self._queue.put((timestamp, raw_c, kalman_c))

    def stop(self) -> None:
        """Pide terminar: el hilo guarda lo pendiente y después sale."""
        self._queue.put(self._STOP)

    def run(self) -> None:
        db = DatabaseManager(self._config)
        try:
            db.connect()
        except DatabaseError as exc:
            self.error_occurred.emit(f"No se guardarán mediciones en la BD: {exc}")
            return

        pending: list[tuple[str, float, float]] = []
        stopping = False
        while not stopping:
            try:
                item = self._queue.get(timeout=self.FLUSH_INTERVAL_S)
                if item is self._STOP:
                    stopping = True
                else:
                    pending.append(item)  # type: ignore[arg-type]
                    if len(pending) < self.BATCH_SIZE:
                        continue
            except queue.Empty:
                pass  # pasó el intervalo: guardar lo que haya

            if pending:
                try:
                    saved = db.insert_measurements(self._id_sesion, pending)
                    self.total_saved += saved
                    self.batch_saved.emit(saved)
                except DatabaseError as exc:
                    self.error_occurred.emit(f"Error al guardar mediciones: {exc}")
                pending = []
        db.close()
