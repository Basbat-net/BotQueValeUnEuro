#ifndef ODOMETRY_CONFIG_H
#define ODOMETRY_CONFIG_H

// Parámetros de las ruedas (100 mm) y encoders del Pololu 4752 (reductora 30:1)
const float wheelDiameterMm = 100.0f;
const float wheelCircumferenceMm = 314.15926f;
const float countsPerWheelRev = 480.0f; // 1920 CPR / 4 (decodificación 1x por flanco de subida)
const float mmPerTick = wheelCircumferenceMm / countsPerWheelRev;

// Mitad de las medidas del chasis provisionales (actualizar al medir el robot real)
const float chassisHalfLengthMm = 120.0f; // Mitad de la distancia entre ejes delantero y trasero
const float chassisHalfWidthMm = 120.0f;  // Mitad de la distancia entre ruedas izquierda y derecha
const float chassisGeometryFactor = chassisHalfLengthMm + chassisHalfWidthMm;

// Intervalos de muestreo sin bloqueo y configuración del puerto serie
const unsigned long updateIntervalMs = 20;
const unsigned long printIntervalMs = 200;
const long serialBaudRate = 115200;
const float radToDegFactor = 57.29578f;

// Pines GPIO seguros del ESP32 para los 4 encoders en cuadratura
const int frontLeftPinA = 32;
const int frontLeftPinB = 33;
const int frontRightPinA = 25;
const int frontRightPinB = 26;
const int rearLeftPinA = 27;
const int rearLeftPinB = 14;
const int rearRightPinA = 18;
const int rearRightPinB = 19;

// Posición 2D relativa al origen inicial (+X adelante, +Y derecha, +ángulo horario)
struct RobotPose {
  float posXMm;
  float posYMm;
  float headingRad;
};

// Conteo bruto de pulsos de encoder para las cuatro ruedas
struct WheelCounts {
  long frontLeft;
  long frontRight;
  long rearLeft;
  long rearRight;
};

#endif