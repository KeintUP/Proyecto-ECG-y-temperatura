# Diagramas de Arquitectura y Flujo

## 1. Diagrama de flujo del sistema

```mermaid
flowchart TD
    START(["Inicio: python main.py"]) --> DB{"¿Conexión a MySQL<br/>(XAMPP) correcta?"}
    DB -->|"No"| RETRY["Mensaje de error<br/>Reintentar / Salir"]
    RETRY --> DB
    DB -->|"Sí"| LOGIN["LoginDialog<br/>Usuario y contraseña"]
    LOGIN --> AUTH{"¿Credenciales válidas?<br/>(SELECT en usuarios + bcrypt)"}
    AUTH -->|"No"| LOGIN
    AUTH -->|"Sí"| MAIN["MainWindow"]

    MAIN --> SRC{"Fuente de datos"}
    SRC -->|"ESP32"| A["Potenciómetro 10 kΩ<br/>Voltaje 0 - 3.3 V"]
    A --> B["ESP32 (ADC GPIO 34)<br/>Conversión a 0 - 100 °C"]
    B -->|"Serial USB 115200 bps"| C["SerialManager<br/>(Hilo QThread)"]
    C --> D{"¿Puerto conectado y datos válidos?"}
    D -->|"Desconexión inesperada"| E["Alerta en consola<br/>Cierre de sesión en BD"]
    D -->|"Trama inválida / fuera de rango"| F["Descartar muestra<br/>Registrar advertencia"]
    SRC -->|"Simulador"| SIM["SimulatedSensorManager<br/>Temperatura + ruido + picos (QThread)"]

    D -->|"Temperatura válida (°C)"| G["KalmanFilter1D<br/>Predicción y corrección (Q, R)"]
    SIM --> G
    G --> H["TemperaturePlotWidget (PyQtGraph)<br/>Curva azul y curva roja"]
    G --> I["DataLogger<br/>CSV automático + métricas"]
    G --> J["MeasurementDbWriter (QThread)<br/>INSERT por lotes en mediciones"]

    START_ACQ["Iniciar adquisición"] -.->|"INSERT en sesiones"| J
    STOP_ACQ["Detener adquisición"] -.->|"UPDATE fecha_fin"| J
```

## 2. Diagrama UML de clases (Arquitectura OOP)

```mermaid
classDiagram
    class MainWindow {
        -SerialManager _serial_manager
        -SimulatedSensorManager _simulator
        -KalmanFilter1D _kalman
        -DataLogger _data_logger
        -TemperaturePlotWidget _plot_widget
        -DatabaseManager _db
        -UserAccount _user
        -MeasurementDbWriter _db_writer
        -int _session_id
        +closeEvent(event)
    }

    class LoginDialog {
        -DatabaseManager _db
        -ThermometerAnimationWidget _animation
        +UserAccount authenticated_user
    }

    class ThermometerAnimationWidget {
        +paintEvent(event)
    }

    class ProfileDialog {
        +guardar_nombre()
        +cambiar_password()
    }

    class SessionHistoryDialog {
        +reload()
        +editar_notas()
        +eliminar_sesion()
    }

    class SerialManager {
        +connect_device(port, baudrate) bool
        +disconnect_device()
        +start_acquisition() bool
        +stop_acquisition()
    }

    class SimulatedSensorManager {
        -TemperatureSignalGenerator _generator
        +connect_device() bool
        +disconnect_device()
        +start_acquisition() bool
        +stop_acquisition()
        +set_noise_std(c)
        +set_spike_probability(p)
    }

    class TemperatureSignalGenerator {
        +float noise_std_cm
        +float spike_probability
        +sample(t) float
    }

    class SerialConnection {
        +list_available_ports() list
        +connect(config)
        +read_next_temperature() tuple
    }

    class TemperatureValidator {
        +parse(raw_line) tuple
    }

    class KalmanFilter1D {
        +set_parameters(q, r)
        +update(measurement_c) float
        +reset()
    }

    class TemperaturePlotWidget {
        +add_sample(raw_c, kalman_c) float
        +export_png(file_path) Path
    }

    class DataLogger {
        +log_measurement(raw_c, kalman_c) tuple
        +export_csv(destination_path) Path
    }

    class SessionStatisticsTracker {
        +update(raw_c, kalman_c) TemperatureStatistics
    }

    class DatabaseManager {
        -DatabaseConfig config
        +connect()
        +authenticate(user, password) UserAccount
        +register_user(user, password, name) int
        +update_full_name(id, name)
        +change_password(id, current, new)
        +create_session(user, fuente, q, r) int
        +close_session(id)
        +update_session_notes(id, user, notes)
        +delete_session(id, user)
        +list_sessions(user) list
        +insert_measurements(id, rows) int
    }

    class MeasurementDbWriter {
        +enqueue(ts, raw, kalman)
        +stop()
        +run()
    }

    class DatabaseConfig
    class UserAccount

    MainWindow *-- SerialManager
    MainWindow *-- SimulatedSensorManager
    MainWindow *-- KalmanFilter1D
    MainWindow *-- DataLogger
    MainWindow *-- TemperaturePlotWidget
    MainWindow o-- DatabaseManager
    MainWindow o-- UserAccount
    MainWindow *-- MeasurementDbWriter
    MainWindow ..> ProfileDialog
    MainWindow ..> SessionHistoryDialog
    LoginDialog *-- ThermometerAnimationWidget
    LoginDialog --> DatabaseManager
    LoginDialog ..> UserAccount
    SerialManager *-- SerialConnection
    SerialConnection *-- TemperatureValidator
    SimulatedSensorManager *-- TemperatureSignalGenerator
    DataLogger *-- SessionStatisticsTracker
    DatabaseManager *-- DatabaseConfig
    MeasurementDbWriter ..> DatabaseManager
    ProfileDialog --> DatabaseManager
    SessionHistoryDialog --> DatabaseManager
```

## 3. Diagrama entidad-relación de la base de datos

```mermaid
erDiagram
    usuarios ||--o{ sesiones : "realiza"
    sesiones ||--o{ mediciones : "contiene"

    usuarios {
        INT id_usuario PK
        VARCHAR nombre_usuario UK
        CHAR password_hash
        VARCHAR nombre_completo
        DATETIME fecha_registro
        DATETIME ultimo_acceso
    }
    sesiones {
        INT id_sesion PK
        INT id_usuario FK
        ENUM fuente
        VARCHAR puerto
        INT baudrate
        DOUBLE q_inicial
        DOUBLE r_inicial
        DATETIME fecha_inicio
        DATETIME fecha_fin
        VARCHAR notas
    }
    mediciones {
        BIGINT id_medicion PK
        INT id_sesion FK
        DATETIME marca_tiempo
        DECIMAL temperatura_original
        DECIMAL temperatura_kalman
    }
```

## 4. Diagrama de conexiones (potenciómetro → ESP32)

```mermaid
flowchart LR
    subgraph POT["Potenciómetro 10 kΩ"]
        P1["Pin 1 (extremo)"]
        P2["Pin 2 (cursor, centro)"]
        P3["Pin 3 (extremo)"]
    end
    subgraph ESP["ESP32 DevKit"]
        E3["3V3"]
        E34["GPIO 34 (ADC1)"]
        EG["GND"]
    end
    P1 --- E3
    P2 --- E34
    P3 --- EG
```

Conversión en el firmware: `temperatura_°C = 0 + (ADC / 4095) × 100` (perilla al mínimo = 0 °C, al máximo = 100 °C).
