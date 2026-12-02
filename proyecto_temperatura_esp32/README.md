# Monitor de Temperatura con ESP32 + Potenciómetro y Filtro de Kalman

Aplicación de escritorio profesional en **Python + PyQt6**, con arquitectura **orientada a objetos**, para **adquirir, filtrar, visualizar y registrar en tiempo real** una temperatura de **0 a 100 °C**. La señal se genera con un **potenciómetro** conectado a una placa **ESP32** (funciona como un sensor de temperatura simulado: girar la perilla = subir o bajar la temperatura). Incluye **inicio de sesión de usuarios** y registro de la información en una **base de datos MySQL** administrada con **phpMyAdmin**.

---

## Objetivo

Recibir lecturas de temperatura desde el ESP32 (10 por segundo), suavizar el ruido y los picos falsos con un **Filtro de Kalman** con parámetros **Q y R ajustables**, mostrar la señal original y la filtrada en una gráfica interactiva, calcular métricas en vivo y guardar todo en **CSV** y en la **base de datos**.

---

## Funcionamiento general

1. El **potenciómetro** entrega un voltaje de 0 a 3.3 V según la posición de la perilla.
2. El **ESP32** lo lee con su ADC de 12 bits (0-4095), promedia 16 lecturas y lo convierte a temperatura:
   `temperatura_°C = (ADC / 4095) × 100` → perilla al mínimo = **0 °C**, al máximo = **100 °C**.
3. El ESP32 envía por USB un valor por línea con 2 decimales (por ejemplo `24.35`), 10 veces por segundo.
4. `SerialManager` (`serial_manager.py`) recibe los datos en un hilo `QThread`, valida que sean números entre 0 y 100 °C y detecta desconexiones inesperadas.
5. `KalmanFilter1D` (`kalman_filter.py`) filtra cada muestra en tiempo real.
6. `TemperaturePlotWidget` (`plotting.py`) grafica la temperatura original (azul) y la filtrada (roja).
7. `DataLogger` (`data_logger.py`) guarda cada muestra en `datos/temperaturas.csv` y calcula mínimo, máximo y promedio.
8. `DatabaseManager` (`database.py`) valida el login y, en cada adquisición, crea una **sesión**; `MeasurementDbWriter` guarda las **mediciones** por lotes en segundo plano.
9. `SimulatedSensorManager` (`sensor_simulator.py`) genera temperaturas con ruido y picos configurables para pruebas sin hardware (función adicional; la adquisición real con el ESP32 funciona de forma independiente).

---

## Componentes electrónicos

- 1 × Placa ESP32 DevKit (clásica, 30 o 38 pines).
- 1 × Potenciómetro de 10 kΩ (sirve cualquiera entre 1 kΩ y 100 kΩ).
- 3 × cables jumper (o protoboard).
- 1 × Cable USB de datos.

### Conexiones potenciómetro → ESP32

| Potenciómetro | ESP32 | Nota |
|---|---|---|
| Pin 1 (extremo) | **3V3** | **Nunca a 5 V ni a VIN** (el ADC soporta máx. 3.3 V) |
| Pin 2 (centro / cursor) | **GPIO 34** | Entrada analógica del ADC1 |
| Pin 3 (extremo) | **GND** | Tierra |

**No lleva resistencias.** Si inviertes los extremos (pin 1 a GND y pin 3 a 3V3) solo cambia el sentido de giro.
Opcional: un capacitor cerámico de 100 nF (104) entre el cursor y GND estabiliza la lectura.

---

## Requisitos

- **Python 3.10 o superior** (marcar "Add Python to PATH" al instalarlo).
- **XAMPP** (MySQL/MariaDB + phpMyAdmin).
- **Arduino IDE 2.x** con el paquete **esp32 by Espressif Systems**.
- Driver USB de la placa si Windows no la reconoce: **CP210x** o **CH340**.
- Dependencias de Python (en `requirements.txt`): `PyQt6`, `pyqtgraph`, `pyserial`, `numpy`, `mysql-connector-python`, `bcrypt`.

---

## Instalación paso a paso

### 1. Entorno virtual y dependencias (solo la primera vez)

Abre una terminal en la carpeta raíz del proyecto (donde está `requirements.txt`).

**En PowerShell** (la línea empieza con `PS`):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

**En CMD / Símbolo del sistema:**

