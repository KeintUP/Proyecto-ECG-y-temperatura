-- =====================================================================
--  Base de datos: ecg_db
--  Proyecto: Adquisición de ECG con AD8232 + ESP32, filtros digitales y Kalman
--
--  Cómo usarlo:
--    1. Encender Apache y MySQL en XAMPP.
--    2. Abrir http://localhost/phpmyadmin
--    3. Pestaña "Importar" -> seleccionar este archivo -> "Importar".
--
--  Modelo relacional (3FN):
--    usuarios (1) ──< sesiones (N)        un usuario realiza muchas sesiones
--    sesiones (1) ──< muestras_ecg (N)    cada muestra de la señal (250 por segundo)
--    sesiones (1) ──< latidos (N)         cada pico R detectado, con RR y BPM
--
--  ¡CUIDADO! Este script BORRA la base de datos si ya existe.
-- =====================================================================

DROP DATABASE IF EXISTS ecg_db;
CREATE DATABASE ecg_db
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;

USE ecg_db;

-- ---------------------------------------------------------------------
-- usuarios: cuentas del sistema (contraseña guardada como hash bcrypt)
-- ---------------------------------------------------------------------
CREATE TABLE usuarios (
    id_usuario      INT UNSIGNED  NOT NULL AUTO_INCREMENT,
    nombre_usuario  VARCHAR(30)   NOT NULL,
    password_hash   CHAR(60)      NOT NULL,
    nombre_completo VARCHAR(100)  NOT NULL,
    fecha_registro  DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    ultimo_acceso   DATETIME      NULL,
    PRIMARY KEY (id_usuario),
    UNIQUE KEY uq_usuarios_nombre_usuario (nombre_usuario)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- sesiones: cada vez que se presiona "Iniciar adquisición"
-- Guarda la configuración con la que se adquirió la señal.
-- ---------------------------------------------------------------------
CREATE TABLE sesiones (
    id_sesion                INT UNSIGNED      NOT NULL AUTO_INCREMENT,
    id_usuario               INT UNSIGNED      NOT NULL,
    fuente                   ENUM('esp32','simulador') NOT NULL,
    puerto                   VARCHAR(30)       NULL,      -- NULL en simulador
    baudrate                 INT UNSIGNED      NULL,      -- NULL en simulador
    frecuencia_muestreo_hz   SMALLINT UNSIGNED NOT NULL,  -- 250
    notch_hz                 TINYINT UNSIGNED  NULL,      -- 60, 50 o NULL (desactivado)
    pasa_banda_bajo_hz       DECIMAL(5,2)      NULL,      -- NULL si el pasa-banda está apagado
    pasa_banda_alto_hz       DECIMAL(5,2)      NULL,
    q_inicial                DOUBLE            NOT NULL,  -- Kalman: ruido de proceso
    r_inicial                DOUBLE            NOT NULL,  -- Kalman: ruido de medición
    fecha_inicio             DATETIME(3)       NOT NULL,
    fecha_fin                DATETIME(3)       NULL,      -- NULL mientras sigue activa
    notas                    VARCHAR(255)      NULL,
    PRIMARY KEY (id_sesion),
    KEY idx_sesiones_usuario (id_usuario),
    CONSTRAINT fk_sesiones_usuario
        FOREIGN KEY (id_usuario) REFERENCES usuarios (id_usuario)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT chk_sesiones_fs CHECK (frecuencia_muestreo_hz BETWEEN 50 AND 2000),
    CONSTRAINT chk_sesiones_q  CHECK (q_inicial > 0),
    CONSTRAINT chk_sesiones_r  CHECK (r_inicial > 0)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- muestras_ecg: la señal completa (coincide con datos/registros_ecg.csv)
-- ---------------------------------------------------------------------
CREATE TABLE muestras_ecg (
    id_muestra    BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    id_sesion     INT UNSIGNED    NOT NULL,
    marca_tiempo  DATETIME(3)     NOT NULL,      -- con milisegundos
    ecg_original  DECIMAL(7,2)    NOT NULL,      -- mV (salida del AD8232)
    ecg_filtrada  DECIMAL(7,2)    NOT NULL,      -- mV (notch + pasa-banda + Kalman)
    PRIMARY KEY (id_muestra),
    KEY idx_muestras_sesion_tiempo (id_sesion, marca_tiempo),
    CONSTRAINT fk_muestras_sesion
        FOREIGN KEY (id_sesion) REFERENCES sesiones (id_sesion)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT chk_muestras_original CHECK (ecg_original BETWEEN -2000 AND 2000),
    CONSTRAINT chk_muestras_filtrada CHECK (ecg_filtrada BETWEEN -5000 AND 5000)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- latidos: cada pico R detectado por el algoritmo
-- ---------------------------------------------------------------------
CREATE TABLE latidos (
    id_latido        BIGINT UNSIGNED  NOT NULL AUTO_INCREMENT,
    id_sesion        INT UNSIGNED     NOT NULL,
    marca_tiempo     DATETIME(3)      NOT NULL,
    intervalo_rr_ms  DECIMAL(6,1)     NULL,      -- NULL en el primer latido
    bpm              DECIMAL(5,1)     NULL,      -- 60000 / RR
    PRIMARY KEY (id_latido),
    KEY idx_latidos_sesion_tiempo (id_sesion, marca_tiempo),
    CONSTRAINT fk_latidos_sesion
        FOREIGN KEY (id_sesion) REFERENCES sesiones (id_sesion)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT chk_latidos_bpm CHECK (bpm IS NULL OR bpm BETWEEN 20 AND 300)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- Vista: resumen de cada sesión (se calcula al consultarla, sin duplicar datos)
-- ---------------------------------------------------------------------
CREATE VIEW v_resumen_sesiones AS
SELECT
    s.id_sesion,
    s.id_usuario,
    u.nombre_usuario,
    s.fuente,
    s.puerto,
    s.frecuencia_muestreo_hz,
    s.notch_hz,
    s.pasa_banda_bajo_hz,
    s.pasa_banda_alto_hz,
    s.q_inicial,
    s.r_inicial,
    s.fecha_inicio,
    s.fecha_fin,
    s.notas,
    COALESCE(m.total_muestras, 0)                                   AS total_muestras,
    ROUND(COALESCE(m.total_muestras, 0) / s.frecuencia_muestreo_hz, 1) AS duracion_s,
    COALESCE(l.total_latidos, 0)                                    AS total_latidos,
    l.bpm_promedio,
    l.bpm_minimo,
    l.bpm_maximo
FROM sesiones s
JOIN usuarios u ON u.id_usuario = s.id_usuario
LEFT JOIN (
    SELECT id_sesion, COUNT(*) AS total_muestras
    FROM muestras_ecg
    GROUP BY id_sesion
) m ON m.id_sesion = s.id_sesion
LEFT JOIN (
    SELECT id_sesion,
           COUNT(*)            AS total_latidos,
           ROUND(AVG(bpm), 1)  AS bpm_promedio,
           MIN(bpm)            AS bpm_minimo,
           MAX(bpm)            AS bpm_maximo
    FROM latidos
    GROUP BY id_sesion
) l ON l.id_sesion = s.id_sesion;
