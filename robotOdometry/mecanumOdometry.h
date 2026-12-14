// Guardas de inclusión
#ifndef MECANUM_ODOMETRY_H
#define MECANUM_ODOMETRY_H

#include <Arduino.h>        // Funciones base de Arduino (Serial, millis, etc.)
#include "odometryConfig.h" // Estructuras RobotPose, WheelCounts y constantes

// Clase principal que encapsula todos los datos y cálculos de la odometría
class MecanumOdometry {
  private:
    // --- ATRIBUTOS INTERNOS (solo accesibles desde dentro de esta clase) ---
    RobotPose currentPose;       // Guarda la posición actual (X, Y, ángulo) del robot respecto al origen
    WheelCounts previousCounts;  // Guarda los pulsos que tenían los encoders en la medición anterior (hace 20 ms)
    unsigned long lastUpdateMs;  // Marca de tiempo (en ms) de la última vez que se calculó la odometría
    unsigned long lastPrintMs;   // Marca de tiempo (en ms) de la última vez que se imprimió por Monitor Serie

    // Función privada auxiliar: copia los 4 contadores de interrupción de forma segura
    WheelCounts readEncoderSnapshot();

  public:
    // --- MÉTODOS PÚBLICOS (se pueden llamar desde el archivo .ino u otros módulos) ---

    // Constructor: se ejecuta automáticamente al crear el objeto e inicializa todas las variables a 0
    MecanumOdometry();

    // Configura los 8 pines como entradas y activa las 4 interrupciones hardware
    void initializeEncoders();

    // Comprueba si han pasado 20 ms y, si es así, actualiza la posición (X, Y, ángulo)
    void updatePose();

    // Devuelve una copia de la estructura currentPose para que otra parte del código sepa dónde está el robot
    RobotPose getCurrentPose();

    // Comprueba si han pasado 200 ms y muestra X, Y y el ángulo en grados por el Monitor Serie
    void printLivePose();

    // Pone a cero los contadores de los encoders y fija la posición actual como el nuevo origen (0, 0, 0)
    void resetOrigin();
};

#endif // Fin de la guarda de inclusión MECANUM_ODOMETRY_H