```cmd
python -m venv .venv
.venv\Scripts\activate.bat
python -m pip install -r requirements.txt
```

> Si Windows pregunta "con qué aplicación abrir el archivo .ps1", estás en CMD: cierra esa ventana sin elegir nada y usa `activate.bat`.
> El `.venv` **no se comparte ni se sube a GitHub**: cada computadora crea el suyo.

### 2. Base de datos (solo la primera vez)

1. Abre el **XAMPP Control Panel** e inicia **Apache** y **MySQL**.
2. Entra a `http://localhost/phpmyadmin`.
3. Pestaña **Importar** → selecciona [`docs/base_datos/temperatura_db.sql`](docs/base_datos/temperatura_db.sql) → **Importar**.

| Tabla / vista | Contenido |
|---|---|
| `usuarios` | Cuentas del sistema (contraseña como hash **bcrypt**, `nombre_usuario` único). |
| `sesiones` | Cada adquisición: usuario, fuente (`esp32`/`simulador`), puerto, baudrate, Q y R iniciales, inicio, fin y notas. |
| `mediciones` | Cada muestra: `marca_tiempo`, `temperatura_original`, `temperatura_kalman` (°C, entre 0 y 100). |
| `v_resumen_sesiones` | Vista con total, mínimo, máximo y promedio de cada sesión. |

`mediciones` usa `ON DELETE CASCADE`: al borrar una sesión se borran sus mediciones.

> ⚠️ El script **borra `temperatura_db` si ya existe**. No lo vuelvas a importar si ya tienes datos.

Si tu MySQL usa contraseña u otro usuario, defínelo antes de ejecutar (PowerShell):

```powershell
$env:TEMP_DB_USER = "root"
$env:TEMP_DB_PASSWORD = "tu_contraseña"
```

**Respaldo para la entrega:** en phpMyAdmin selecciona `temperatura_db` → **Exportar** → **Personalizado** → marca "Añadir sentencia CREATE DATABASE / USE" → formato **SQL** → **Exportar**.

### 3. Cargar el programa en el ESP32

1. Abre [esp32/temperatura_esp32/temperatura_esp32.ino](esp32/temperatura_esp32/temperatura_esp32.ino) en Arduino IDE.
2. **Herramientas → Placa → esp32 → ESP32 Dev Module**.
3. Selecciona el puerto y presiona **Subir**. Si se queda en `Connecting....`, mantén presionado **BOOT** hasta que empiece a cargar.
4. *(Opcional)* Abre **Herramientas → Serial Plotter** a **115200** y gira la perilla: debe moverse entre 0 y 100. **Ciérralo** antes de usar la aplicación.

### 4. Probar la comunicación serial (antes de la interfaz)

Con el `.venv` activo (cambia `COM5` por tu puerto):

```powershell
python python/serial_manager.py COM5 115200
```

Deben aparecer líneas como `Muestra #01: 24.35 °C`.

### 5. Ejecutar la aplicación

```powershell
python python/main.py
```

1. Aparece la ventana de **acceso** con un termómetro animado. La primera vez presiona **Regístrate** y crea tu cuenta.
2. Inicia sesión (el ojo muestra/oculta la contraseña; **Recordar usuario** lo deja escrito; el indicador superior muestra si la BD está conectada).
3. Se abre la ventana principal.

Sin activar el entorno (funciona en CMD y PowerShell): `.venv\Scripts\python.exe python\main.py`
Para probar sin base de datos (desarrollo): `python python/main.py --sin-bd`

**Las siguientes veces:** enciende MySQL en XAMPP → abre la terminal en la carpeta → activa el `.venv` → `python python/main.py`.

---

## Guía de la interfaz

1. **Panel izquierdo (Control)**
   - **Usuario y Base de Datos:** **Mi perfil** (modificar nombre y contraseña) e **Historial** (consultar sesiones con muestras, mínimo, máximo y promedio; **editar notas** y **eliminar** sesiones).
   - **Fuente de Datos:** *ESP32 + potenciómetro (serial real)* o *Simulador de sensores* (ruido σ, % de picos falsos y frecuencia ajustables en vivo).
   - **Conexión Serial ESP32:** puerto COM (detección automática), baudrate (115200), **Conectar / Desconectar**.
   - **Control de Adquisición:** **Iniciar** (crea una sesión nueva en la BD) y **Detener** (la cierra).
   - **Filtro de Kalman (Q y R):** **Q** (ruido de proceso) y **R** (ruido de medición) ajustables en tiempo real.
   - **Datos y Exportación:** CSV de la sesión, gráfica en PNG y limpiar.
