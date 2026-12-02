# Monitor de ECG con ESP32 + AD8232, Filtros Digitales y Filtro de Kalman

Aplicación de escritorio profesional en **Python + PyQt6**, con arquitectura **orientada a objetos**, para **adquirir, filtrar, visualizar y registrar en tiempo real** la señal de un electrocardiograma (ECG) obtenida con el módulo **AD8232** conectado a una placa **ESP32**. Incluye **inicio de sesión de usuarios** y registro de la información en una **base de datos MySQL** administrada con **phpMyAdmin**.

> ⚠️ **Aviso:** este proyecto es una herramienta **académica**. **No es un dispositivo médico** y no debe usarse para diagnóstico. Mientras los electrodos estén colocados en una persona, **desconecta la laptop del cargador** (trabaja con batería) y nunca conectes el circuito a la red eléctrica.

---

## Objetivo

Capturar la señal de ECG a **250 muestras por segundo**, eliminar la interferencia de la red eléctrica (60 Hz), la deriva de la línea base y el ruido de alta frecuencia mediante **filtros digitales y un Filtro de Kalman**, detectar cada **latido (pico R)** para calcular la **frecuencia cardiaca (BPM)**, mostrar la señal original y la filtrada en una gráfica interactiva, y guardar todo en **CSV** y en la **base de datos**.

---

## Funcionamiento general

1. Tres electrodos (RA, LA y RL) captan la actividad eléctrica del corazón.
2. El **AD8232** amplifica la señal (≈1100 veces) y la centra en ≈1.65 V. Sus salidas **LO+ / LO-** indican si algún electrodo está suelto.
3. El **ESP32** lee el ADC de 12 bits cada 4 ms (250 Hz) y envía por USB un valor por línea (0-4095), o `!` si un electrodo está suelto.
4. `SerialManager` (`serial_manager.py`) recibe los datos en un hilo `QThread`, los valida y los entrega a la interfaz en bloques de ~40 ms.
5. `EcgProcessor` (`ecg_processing.py`) convierte a mV y aplica: **notch 60 Hz → pasa-banda 0.5-40 Hz → Kalman**. En paralelo, `RPeakDetector` detecta los picos R y calcula **intervalo RR y BPM**.
6. `EcgPlotWidget` (`plotting.py`) grafica la señal original (azul), la filtrada (roja) y los picos R (amarillo).
7. `EcgDataLogger` (`data_logger.py`) guarda cada muestra en `datos/registros_ecg.csv`.
8. `DatabaseManager` (`database.py`) valida el login y, en cada adquisición, crea una **sesión**; `EcgDbWriter` guarda en segundo plano las **muestras** y los **latidos**.
9. `SimulatedSensorManager` (`sensor_simulator.py`) genera un ECG sintético con ruido, interferencia de 60 Hz y deriva configurables para pruebas sin hardware (función adicional; la adquisición real con el ESP32 funciona de forma independiente).

---

## Componentes electrónicos

- 1 × Placa ESP32 DevKit (clásica, 30 o 38 pines).
- 1 × Módulo de ECG **AD8232** (con conector de 3,5 mm para el cable de electrodos).
- 1 × Cable de 3 electrodos (rojo, amarillo, verde).
- Electrodos desechables de gel (Ag/AgCl).
- 5 × cables jumper hembra-hembra (o protoboard).
- 1 × Cable USB de datos.

### Conexiones AD8232 → ESP32

| AD8232 | ESP32 | Nota |
|---|---|---|
| **3.3V** | **3V3** | **No usar 5 V**: así la salida nunca supera 3.3 V |
| **GND** | **GND** | Tierra común |
| **OUTPUT** | **GPIO 34** | Entrada analógica (ADC1) |
| **LO+** | **GPIO 32** | Detección de electrodo suelto |
| **LO-** | **GPIO 33** | Detección de electrodo suelto |
| **SDN** | — | Sin conectar (módulo siempre activo) |

No lleva resistencias ni divisores: todo trabaja a 3.3 V.

### Colocación de los electrodos

| Cable | Electrodo | Posición |
|---|---|---|
| Rojo | **RA** | Debajo de la clavícula derecha (o muñeca derecha) |
| Amarillo | **LA** | Debajo de la clavícula izquierda (o muñeca izquierda) |
| Verde | **RL** | Abdomen bajo del lado derecho (o tobillo derecho) — referencia |

