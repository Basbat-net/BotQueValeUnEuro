#include "odometryConfig.h"
#include "mecanumOdometry.h"
#include "mecanumDrive.h"

// Instancias estáticas únicas creadas al declararse
MecanumOdometry robotOdometry;
MecanumDrive robotDrive;

// Lee comandos WASD, giro, parada y reset desde el Monitor Serie
void handleSerialCommands() {
  char command = '\0';

  if (Serial.available() <= 0) {
    return;
  }

  command = Serial.read();

  if (command == 'w' || command == 'W') {
    robotDrive.setMotion(1.0f, 0.0f, 0.0f);   // Avanzar
  } else if (command == 's' || command == 'S') {
    robotDrive.setMotion(-1.0f, 0.0f, 0.0f);  // Retroceder
  } else if (command == 'd' || command == 'D') {
    robotDrive.setMotion(0.0f, 1.0f, 0.0f);   // Lateral derecha
  } else if (command == 'a' || command == 'A') {
    robotDrive.setMotion(0.0f, -1.0f, 0.0f);  // Lateral izquierda
  } else if (command == 'e' || command == 'E') {
    robotDrive.setMotion(0.0f, 0.0f, 1.0f);   // Giro horario
  } else if (command == 'q' || command == 'Q') {
    robotDrive.setMotion(0.0f, 0.0f, -1.0f);  // Giro antihorario
  } else if (command == 'x' || command == 'X' || command == ' ') {
    robotDrive.stopMotors();                  // Parada de emergencia
  } else if (command == 'r' || command == 'R') {
    robotOdometry.resetOrigin();              // Reiniciar odometría a (0,0,0)
  }
}

void setup() {
  Serial.begin(serialBaudRate);
  robotOdometry.initializeEncoders();
  robotDrive.initializeMotors();
  Serial.println("Listo. Controles: [w/a/s/d] mover, [q/e] girar, [x] parar, [r] reset odometria.");
}

void loop() {
  robotOdometry.updatePose();
  robotOdometry.printLivePose();
  handleSerialCommands();
}