2. **Panel central (Visualización):** temperatura vs. tiempo. **Azul:** original; **rojo:** Kalman. Zoom, desplazamiento, cursor de inspección y auto-escalado.
3. **Panel derecho (Métricas):** temperatura actual, filtrada, mínima, máxima, promedio y estado de conexión del ESP32.
4. **Panel inferior (Consola):** conexión/desconexión, sesiones en BD, cambios de Q/R, exportaciones y errores.

**Demostración del Kalman:** gira la perilla **rápido** y verás que la curva roja tarda un poco en alcanzar a la azul. Sube **R** o baja **Q** para hacer el efecto más evidente.

---

## Almacenamiento de datos

`datos/temperaturas.csv` con el encabezado exacto:

```csv
timestamp,temperatura_original,temperatura_kalman
2026-11-27 10:32:20.090,24.35,24.35
2026-11-27 10:32:20.190,24.41,24.37
```

---

## Arquitectura y Diagramas Mermaid

Los diagramas completos (flujo, UML de clases, entidad-relación y conexiones) están en [docs/diagramas.md](docs/diagramas.md). Resumen:

```mermaid
flowchart LR
    POT["Potenciómetro"] --> ESP["ESP32<br/>ADC GPIO 34<br/>0 - 100 °C"]
    ESP -->|"USB serial 115200"| SM["SerialManager<br/>QThread"]
    SIM["Simulador"] --> K
    SM --> K["Filtro de Kalman<br/>Q, R"]
    K --> G["Gráfica PyQtGraph"]
    K --> M["Métricas"]
    K --> CSV["CSV"]
    K --> BD[("MySQL temperatura_db")]
```

---

## Estructura del proyecto

```text
proyecto_temperatura_esp32/
├── esp32/
│   └── temperatura_esp32/
│       └── temperatura_esp32.ino   # Firmware: potenciómetro (GPIO 34) -> 0-100 °C
├── python/
│   ├── main.py                 # Punto de entrada: BD -> login -> ventana principal
│   ├── gui.py                  # Interfaz (4 zonas) + integración con la BD
│   ├── serial_manager.py       # Comunicación serial con el ESP32 (QThread)
│   ├── sensor_simulator.py     # Simulador de temperatura
│   ├── kalman_filter.py        # Filtro de Kalman 1D
│   ├── data_logger.py          # CSV automático y estadísticas
│   ├── plotting.py             # Gráfica PyQtGraph
│   ├── database.py             # Conexión/consultas MySQL + escritor por lotes
│   ├── login.py                # Ventana de acceso animada (termómetro)
│   └── user_dialogs.py         # Perfil e historial (consulta y modificación)
├── datos/
│   └── temperaturas.csv
├── docs/
│   ├── diagramas.md
│   └── base_datos/
│       └── temperatura_db.sql  # Script de creación de la base de datos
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
git commit -m "Monitor de temperatura con ESP32, potenciómetro, Kalman y MySQL"
git branch -M main
git remote add origin https://github.com/TU_USUARIO/proyecto_temperatura_esp32.git
git push -u origin main
```

3. Antes del commit revisa con `git status` que **`.venv/` no aparezca** (el `.gitignore` lo excluye).

---

## Solución de problemas

| Problema | Solución |
|---|---|
| "No se pudo conectar con MySQL" | Inicia MySQL en XAMPP y presiona **Reintentar**. |
| "La base de datos 'temperatura_db' no existe" | Importa `docs/base_datos/temperatura_db.sql`. |
| Windows pregunta con qué abrir el `.ps1` | Estás en CMD: usa `.venv\Scripts\activate.bat`. |
| "No module named ..." | Activa el `.venv` o reinstala con `python -m pip install -r requirements.txt`. |
| No aparece el puerto COM | Cable USB de datos, driver CP210x/CH340, cierra el Monitor/Plotter Serie. |
| Siempre marca 0 °C o 100 °C | Revisa que el cursor (pin central) vaya al GPIO 34 y los extremos a 3V3 y GND. |
| La temperatura baja al girar a la derecha | Intercambia los cables de los extremos del potenciómetro. |
