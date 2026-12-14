// Guardas de inclusión para evitar definiciones duplicadas
#ifndef ENCODER_COUNTERS_H
#define ENCODER_COUNTERS_H

#include <Arduino.h>        // Librería base de Arduino (necesaria para digitalRead e IRAM_ATTR)
#include "odometryConfig.h" // Importa los números de pines de los encoders

// Variables globales de conteo de pulsos.
// "volatile" avisa al compilador de que su valor cambia en cualquier instante dentro de una interrupción
// y obliga al procesador a leerlas siempre de la memoria RAM real (sin usar copias en caché).
volatile long frontLeftTicks = 0;  // Contador de pulsos de la rueda Delantera Izquierda
volatile long frontRightTicks = 0; // Contador de pulsos de la rueda Delantera Derecha
volatile long rearLeftTicks = 0;   // Contador de pulsos de la rueda Trasera Izquierda
volatile long rearRightTicks = 0;  // Contador de pulsos de la rueda Trasera Derecha

// Rutina de interrupción (ISR) para el encoder Delantero Izquierdo.
// "IRAM_ATTR" guarda esta función en la memoria RAM rápida del ESP32 para que responda sin retrasos ni cuelgues.
// Se ejecuta automáticamente cada vez que el Canal A sube de 0V a 3.3V (flanco de subida).
void IRAM_ATTR onFrontLeftPulse() {
  // Al leer el Canal B justo cuando sube el Canal A, sabemos en qué sentido gira la rueda
  if (digitalRead(frontLeftPinB) == LOW) {
    frontLeftTicks++; // Si B está en LOW (0V), la rueda gira hacia adelante: sumamos 1 pulso
  } else {
    frontLeftTicks--; // Si B está en HIGH (3.3V), la rueda gira hacia atrás: restamos 1 pulso
  }
}

// Rutina de interrupción (ISR) para el encoder Delantero Derecho
void IRAM_ATTR onFrontRightPulse() {
  if (digitalRead(frontRightPinB) == LOW) {
    frontRightTicks++; // Giro hacia adelante: suma 1
  } else {
    frontRightTicks--; // Giro hacia atrás: resta 1
  }
}

// Rutina de interrupción (ISR) para el encoder Trasero Izquierdo
void IRAM_ATTR onRearLeftPulse() {
  if (digitalRead(rearLeftPinB) == LOW) {
    rearLeftTicks++; // Giro hacia adelante: suma 1
  } else {
    rearLeftTicks--; // Giro hacia atrás: resta 1
  }
}

// Rutina de interrupción (ISR) para el encoder Trasero Derecho
void IRAM_ATTR onRearRightPulse() {
  if (digitalRead(rearRightPinB) == LOW) {
    rearRightTicks++; // Giro hacia adelante: suma 1
  } else {
    rearRightTicks--; // Giro hacia atrás: resta 1
  }
}

#endif // Fin de la guarda de inclusión ENCODER_COUNTERS_H