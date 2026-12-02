/**
 * @file temperatura_esp32.ino
 * @brief Monitor de temperatura con ESP32 (DevKit clásico) y un potenciómetro.
 *
 * El potenciómetro simula un sensor de temperatura:
 *   - Perilla al mínimo  ->   0.00 °C
 *   - Perilla al máximo  -> 100.00 °C
 * El ESP32 lee el voltaje del cursor con su ADC de 12 bits (0 a 4095), promedia
 * varias lecturas para reducir el ruido, lo convierte linealmente a °C y lo envía
 * por serial USB: un valor por línea, con 2 decimales, 10 veces por segundo.
 *
 * Ejemplo de datos enviados:
 *     24.35
 *     24.41
 *     25.02
 *
 * Conexión (potenciómetro de 10 kOhm, SIN resistencias adicionales):
 *   - Extremo 1           -> 3V3 del ESP32   (¡NUNCA a 5 V ni a VIN!)
 *   - Extremo 2           -> GND
 *   - Cursor (pin central) -> GPIO 34
 *
 * GPIO 34 pertenece al ADC1 (los pines del ADC2 fallan si se activa el WiFi).
 * Si cableas otro pin del ADC1 (32, 33, 35, 36, 39), cámbialo en POT_PIN.
 */

#include <Arduino.h>

// ------------------------- Configuración -------------------------
constexpr uint8_t POT_PIN = 34;                   // Cursor del potenciómetro
constexpr unsigned long SERIAL_BAUDRATE = 115200;
constexpr unsigned int SAMPLE_INTERVAL_MS = 100;  // 10 muestras por segundo
constexpr int ADC_MAX = 4095;                     // ADC de 12 bits
constexpr float TEMP_MIN_C = 0.0f;                // Temperatura con la perilla al mínimo
constexpr float TEMP_MAX_C = 100.0f;              // Temperatura con la perilla al máximo
constexpr int OVERSAMPLES = 16;                   // Lecturas promediadas por muestra

/**
 * @brief Lee el potenciómetro y lo convierte a grados Celsius.
 */
float leerTemperaturaC() {
    long suma = 0;
    for (int i = 0; i < OVERSAMPLES; i++) {
        suma += analogRead(POT_PIN);
    }
    float lectura = static_cast<float>(suma) / OVERSAMPLES;          // 0 .. 4095
    float temperatura = TEMP_MIN_C + (lectura / ADC_MAX) * (TEMP_MAX_C - TEMP_MIN_C);
    return constrain(temperatura, TEMP_MIN_C, TEMP_MAX_C);           // 0 .. 100 °C
}

void setup() {
    Serial.begin(SERIAL_BAUDRATE);
    analogReadResolution(12);
    analogSetPinAttenuation(POT_PIN, ADC_11db);   // rango de entrada completo (~0 a 3.3 V)
    delay(500);
}

void loop() {
    Serial.println(leerTemperaturaC(), 2);
    delay(SAMPLE_INTERVAL_MS);
}
