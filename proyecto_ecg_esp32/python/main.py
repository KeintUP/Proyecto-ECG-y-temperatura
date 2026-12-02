"""
Punto de entrada principal de la aplicación de escritorio para adquisición de
ECG con ESP32, módulo AD8232, filtros digitales (notch + pasa-banda) y Kalman.

Flujo de arranque:
  1. Conectar con la base de datos MySQL (XAMPP / phpMyAdmin).
  2. Mostrar la ventana de inicio de sesión (LoginDialog).
  3. Si las credenciales son válidas, abrir la ventana principal (MainWindow)
     pasándole la conexión a la BD y el usuario autenticado.

Opción para desarrollo: `python main.py --sin-bd` abre la ventana principal sin
base de datos (solo CSV), útil para probar únicamente la comunicación serial.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox

# Asegurar resolución correcta de módulos cuando se ejecuta desde la raíz o desde python/
PYTHON_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PYTHON_DIR.parent
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

from database import DatabaseError, DatabaseManager  # noqa: E402
from gui import MainWindow  # noqa: E402
from login import LoginDialog  # noqa: E402


def connect_database_interactive() -> DatabaseManager | None:
    """
    Intenta conectar con MySQL. Si falla, muestra el motivo y permite reintentar
    (por ejemplo, después de encender MySQL en XAMPP). Regresa None si el usuario cancela.
    """
    db = DatabaseManager()
    while True:
        try:
            db.connect()
            return db
        except DatabaseError as exc:
            answer = QMessageBox.critical(
                None,
                "Sin conexión a la base de datos",
                f"{exc}\n\nServidor: {db.config.host}:{db.config.port}  |  "
                f"BD: {db.config.database}\n\n¿Reintentar?",
                QMessageBox.StandardButton.Retry | QMessageBox.StandardButton.Cancel,
            )
            if answer != QMessageBox.StandardButton.Retry:
                return None


def main() -> int:
    """Inicializa la aplicación PyQt6, pide login y ejecuta el bucle de eventos."""
    app = QApplication(sys.argv)
    app.setApplicationName("ESP32 ECG Monitor")
    app.setOrganizationName("ProyectoECGESP32")
    app.setStyle("Fusion")

    # Modo de desarrollo sin base de datos
    if "--sin-bd" in sys.argv:
        window = MainWindow(project_root=PROJECT_ROOT)
        window.show()
        return app.exec()

    # 1. Conexión a MySQL
    db = connect_database_interactive()
    if db is None:
        return 1

    # 2. Inicio de sesión validado contra la tabla `usuarios`
    login = LoginDialog(db)
    if login.exec() != QDialog.DialogCode.Accepted or login.authenticated_user is None:
        db.close()
        return 0

    # 3. Ventana principal con la BD y el usuario autenticado
    window = MainWindow(project_root=PROJECT_ROOT, db=db, user=login.authenticated_user)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