**Consejos para una señal limpia:** limpia la piel con alcohol, usa electrodos nuevos, quédate quieto y relajado, aleja el cable del cargador de la laptop y evita tocar metal.

---

## Requisitos

- **Python 3.10 o superior** (marcar "Add Python to PATH" al instalarlo).
- **XAMPP** (MySQL/MariaDB + phpMyAdmin).
- **Arduino IDE 2.x** con el paquete de placas **esp32 by Espressif Systems**.
- Driver USB de la placa si Windows no la reconoce: **CP210x** (Silicon Labs) o **CH340**, según el chip junto al conector USB.
- Dependencias de Python (en `requirements.txt`): `PyQt6`, `pyqtgraph`, `pyserial`, `numpy`, `scipy`, `mysql-connector-python`, `bcrypt`.

---

## Instalación paso a paso

### 1. Entorno virtual y dependencias (solo la primera vez)

Abre una terminal en la carpeta raíz del proyecto (donde está `requirements.txt`):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Si Windows bloquea la activación ("ejecución de scripts deshabilitada"):

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

> El `.venv` **no se comparte ni se sube a GitHub**: cada computadora crea el suyo con `requirements.txt`.

### 2. Base de datos (solo la primera vez)

1. Abre el **XAMPP Control Panel** e inicia **Apache** y **MySQL**.
2. Entra a `http://localhost/phpmyadmin`.
3. Pestaña **Importar** → selecciona [`docs/base_datos/ecg_db.sql`](docs/base_datos/ecg_db.sql) → **Importar**.

| Tabla / vista | Contenido |
|---|---|
| `usuarios` | Cuentas del sistema (contraseña como hash **bcrypt**, `nombre_usuario` único). |
| `sesiones` | Cada adquisición: usuario, fuente, puerto, frecuencia de muestreo, notch, pasa-banda, Q y R, inicio, fin y notas. |
| `muestras_ecg` | La señal completa: `marca_tiempo`, `ecg_original`, `ecg_filtrada` (mV). |
| `latidos` | Cada pico R: `marca_tiempo`, `intervalo_rr_ms`, `bpm`. |
| `v_resumen_sesiones` | Vista con duración, total de muestras y latidos, BPM promedio/mínimo/máximo por sesión. |

`muestras_ecg` y `latidos` usan `ON DELETE CASCADE`: al borrar una sesión se borran sus datos.

> ⚠️ El script **borra `ecg_db` si ya existe**. No lo vuelvas a importar si ya tienes datos.

Si tu MySQL tiene contraseña u otro usuario, defínelo antes de ejecutar:

```powershell
$env:ECG_DB_USER = "root"
$env:ECG_DB_PASSWORD = "tu_contraseña"
```

**Respaldo para la entrega:** en phpMyAdmin selecciona `ecg_db` → **Exportar** → **Personalizado** → marca "Añadir sentencia CREATE DATABASE / USE" → formato **SQL** → **Exportar**.
A 250 muestras/s se generan **15 000 filas por minuto**; para la demostración bastan sesiones cortas (30 s a 2 min) para que el respaldo no sea enorme.

### 3. Cargar el programa en el ESP32

1. Abre [esp32/ecg_esp32/ecg_esp32.ino](esp32/ecg_esp32/ecg_esp32.ino) en Arduino IDE.
2. **Herramientas → Placa → esp32 → ESP32 Dev Module**.
3. Selecciona el puerto y presiona **Subir**. Si se queda en `Connecting....`, mantén presionado el botón **BOOT** de la placa hasta que empiece a cargar.
4. *(Opcional)* Abre **Herramientas → Serial Plotter** a **115200** para ver el ECG crudo. **Ciérralo** antes de usar la aplicación (si no, ocupa el puerto).

### 4. Probar la comunicación serial (antes de la interfaz)

Con el `.venv` activo (cambia `COM5` por tu puerto):

```powershell
python python/serial_manager.py COM5 115200
```

Debe mostrar unas 750 muestras en 3 s y una frecuencia medida cercana a **250 muestras/s**. Si todas son `!`, revisa los electrodos.

### 5. Ejecutar la aplicación

```powershell
python python/main.py
```

