#include <math.h>            // Librería matemática estándar (necesaria para cosf y sinf)
#include "mecanumOdometry.h" // Declaración de la clase MecanumOdometry
#include "encoderCounters.h" // Contadores volátiles y funciones de interrupción (incluido solo aquí)

// Constructor de la clase: pone todos los valores iniciales a cero
MecanumOdometry::MecanumOdometry() {
  currentPose = {0.0f, 0.0f, 0.0f}; // Posición inicial: X=0 mm, Y=0 mm, Ángulo=0 rad
  previousCounts = {0, 0, 0, 0};    // Referencia previa de pulsos en 0 para las 4 ruedas
  lastUpdateMs = 0;                 // Temporizador de cálculo iniciado en 0
  lastPrintMs = 0;                  // Temporizador de impresión iniciado en 0
}

// Prepara el hardware del ESP32 para empezar a recibir señales de los encoders
void MecanumOdometry::initializeEncoders() {
  // Configura los 8 pines (Canales A y B de los 4 motores) como entradas digitales
  pinMode(frontLeftPinA, INPUT);
  pinMode(frontLeftPinB, INPUT);
  pinMode(frontRightPinA, INPUT);
  pinMode(frontRightPinB, INPUT);
  pinMode(rearLeftPinA, INPUT);
  pinMode(rearLeftPinB, INPUT);
  pinMode(rearRightPinA, INPUT);
  pinMode(rearRightPinB, INPUT);

  // Vincula cada pin de Canal A con su función de interrupción (ISR).
  // "digitalPinToInterrupt" traduce el número de GPIO a su canal de interrupción interno.
  // "RISING" indica que la función salte solo cuando la señal pase de LOW (0V) a HIGH (3.3V).
  attachInterrupt(digitalPinToInterrupt(frontLeftPinA), onFrontLeftPulse, RISING);
  attachInterrupt(digitalPinToInterrupt(frontRightPinA), onFrontRightPulse, RISING);
  attachInterrupt(digitalPinToInterrupt(rearLeftPinA), onRearLeftPulse, RISING);
  attachInterrupt(digitalPinToInterrupt(rearRightPinA), onRearRightPulse, RISING);
}

// Toma una "foto" instantánea y coherente de los 4 contadores de pulsos
WheelCounts MecanumOdometry::readEncoderSnapshot() {
  WheelCounts snapshot = {0, 0, 0, 0}; // Estructura local donde guardaremos la copia

  // Desactiva momentáneamente las interrupciones para que ningún encoder modifique
  // un número mientras lo estamos copiando (evita valores corruptos)
  noInterrupts();
  snapshot.frontLeft = frontLeftTicks;   // Copia los pulsos de FL
  snapshot.frontRight = frontRightTicks; // Copia los pulsos de FR
  snapshot.rearLeft = rearLeftTicks;     // Copia los pulsos de RL
  snapshot.rearRight = rearRightTicks;   // Copia los pulsos de RR
  interrupts(); // Reactiva las interrupciones de inmediato (dura apenas microsegundos)

  return snapshot; // Devuelve la copia segura
}

