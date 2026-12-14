#include <math.h>
#include "mecanumDrive.h"

MecanumDrive::MecanumDrive() {
  deadbandThreshold = 0.01f;
}

void MecanumDrive::initializeMotors() {
  // Configura todos los pines de los L298N como salidas digitales/PWM
  pinMode(motorFlIn1Pin, OUTPUT);
  pinMode(motorFlIn2Pin, OUTPUT);
  pinMode(motorFrIn1Pin, OUTPUT);
  pinMode(motorFrIn2Pin, OUTPUT);
  pinMode(motorRlIn1Pin, OUTPUT);
  pinMode(motorRlIn2Pin, OUTPUT);
  pinMode(motorRrIn1Pin, OUTPUT);
  pinMode(motorRrIn2Pin, OUTPUT);

  stopMotors();
}

void MecanumDrive::setMotion(float vx, float vy, float omega) {
  // Declaración de variables locales al inicio del contexto
  float vFl = vx + vy + omega;
  float vFr = vx - vy - omega;
  float vRl = vx - vy + omega;
  float vRr = vx + vy - omega;
  float maxVal = fmaxf(fabsf(vFl), fmaxf(fabsf(vFr), fmaxf(fabsf(vRl), fabsf(vRr))));
  int pwmFl = 0;
  int pwmFr = 0;
  int pwmRl = 0;
  int pwmRr = 0;

  // Normaliza para que ninguna rueda supere el rango [-1.0, 1.0]
  if (maxVal > 1.0f) {
    vFl /= maxVal;
    vFr /= maxVal;
    vRl /= maxVal;
    vRr /= maxVal;
  }

  // Convierte cada velocidad normalizada al rango PWM de prueba
  pwmFl = (int)(fabsf(vFl) * testMotorPwm);
  pwmFr = (int)(fabsf(vFr) * testMotorPwm);
  pwmRl = (int)(fabsf(vRl) * testMotorPwm);
  pwmRr = (int)(fabsf(vRr) * testMotorPwm);

  // Motor FL (Delantero Izquierdo)
  if (vFl > deadbandThreshold) {
    analogWrite(motorFlIn1Pin, pwmFl);
    analogWrite(motorFlIn2Pin, 0);
  } else if (vFl < -deadbandThreshold) {
    analogWrite(motorFlIn1Pin, 0);
    analogWrite(motorFlIn2Pin, pwmFl);
  } else {
    analogWrite(motorFlIn1Pin, 0);
    analogWrite(motorFlIn2Pin, 0);
  }

  // Motor FR (Delantero Derecho)
  if (vFr > deadbandThreshold) {
    analogWrite(motorFrIn1Pin, pwmFr);
    analogWrite(motorFrIn2Pin, 0);
  } else if (vFr < -deadbandThreshold) {
    analogWrite(motorFrIn1Pin, 0);
    analogWrite(motorFrIn2Pin, pwmFr);
  } else {
    analogWrite(motorFrIn1Pin, 0);
    analogWrite(motorFrIn2Pin, 0);
  }

  // Motor RL (Trasero Izquierdo)
  if (vRl > deadbandThreshold) {
    analogWrite(motorRlIn1Pin, pwmRl);
    analogWrite(motorRlIn2Pin, 0);
  } else if (vRl < -deadbandThreshold) {
    analogWrite(motorRlIn1Pin, 0);
    analogWrite(motorRlIn2Pin, pwmRl);
  } else {
    analogWrite(motorRlIn1Pin, 0);
    analogWrite(motorRlIn2Pin, 0);
  }

  // Motor RR (Trasero Derecho)
  if (vRr > deadbandThreshold) {
    analogWrite(motorRrIn1Pin, pwmRr);
    analogWrite(motorRrIn2Pin, 0);
  } else if (vRr < -deadbandThreshold) {
    analogWrite(motorRrIn1Pin, 0);
    analogWrite(motorRrIn2Pin, pwmRr);
  } else {
    analogWrite(motorRrIn1Pin, 0);
    analogWrite(motorRrIn2Pin, 0);
  }
}

void MecanumDrive::stopMotors() {
  // Pone todas las salidas a 0 para frenar los 4 motores
  analogWrite(motorFlIn1Pin, 0);
  analogWrite(motorFlIn2Pin, 0);
  analogWrite(motorFrIn1Pin, 0);
  analogWrite(motorFrIn2Pin, 0);
  analogWrite(motorRlIn1Pin, 0);
  analogWrite(motorRlIn2Pin, 0);
  analogWrite(motorRrIn1Pin, 0);
  analogWrite(motorRrIn2Pin, 0);
}