1. Aparece la ventana de **acceso** (monitor de ECG animado). La primera vez presiona **Regístrate** y crea tu cuenta.
2. Inicia sesión (el ojo muestra/oculta la contraseña; **Recordar usuario** lo deja escrito; el indicador superior muestra si la BD está conectada).
3. Se abre la ventana principal.

Para probar sin base de datos (desarrollo): `python python/main.py --sin-bd`

**Las siguientes veces:** enciende MySQL en XAMPP → abre la terminal en la carpeta → `.\.venv\Scripts\Activate.ps1` → `python python/main.py`.

---

## Guía de la interfaz

1. **Panel izquierdo (Control)**
   - **Usuario y Base de Datos:** **Mi perfil** (modificar nombre y contraseña) e **Historial** (consultar sesiones con duración, latidos y BPM; **editar notas**, **exportar la señal de una sesión desde la BD** a CSV y **eliminar** sesiones).
   - **Fuente de Datos:** *ESP32 + AD8232 (serial real)* o *Simulador de ECG*. En el simulador se ajustan en vivo la frecuencia cardiaca, el ruido, la interferencia de 60 Hz, la deriva de la línea base y se puede **simular un electrodo suelto**.
   - **Conexión Serial ESP32:** puerto COM (detección automática), baudrate (115200), **Conectar / Desconectar** e indicador de estado.
   - **Adquisición:** **Iniciar** (crea una sesión nueva en la BD) y **Detener** (la cierra).
   - **Procesamiento de Señal:** notch **60 Hz / 50 Hz / desactivado**, pasa-banda (activar y cortes bajo/alto), **Q y R del Filtro de Kalman**, y **Restablecer filtros**. Todo se aplica en tiempo real.
   - **Visualización y Exportación:** segundos visibles, exportar **señal CSV**, **latidos CSV**, **gráfica PNG** y limpiar.
2. **Panel central (Visualización):** ECG en tiempo real. **Azul:** señal original; **rojo:** filtrada; **amarillo:** picos R. Zoom con la rueda del ratón, arrastre para desplazarse (pausa el seguimiento), cursor de inspección, **Seguir en tiempo real** y **Auto-escalar**.
3. **Panel derecho (Métricas):** frecuencia cardiaca, BPM promedio (8 latidos), BPM mínimo/máximo, intervalo R-R, latidos detectados, ritmo referencial (lento < 60, en rango 60-100, rápido > 100), estado de electrodos y de conexión. Al pie: muestras, ganancia K de Kalman y **frecuencia de muestreo real**.
4. **Panel inferior (Consola):** conexión/desconexión, electrodos sueltos, cambios de filtros, sesiones en BD, exportaciones y errores.

---

## Procesamiento de la señal

| Etapa | Qué hace | Por qué |
|---|---|---|
| ADC → mV | `mV = ADC · 3300 / 4095 − 1650` | Unidades físicas centradas en 0 |
| **Notch 60 Hz** (Q = 30) | Elimina una banda angosta alrededor de 60 Hz | Interferencia de la red eléctrica en México |
| **Pasa-banda 0.5-40 Hz** (Butterworth) | Quita < 0.5 Hz y > 40 Hz | Deriva por respiración/movimiento y ruido muscular |
| **Kalman (Q, R)** | Suavizado final muestra por muestra | Reduce el ruido residual sin el retardo de una media móvil |
| **Detector de picos R** | Derivada → cuadrado → integración 150 ms → umbral adaptativo, refractario 250 ms | Pan-Tompkins simplificado: robusto y en tiempo real |

**Ajuste del Kalman:** Q grande / R pequeño = sigue fielmente el QRS (poco suavizado); Q pequeño / R grande = más suave pero achata y retrasa el QRS. Valores iniciales: **Q = 50, R = 10**.

Los filtros IIR conservan su estado entre bloques, así que filtrar en pedazos equivale a filtrar la señal completa. Cuando un electrodo se suelta, el tiempo sigue avanzando (hueco en la gráfica) y al reconectar se reinician los filtros para evitar transitorios.

---

## Almacenamiento de datos

`datos/registros_ecg.csv` con el encabezado exacto:

```csv
timestamp,ecg_original,ecg_filtrada
2026-11-27 10:15:03.124,59.23,0.00
2026-11-27 10:15:03.128,50.37,-1.03
```

