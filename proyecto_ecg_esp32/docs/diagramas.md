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
    SRC -->|"ESP32"| A["Electrodos RA / LA / RL"]
    A --> B["AD8232<br/>Amplificación y filtrado analógico"]
    B --> C["ESP32<br/>ADC 12 bits a 250 Hz (GPIO 34)<br/>LO+ / LO- (GPIO 32 / 33)"]
    C -->|"Serial USB 115200 bps<br/>valor ADC o '!'"| D["SerialManager (QThread)<br/>Validación y bloques de ~40 ms"]
    D -->|"'!' electrodo suelto"| E["Aviso en consola<br/>Hueco en la gráfica"]
    D -->|"Desconexión inesperada"| F["Alerta + cierre de sesión en BD"]
    SRC -->|"Simulador"| SIM["SimulatedSensorManager<br/>ECG sintético + ruido + 60 Hz + deriva"]

    D -->|"Muestras ADC"| G["Conversión ADC a mV"]
    SIM --> G
    G --> H["Filtro notch 60 Hz"]
    H --> I["Pasa-banda Butterworth 0.5-40 Hz"]
    I --> J["Filtro de Kalman (Q, R)"]
    I --> K["Detector de picos R<br/>(Pan-Tompkins simplificado)"]
    K --> L["BPM, intervalo RR, mín / máx"]

    J --> P["EcgPlotWidget (PyQtGraph)<br/>Curva azul original / roja filtrada / picos R"]
    J --> Q["EcgDataLogger<br/>CSV automático"]
    L --> P
    L --> R["Panel de métricas"]
    Q --> W["EcgDbWriter (QThread)<br/>INSERT por lotes en muestras_ecg y latidos"]
```

## 2. Diagrama UML de clases

```mermaid
classDiagram
    class MainWindow {
        -SerialManager _serial_manager
        -SimulatedSensorManager _simulator
        -EcgProcessor _processor
        -EcgDataLogger _data_logger
        -EcgPlotWidget _plot_widget
        -DatabaseManager _db
        -UserAccount _user
        -EcgDbWriter _db_writer
        +closeEvent(event)
    }

    class LoginDialog {
        -DatabaseManager _db
        -EcgAnimationWidget _animation
        +UserAccount authenticated_user
    }

    class EcgAnimationWidget {
        -SyntheticEcgGenerator _gen
        +paintEvent(event)
    }

    class ProfileDialog {
        +guardar_nombre()
        +cambiar_password()
    }

    class SessionHistoryDialog {
        +reload()
        +editar_notas()
        +exportar_senal()
        +eliminar_sesion()
    }

    class SerialManager {
        +connect_device(port, baudrate) bool
        +disconnect_device()
        +start_acquisition() bool
        +stop_acquisition()
    }

    class SerialConnection {
        +list_available_ports() list
        +connect(config)
        +read_line() str
    }

    class EcgLineValidator {
        +parse(raw_line) tuple
    }

    class SimulatedSensorManager {
        +connect_device() bool
        +start_acquisition() bool
        +set_heart_rate(bpm)
        +set_noise(mv)
        +set_mains(mv)
        +set_leads_off(enabled)
    }

    class SyntheticEcgGenerator {
        +float heart_rate_bpm
        +clean_sample(t) float
        +sample(t) int
    }

    class EcgProcessor {
        +process(adc_samples) ProcessedChunk
        +reset()
    }

    class DigitalFilterChain {
        +configure(notch, bandpass, low, high)
        +process(x) ndarray
    }

    class KalmanFilter1D {
        +set_parameters(q, r)
        +update(sample) float
    }

    class RPeakDetector {
        +process_sample(index, x) Beat
        +average_bpm float
    }

    class Beat {
        +int sample_index
        +float rr_ms
        +float bpm
    }

    class EcgPlotWidget {
        +add_chunk(chunk)
        +export_png(path)
    }

    class EcgDataLogger {
        +log_chunk(chunk, avg_bpm) tuple
        +export_csv(path)
        +export_beats_csv(path)
    }

    class DatabaseManager {
        +authenticate(user, password) UserAccount
        +register_user(user, password, name) int
        +update_full_name(id, name)
        +change_password(id, current, new)
        +create_session(user, fuente, q, r, fs, notch, banda) int
        +close_session(id)
        +update_session_notes(id, user, notes)
        +delete_session(id, user)
        +list_sessions(user) list
        +get_session_samples(id, user) list
        +insert_samples(id, rows) int
        +insert_beats(id, rows) int
    }

    class EcgDbWriter {
        +enqueue_samples(rows)
        +enqueue_beats(rows)
        +stop()
    }

    class UserAccount

    MainWindow *-- SerialManager
    MainWindow *-- SimulatedSensorManager
    MainWindow *-- EcgProcessor
    MainWindow *-- EcgDataLogger
    MainWindow *-- EcgPlotWidget
    MainWindow o-- DatabaseManager
    MainWindow o-- UserAccount
    MainWindow *-- EcgDbWriter
    MainWindow ..> ProfileDialog
    MainWindow ..> SessionHistoryDialog
    LoginDialog *-- EcgAnimationWidget
    LoginDialog --> DatabaseManager
    EcgAnimationWidget --> SyntheticEcgGenerator
    SerialManager *-- SerialConnection
    SerialManager ..> EcgLineValidator
    SimulatedSensorManager *-- SyntheticEcgGenerator
    EcgProcessor *-- DigitalFilterChain
    EcgProcessor *-- KalmanFilter1D
    EcgProcessor *-- RPeakDetector
    RPeakDetector ..> Beat
    EcgDbWriter ..> DatabaseManager
    ProfileDialog --> DatabaseManager
    SessionHistoryDialog --> DatabaseManager
```

## 3. Diagrama entidad-relación de la base de datos

```mermaid
erDiagram
    usuarios ||--o{ sesiones : "realiza"
    sesiones ||--o{ muestras_ecg : "contiene"
    sesiones ||--o{ latidos : "detecta"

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
        SMALLINT frecuencia_muestreo_hz
        TINYINT notch_hz
        DECIMAL pasa_banda_bajo_hz
        DECIMAL pasa_banda_alto_hz
        DOUBLE q_inicial
        DOUBLE r_inicial
        DATETIME fecha_inicio
        DATETIME fecha_fin
        VARCHAR notas
    }
    muestras_ecg {
        BIGINT id_muestra PK
        INT id_sesion FK
        DATETIME marca_tiempo
        DECIMAL ecg_original
        DECIMAL ecg_filtrada
    }
    latidos {
        BIGINT id_latido PK
        INT id_sesion FK
        DATETIME marca_tiempo
        DECIMAL intervalo_rr_ms
        DECIMAL bpm
    }
```

## 4. Diagrama de conexiones (AD8232 → ESP32)

```mermaid
flowchart LR
    subgraph AD["Módulo AD8232"]
        V["3.3V"]
        G["GND"]
        O["OUTPUT"]
        LP["LO+"]
        LM["LO-"]
        S["SDN (sin conectar)"]
    end
    subgraph ESP["ESP32 DevKit"]
        E3["3V3"]
        EG["GND"]
        E34["GPIO 34 (ADC1)"]
        E32["GPIO 32"]
        E33["GPIO 33"]
    end
    V --- E3
    G --- EG
    O --- E34
    LP --- E32
    LM --- E33
    subgraph CU["Cable de electrodos"]
        RA["Rojo - RA: derecho"]
        LA["Amarillo - LA: izquierdo"]
        RL["Verde - RL: referencia"]
    end
    CU --- AD
```
