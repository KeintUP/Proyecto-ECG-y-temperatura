-- =====================================================================
--  Base de datos: temperatura_db
--  Proyecto: Monitor de temperatura con ESP32 + potenciómetro y Filtro de Kalman
--  Asignatura: Bases de Datos (Actividad Integradora Unidad III)
--
--  Cómo usarlo:
--    1. Encender Apache y MySQL en XAMPP.
--    2. Abrir http://localhost/phpmyadmin
--    3. Pestaña "SQL" -> pegar todo este archivo -> "Continuar".
--       (o pestaña "Importar" -> seleccionar este archivo .sql)
--
--  Modelo relacional (3FN):
--    usuarios (1) ──< sesiones (N)      un usuario realiza muchas sesiones
--    sesiones (1) ──< mediciones (N)    una sesión contiene muchas mediciones
-- =====================================================================

DROP DATABASE IF EXISTS temperatura_db;
CREATE DATABASE temperatura_db
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;

USE temperatura_db;

-- ---------------------------------------------------------------------
-- Tabla: usuarios
-- Guarda las cuentas que pueden entrar al sistema.
-- La contraseña NUNCA se guarda en texto plano: se guarda su hash bcrypt.
-- ---------------------------------------------------------------------
CREATE TABLE usuarios (
    id_usuario      INT UNSIGNED  NOT NULL AUTO_INCREMENT,
    nombre_usuario  VARCHAR(30)   NOT NULL,
    password_hash   CHAR(60)      NOT NULL,           -- bcrypt siempre mide 60 caracteres
    nombre_completo VARCHAR(100)  NOT NULL,
    fecha_registro  DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    ultimo_acceso   DATETIME      NULL,
    PRIMARY KEY (id_usuario),
    UNIQUE KEY uq_usuarios_nombre_usuario (nombre_usuario)   -- evita usuarios duplicados
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- Tabla: sesiones
-- Cada vez que el usuario presiona "Iniciar adquisición" se crea una sesión.
-- Guarda quién midió, con qué fuente (ESP32 o simulador) y con qué Q y R.
-- ---------------------------------------------------------------------
CREATE TABLE sesiones (
    id_sesion     INT UNSIGNED  NOT NULL AUTO_INCREMENT,
    id_usuario    INT UNSIGNED  NOT NULL,
    fuente        ENUM('esp32','simulador') NOT NULL,
    puerto        VARCHAR(30)   NULL,                 -- COM3, /dev/ttyUSB0... (NULL en simulador)
    baudrate      INT UNSIGNED  NULL,                 -- NULL en simulador
    q_inicial     DOUBLE        NOT NULL,             -- ruido de proceso al iniciar
    r_inicial     DOUBLE        NOT NULL,             -- ruido de medición al iniciar
    fecha_inicio  DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    fecha_fin     DATETIME(3)   NULL,                 -- NULL mientras la sesión sigue activa
    notas         VARCHAR(255)  NULL,                 -- editable desde la aplicación
    PRIMARY KEY (id_sesion),
    KEY idx_sesiones_usuario (id_usuario),
    CONSTRAINT fk_sesiones_usuario
        FOREIGN KEY (id_usuario) REFERENCES usuarios (id_usuario)
        ON UPDATE CASCADE
        ON DELETE RESTRICT,                           -- no se puede borrar un usuario con sesiones
    CONSTRAINT chk_sesiones_q CHECK (q_inicial > 0),
    CONSTRAINT chk_sesiones_r CHECK (r_inicial > 0)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- Tabla: mediciones
-- Cada muestra recibida: temperatura original y temperatura estimada por Kalman.
-- marca_tiempo coincide con la columna "timestamp" del CSV.
-- ---------------------------------------------------------------------
CREATE TABLE mediciones (
    id_medicion         BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    id_sesion           INT UNSIGNED    NOT NULL,
    marca_tiempo        DATETIME(3)     NOT NULL,     -- con milisegundos
    temperatura_original  DECIMAL(5,2)  NOT NULL,     -- °C
    temperatura_kalman    DECIMAL(7,4)  NOT NULL,     -- °C
    PRIMARY KEY (id_medicion),
    KEY idx_mediciones_sesion_tiempo (id_sesion, marca_tiempo),
    CONSTRAINT fk_mediciones_sesion
        FOREIGN KEY (id_sesion) REFERENCES sesiones (id_sesion)
        ON UPDATE CASCADE
        ON DELETE CASCADE,                            -- al borrar una sesión se borran sus mediciones
    CONSTRAINT chk_mediciones_original CHECK (temperatura_original BETWEEN 0 AND 100),
    CONSTRAINT chk_mediciones_kalman   CHECK (temperatura_kalman   BETWEEN 0 AND 100)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- Vista: v_resumen_sesiones
-- Resumen de cada sesión calculado al momento (no se guardan datos repetidos).
-- La aplicación la usa en la ventana "Historial de sesiones".
-- ---------------------------------------------------------------------
CREATE VIEW v_resumen_sesiones AS
SELECT
    s.id_sesion,
    s.id_usuario,
    u.nombre_usuario,
    s.fuente,
    s.puerto,
    s.baudrate,
    s.q_inicial,
    s.r_inicial,
    s.fecha_inicio,
    s.fecha_fin,
    s.notas,
    COUNT(m.id_medicion)                 AS total_mediciones,
    ROUND(MIN(m.temperatura_original), 2)  AS minimo_c,
    ROUND(MAX(m.temperatura_original), 2)  AS maximo_c,
    ROUND(AVG(m.temperatura_original), 2)  AS promedio_c
FROM sesiones s
JOIN usuarios u        ON u.id_usuario = s.id_usuario
LEFT JOIN mediciones m ON m.id_sesion  = s.id_sesion
GROUP BY s.id_sesion;