- `timestamp`: fecha y hora con milisegundos (exactamente 4 ms entre muestras).
- `ecg_original` / `ecg_filtrada`: mV en la salida del AD8232.

Desde la interfaz también se exportan la sesión actual (señal), los latidos (`timestamp,intervalo_rr_ms,bpm`) y la gráfica en PNG.

---

## Arquitectura y Diagramas Mermaid

Los diagramas completos (flujo, UML de clases, entidad-relación y conexiones) están en [docs/diagramas.md](docs/diagramas.md). Resumen del flujo:

```mermaid
flowchart LR
    E["Electrodos"] --> AD["AD8232"] --> ESP["ESP32<br/>ADC 250 Hz"]
    ESP -->|"USB serial"| SM["SerialManager<br/>QThread"]
    SIM["Simulador"] --> P
    SM --> P["EcgProcessor<br/>Notch + Pasa-banda + Kalman"]
    P --> DET["Detector R<br/>BPM / RR"]
    P --> G["Gráfica PyQtGraph"]
    P --> CSV["CSV"]
    P --> BD[("MySQL ecg_db")]
    DET --> G
    DET --> BD
```

---

## Estructura del proyecto

```text
proyecto_ecg_esp32/
├── esp32/
│   └── ecg_esp32/
│       └── ecg_esp32.ino        # Firmware: AD8232 a 250 Hz + detección de electrodos
├── python/
│   ├── main.py                  # Punto de entrada: BD -> login -> ventana principal
│   ├── gui.py                   # Interfaz (4 zonas) + integración con la BD
│   ├── serial_manager.py        # Comunicación serial con el ESP32 (QThread)
│   ├── ecg_processing.py        # Notch, pasa-banda, detector de picos R, BPM
│   ├── kalman_filter.py         # Filtro de Kalman 1D
│   ├── sensor_simulator.py      # Simulador de ECG sintético
│   ├── data_logger.py           # CSV automático y estadísticas
│   ├── plotting.py              # Gráfica PyQtGraph
│   ├── database.py              # Conexión/consultas MySQL + escritor por lotes
│   ├── login.py                 # Ventana de acceso animada (login y registro)
│   └── user_dialogs.py          # Perfil e historial (consulta y modificación)
├── datos/
│   └── registros_ecg.csv
├── docs/
│   ├── diagramas.md
│   └── base_datos/
│       └── ecg_db.sql           # Script de creación de la base de datos
├── .gitignore
├── requirements.txt
├── README.md
└── LICENSE
```

---

## Guía de GitHub

1. Crea un repositorio vacío en [github.com/new](https://github.com/new) (sin README ni .gitignore).
2. En la carpeta raíz del proyecto:

```bash
git init
git add .
git commit -m "Monitor de ECG con ESP32, AD8232, filtros digitales, Kalman y MySQL"
git branch -M main
git remote add origin https://github.com/TU_USUARIO/proyecto_ecg_esp32.git
git push -u origin main
```

3. Antes del commit, revisa con `git status` que **`.venv/` no aparezca** (el `.gitignore` lo excluye).
4. Para subir cambios después: `git add .` → `git commit -m "descripción"` → `git push`.

---

## Solución de problemas

| Problema | Solución |
|---|---|
| "No se pudo conectar con MySQL" | Inicia MySQL en XAMPP y presiona **Reintentar**. |
| "La base de datos 'ecg_db' no existe" | Importa `docs/base_datos/ecg_db.sql` en phpMyAdmin. |
| No aparece el puerto COM | Cable USB de datos, driver CP210x/CH340, cierra el Monitor/Plotter Serie. |
| Electrodos "Desconectados" todo el tiempo | Revisa LO+ → GPIO 32, LO- → GPIO 33 y que los 3 electrodos estén pegados. |
| Señal plana en 0 o en 4095 | OUTPUT debe ir al GPIO 34 y el módulo alimentado a 3.3 V. |
| Mucho ruido de 60 Hz | Laptop sin cargador, notch en 60 Hz, cables lejos de otros aparatos. |
| La señal se ve invertida | Intercambia los electrodos RA y LA. |
| No detecta latidos | Espera ~2 s (aprendizaje), quédate quieto, revisa que el QRS se vea claro. |
