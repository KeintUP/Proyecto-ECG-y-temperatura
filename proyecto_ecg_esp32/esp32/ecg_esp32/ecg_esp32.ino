/**
 * @file ecg_esp32.ino
 * @brief Adquisición de ECG con el módulo AD8232 y una placa ESP32 (DevKit clásico).
 *
 * Funcionamiento:
 *   - Toma una muestra del AD8232 cada 4 ms (250 muestras por segundo) con un
 *     temporizador basado en micros(), para que el periodo sea constante.
 *   - Revisa los pines LO+ y LO- del AD8232: si alguno está en ALTO, un electrodo
 *     está suelto y se envía "!" en lugar del valor.
 *   - Envía por serial USB un valor por línea (lectura del ADC de 12 bits, 0 a 4095).
 *
 * Ejemplo de datos enviados:
 *     2051
 *     2063
 *     2398      <- complejo QRS
 *     !         <- electrodo desconectado
 *
 * Conexiones AD8232 -> ESP32 (DevKit clásico):
 *   - 3.3V   -> 3V3        (¡NO a 5 V! así la salida nunca supera 3.3 V)
 *   - GND    -> GND
 *   - OUTPUT -> GPIO 34    (entrada analógica del ADC1)
 *   - LO+    -> GPIO 32
 *   - LO-    -> GPIO 33
 *   - SDN    -> sin conectar (el módulo queda siempre encendido)
 *
 * Electrodos (cable de 3 puntas):
 *   - Rojo     (RA): brazo / pecho derecho
 *   - Amarillo (LA): brazo / pecho izquierdo
 *   - Verde    (RL): pierna derecha o abdomen bajo derecho (referencia)
 *
 * Si cableas otros pines, cámbialos en las constantes de abajo.
 * Usa pines del ADC1 (32-39) para la salida analógica: los del ADC2 fallan con WiFi.
 */

#include <Arduino.h>

// ------------------------- Configuración de pines -------------------------
constexpr uint8_t ECG_OUTPUT_PIN = 34;   // OUTPUT del AD8232
constexpr uint8_t LO_PLUS_PIN    = 32;   // LO+ del AD8232
constexpr uint8_t LO_MINUS_PIN   = 33;   // LO- del AD8232

// ------------------------- Configuración de muestreo ----------------------
constexpr unsigned long SERIAL_BAUDRATE   = 115200;
constexpr unsigned long SAMPLE_RATE_HZ    = 250;                       // muestras por segundo
constexpr unsigned long SAMPLE_PERIOD_US  = 1000000UL / SAMPLE_RATE_HZ; // 4000 us

unsigned long nextSampleUs = 0;

/**
 * @brief Indica si algún electrodo está suelto (LO+ o LO- en ALTO).
 */
bool electrodosDesconectados() {
    return digitalRead(LO_PLUS_PIN) == HIGH || digitalRead(LO_MINUS_PIN) == HIGH;
}

void setup() {
    Serial.begin(SERIAL_BAUDRATE);

    pinMode(LO_PLUS_PIN, INPUT);
    pinMode(LO_MINUS_PIN, INPUT);

    analogReadResolution(12);                          // 0 .. 4095
    analogSetPinAttenuation(ECG_OUTPUT_PIN, ADC_11db); // rango de entrada ~0 a 3.3 V

    delay(500);
    nextSampleUs = micros();
}

void loop() {
    // Espera activa hasta el siguiente instante de muestreo (periodo fijo de 4 ms)
    if ((long)(micros() - nextSampleUs) < 0) {
        return;
    }
    nextSampleUs += SAMPLE_PERIOD_US;

    if (electrodosDesconectados()) {
        Serial.println('!');
    } else {
        Serial.println(analogRead(ECG_OUTPUT_PIN));
    }
}
