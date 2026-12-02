"""
Diálogos de consulta y modificación de información en la base de datos.

  - ProfileDialog: el usuario modifica su nombre completo y su contraseña (UPDATE).
  - SessionHistoryDialog: consulta las sesiones guardadas del usuario (SELECT sobre
    la vista v_resumen_sesiones), edita sus notas (UPDATE), exporta la señal de una
    sesión desde la BD a CSV (SELECT) y elimina sesiones (DELETE con borrado en
    cascada de sus muestras y latidos).
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Callable, Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from database import DatabaseError, DatabaseManager, UserAccount, ValidationError


class ProfileDialog(QDialog):
    """Permite actualizar los datos de la cuenta del usuario autenticado."""

    def __init__(self, db: DatabaseManager, user: UserAccount, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._db = db
        self._user = user
        self.setWindowTitle("Mi perfil")
        self.setMinimumWidth(420)

        # --- Datos generales
        data_group = QGroupBox("Datos de la cuenta")
        data_form = QFormLayout(data_group)
        user_label = QLabel(user.nombre_usuario)
        user_label.setStyleSheet("color: #94A3B8;")
        self._name_edit = QLineEdit(user.nombre_completo)
        save_name_btn = QPushButton("Guardar nombre")
        save_name_btn.clicked.connect(self._on_save_name)
        data_form.addRow("Usuario:", user_label)
        data_form.addRow("Nombre completo:", self._name_edit)
        data_form.addRow(save_name_btn)

        # --- Cambio de contraseña
        pass_group = QGroupBox("Cambiar contraseña")
        pass_form = QFormLayout(pass_group)
        self._current_pass = QLineEdit()
        self._new_pass = QLineEdit()
        self._new_pass2 = QLineEdit()
        for field in (self._current_pass, self._new_pass, self._new_pass2):
            field.setEchoMode(QLineEdit.EchoMode.Password)
        change_btn = QPushButton("Cambiar contraseña")
        change_btn.clicked.connect(self._on_change_password)
        pass_form.addRow("Contraseña actual:", self._current_pass)
        pass_form.addRow("Nueva contraseña:", self._new_pass)
        pass_form.addRow("Confirmar nueva:", self._new_pass2)
        pass_form.addRow(change_btn)

        close_btn = QPushButton("Cerrar")
        close_btn.clicked.connect(self.accept)

        layout = QVBoxLayout(self)
        layout.addWidget(data_group)
        layout.addWidget(pass_group)
        layout.addWidget(close_btn, alignment=Qt.AlignmentFlag.AlignRight)

    def _on_save_name(self) -> None:
        try:
            self._db.update_full_name(self._user.id_usuario, self._name_edit.text())
        except DatabaseError as exc:
            QMessageBox.warning(self, "Mi perfil", str(exc))
            return
        self._user.nombre_completo = self._name_edit.text().strip()
        QMessageBox.information(self, "Mi perfil", "Nombre actualizado en la base de datos.")

    def _on_change_password(self) -> None:
        if self._new_pass.text() != self._new_pass2.text():
            QMessageBox.warning(self, "Contraseña", "Las contraseñas nuevas no coinciden.")
            return
        try:
            self._db.change_password(
                self._user.id_usuario, self._current_pass.text(), self._new_pass.text())
        except DatabaseError as exc:
            QMessageBox.warning(self, "Contraseña", str(exc))
            return
        for field in (self._current_pass, self._new_pass, self._new_pass2):
            field.clear()
        QMessageBox.information(self, "Contraseña", "Contraseña actualizada correctamente.")


class SessionHistoryDialog(QDialog):
    """Tabla con las sesiones del usuario y acciones para modificarlas."""

    COLUMNS = [
        ("id_sesion", "ID"),
        ("fecha_inicio", "Inicio"),
        ("fecha_fin", "Fin"),
        ("fuente", "Fuente"),
        ("puerto", "Puerto"),
        ("notch_hz", "Notch"),
        ("q_inicial", "Q"),
        ("r_inicial", "R"),
        ("duracion_s", "Duración (s)"),
        ("total_muestras", "Muestras"),
        ("total_latidos", "Latidos"),
        ("bpm_promedio", "BPM prom"),
        ("bpm_minimo", "BPM mín"),
        ("bpm_maximo", "BPM máx"),
        ("notas", "Notas"),
    ]

    def __init__(
        self,
        db: DatabaseManager,
        user: UserAccount,
        active_session_id: Callable[[], Optional[int]],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._db = db
        self._user = user
        self._active_session_id = active_session_id  # función: id de la sesión en curso
        self._rows: list[dict] = []

        self.setWindowTitle(f"Historial de sesiones | {user.nombre_usuario}")
        self.resize(1180, 480)

        self._table = QTableWidget(0, len(self.COLUMNS))
        self._table.setHorizontalHeaderLabels([title for _, title in self.COLUMNS])
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.verticalHeader().setVisible(False)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(True)
        self._table.doubleClicked.connect(lambda _: self._on_edit_notes())

        refresh_btn = QPushButton("Actualizar")
        edit_btn = QPushButton("Editar notas")
        edit_btn.setObjectName("btnStart")
        export_btn = QPushButton("Exportar señal (CSV)")
        export_btn.clicked.connect(self._on_export)
        delete_btn = QPushButton("Eliminar sesión")
        delete_btn.setObjectName("btnDisconnect")
        close_btn = QPushButton("Cerrar")
        refresh_btn.clicked.connect(self.reload)
        edit_btn.clicked.connect(self._on_edit_notes)
        delete_btn.clicked.connect(self._on_delete)
        close_btn.clicked.connect(self.accept)

        buttons = QHBoxLayout()
        for b in (refresh_btn, edit_btn, export_btn, delete_btn):
            buttons.addWidget(b)
        buttons.addStretch(1)
        buttons.addWidget(close_btn)

        self._summary = QLabel()
        self._summary.setStyleSheet("color: #94A3B8;")

        layout = QVBoxLayout(self)
        layout.addWidget(self._table)
        layout.addWidget(self._summary)
        layout.addLayout(buttons)

        self.reload()

    # ------------------------------------------------------------- consulta
    def reload(self) -> None:
        """SELECT de las sesiones del usuario y llenado de la tabla."""
        try:
            self._rows = self._db.list_sessions(self._user.id_usuario)
        except DatabaseError as exc:
            QMessageBox.critical(self, "Historial", str(exc))
            self._rows = []

        self._table.setRowCount(len(self._rows))
        for r, row in enumerate(self._rows):
            for c, (key, _) in enumerate(self.COLUMNS):
                value = row.get(key)
                if value is None:
                    text = {"fecha_fin": "En curso", "notch_hz": "Apagado"}.get(key, "—")
                elif key in ("fecha_inicio", "fecha_fin"):
                    text = value.strftime("%Y-%m-%d %H:%M:%S")
                elif key in ("q_inicial", "r_inicial"):
                    text = f"{value:g}"
                elif key == "notch_hz":
                    text = f"{value} Hz"
                else:
                    text = str(value)
                item = QTableWidgetItem(text)
                if key != "notas":
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self._table.setItem(r, c, item)

        total = sum(int(row["total_muestras"]) for row in self._rows)
        beats = sum(int(row["total_latidos"]) for row in self._rows)
        self._summary.setText(
            f"{len(self._rows)} sesiones | {total} muestras y {beats} latidos guardados en la base de datos")

    def _selected_row(self) -> Optional[dict]:
        idx = self._table.currentRow()
        if idx < 0 or idx >= len(self._rows):
            QMessageBox.information(self, "Historial", "Selecciona una sesión de la tabla.")
            return None
        return self._rows[idx]

    # ------------------------------------------------------- modificaciones
    def _on_edit_notes(self) -> None:
        """UPDATE de las notas de la sesión seleccionada."""
        row = self._selected_row()
        if row is None:
            return
        text, ok = QInputDialog.getText(
            self, "Editar notas",
            f"Notas de la sesión #{row['id_sesion']} (máx. 255 caracteres):",
            QLineEdit.EchoMode.Normal, row.get("notas") or "")
        if not ok:
            return
        try:
            self._db.update_session_notes(row["id_sesion"], self._user.id_usuario, text)
        except (ValidationError, DatabaseError) as exc:
            QMessageBox.warning(self, "Editar notas", str(exc))
            return
        self.reload()

    def _on_delete(self) -> None:
        """DELETE de la sesión seleccionada (sus muestras y latidos se borran en cascada)."""
        row = self._selected_row()
        if row is None:
            return
        if row["id_sesion"] == self._active_session_id():
            QMessageBox.warning(
                self, "Eliminar sesión",
                "No puedes eliminar la sesión que se está adquiriendo en este momento.")
            return
        answer = QMessageBox.question(
            self, "Eliminar sesión",
            f"¿Eliminar la sesión #{row['id_sesion']} con sus {row['total_muestras']} muestras "
            f"y {row['total_latidos']} latidos? Esta acción no se puede deshacer.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self._db.delete_session(row["id_sesion"], self._user.id_usuario)
        except DatabaseError as exc:
            QMessageBox.critical(self, "Eliminar sesión", str(exc))
            return
        self.reload()

    def _on_export(self) -> None:
        """SELECT de las muestras de la sesión seleccionada y guardado en CSV."""
        row = self._selected_row()
        if row is None:
            return
        default = Path.home() / f"sesion_{row['id_sesion']}_ecg.csv"
        path, _ = QFileDialog.getSaveFileName(
            self, "Exportar señal de la sesión", str(default), "CSV (*.csv)")
        if not path:
            return
        try:
            samples = self._db.get_session_samples(row["id_sesion"], self._user.id_usuario)
        except DatabaseError as exc:
            QMessageBox.critical(self, "Exportar", str(exc))
            return
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["timestamp", "ecg_original", "ecg_filtrada"])
            for ts, raw, filt in samples:
                w.writerow([ts.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3], raw, filt])
        QMessageBox.information(
            self, "Exportar", f"Se exportaron {len(samples)} muestras a:\n{path}")