// Calcula cuánto se ha movido el robot desde la última muestra y actualiza la posición global
void MecanumOdometry::updatePose() {
  // Declaración de todas las variables locales al principio de la función (regla del proyecto)
  unsigned long currentTimeMs = millis(); // Lee el tiempo actual en milisegundos desde que se encendió el ESP32
  WheelCounts currentCounts = {0, 0, 0, 0}; // Almacenará la lectura actual de los 4 encoders
  float deltaFlMm = 0.0f;  // Distancia recorrida por la rueda FL en este intervalo (en mm)
  float deltaFrMm = 0.0f;  // Distancia recorrida por la rueda FR en este intervalo (en mm)
  float deltaRlMm = 0.0f;  // Distancia recorrida por la rueda RL en este intervalo (en mm)
  float deltaRrMm = 0.0f;  // Distancia recorrida por la rueda RR en este intervalo (en mm)
  float deltaLocalX = 0.0f; // Avance/retroceso del robot respecto a su propio morro (en mm)
  float deltaLocalY = 0.0f; // Desplazamiento lateral del robot respecto a su propio cuerpo (en mm)
  float deltaTheta = 0.0f;  // Cambio de ángulo (rotación) del robot en este intervalo (en radianes)
  float midHeading = 0.0f;  // Ángulo intermedio durante el movimiento para mejorar la precisión al girar

  // Control de tiempo sin bloqueo (sustituye a delay): si no han pasado 20 ms, sale sin hacer nada
  if (currentTimeMs - lastUpdateMs < updateIntervalMs) {
    return;
  }
  lastUpdateMs = currentTimeMs; // Actualiza la marca de tiempo para el siguiente ciclo de 20 ms

  // Lee el conteo actual de pulsos de las 4 ruedas
  currentCounts = readEncoderSnapshot();

  // Resta el conteo anterior al actual para saber cuántos pulsos hubo en estos 20 ms
  // y multiplica por mmPerTick para pasarlo directamente a milímetros
  deltaFlMm = (currentCounts.frontLeft - previousCounts.frontLeft) * mmPerTick;
  deltaFrMm = (currentCounts.frontRight - previousCounts.frontRight) * mmPerTick;
  deltaRlMm = (currentCounts.rearLeft - previousCounts.rearLeft) * mmPerTick;
  deltaRrMm = (currentCounts.rearRight - previousCounts.rearRight) * mmPerTick;

  // Guarda la lectura actual como "anterior" para el próximo cálculo dentro de 20 ms
  previousCounts = currentCounts;

  // --- CINEMÁTICA DIRECTA DE RUEDAS MECANUM (PATRÓN EN X) ---
  // Avance local: es el promedio (multiplicar por 0.25 es dividir entre 4) de las 4 ruedas
  deltaLocalX = (deltaFlMm + deltaFrMm + deltaRlMm + deltaRrMm) * 0.25f;

  // Desplazamiento lateral local: FL y RR suman hacia la derecha; FR y RL restan
  deltaLocalY = (deltaFlMm - deltaFrMm - deltaRlMm + deltaRrMm) * 0.25f;

  // Rotación en radianes: diferencia entre el lado izquierdo (FL+RL) y el derecho (FR+RR),
  // dividida entre 4 veces el factor geométrico del chasis (Lx + Ly)
  deltaTheta = (deltaFlMm - deltaFrMm + deltaRlMm - deltaRrMm) / (4.0f * chassisGeometryFactor);

  // --- CONVERSIÓN DE EJES LOCALES DEL ROBOT A EJES GLOBALES DEL CAMPO ---
  // Usa el ángulo medio (ángulo actual + la mitad de lo que acaba de girar) para reducir error en curvas
  midHeading = currentPose.headingRad + (deltaTheta * 0.5f);
  
  // Matriz de rotación 2D: proyecta el avance local (deltaLocalX, deltaLocalY) en el plano global (X, Y)
  currentPose.posXMm += (deltaLocalX * cosf(midHeading)) - (deltaLocalY * sinf(midHeading));
  currentPose.posYMm += (deltaLocalX * sinf(midHeading)) + (deltaLocalY * cosf(midHeading));

  // Suma el giro de este intervalo a la orientación total acumulada del robot
  currentPose.headingRad += deltaTheta;
}

// Método getter: permite a cualquier otro módulo consultar la posición actual del robot
RobotPose MecanumOdometry::getCurrentPose() {
  return currentPose; // Devuelve la estructura con posXMm, posYMm y headingRad
}

// Imprime las coordenadas en vivo por el Monitor Serie cada 200 ms
void MecanumOdometry::printLivePose() {
  unsigned long currentTimeMs = millis(); // Lee el tiempo actual en milisegundos
  float headingDeg = 0.0f;                // Variable local para guardar el ángulo convertido a grados

  // Si aún no han pasado 200 ms desde la última impresión, sale para no saturar el puerto serie
  if (currentTimeMs - lastPrintMs < printIntervalMs) {
    return;
  }
  lastPrintMs = currentTimeMs; // Actualiza la marca de tiempo de impresión

  // Convierte el ángulo interno (radianes) a grados para que sea fácil de leer
  headingDeg = currentPose.headingRad * radToDegFactor;

  // Imprime X, Y (con 1 decimal) y el ángulo en grados en una sola línea limpia
  Serial.print("X: "); Serial.print(currentPose.posXMm, 1);
  Serial.print(" mm | Y: "); Serial.print(currentPose.posYMm, 1);
  Serial.print(" mm | Angle: "); Serial.print(headingDeg, 1);
  Serial.println(" deg");
}

// Reinicia la posición a cero (útil antes de empezar una prueba de distancia)
void MecanumOdometry::resetOrigin() {
  // Desactiva interrupciones un instante para poner los 4 contadores volátiles a cero limpiamente
  noInterrupts();
  frontLeftTicks = 0;
  frontRightTicks = 0;
  rearLeftTicks = 0;
  rearRightTicks = 0;
  interrupts(); // Reactiva interrupciones

  // Pone a cero la posición acumulada y la memoria de pulsos anteriores
  currentPose = {0.0f, 0.0f, 0.0f};
  previousCounts = {0, 0, 0, 0};

  // Confirma el reinicio por el Monitor Serie
  Serial.println("Origin reset to (0.0, 0.0, 0.0).");
}