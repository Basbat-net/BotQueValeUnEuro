#ifndef MECANUM_DRIVE_H
#define MECANUM_DRIVE_H

#include <Arduino.h>

// Pines de salida del ESP32 hacia los dos drivers L298N (jumpers ENA y ENB puestos)
const int motorFlIn1Pin = 23; // Delantero Izquierdo - IN1
const int motorFlIn2Pin = 22; // Delantero Izquierdo - IN2
const int motorFrIn1Pin = 21; // Trasero izquierdo   - IN3
const int motorFrIn2Pin = 15; // Trasero izquierdo   - IN4
const int motorRlIn1Pin = 12; // Delantero derecho   - IN1
const int motorRlIn2Pin = 34;  // Delantero derecho   - IN2
const int motorRrIn1Pin = 35;  // Trasero Derecho     - IN3  Aqui hay fallo
const int motorRrIn2Pin = 13; // Trasero Derecho     - IN4

// Potencia PWM de prueba (de 0 a 255). 140 es seguro para pruebas en banco con L298N
const int testMotorPwm = 50;

// Gestiona la cinemática inversa Mecanum y el control PWM de los 4 motores
class MecanumDrive {
  private:
    float deadbandThreshold; // Umbral mínimo para considerar velocidad cero

  public:
    // Constructor: inicializa el umbral de parada
    MecanumDrive();

    // Configura los 8 pines de los L298N como salidas y detiene los motores
    void initializeMotors();

    // Calcula las velocidades Mecanum (Vx, Vy, omega entre -1.0 y 1.0) y mueve los 4 motores
    void setMotion(float vx, float vy, float omega);

    // Detiene los 4 motores inmediatamente
    void stopMotors();
};

#endif