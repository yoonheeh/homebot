#pragma once
#include <fcntl.h>
#include <sys/file.h>
#include <termios.h>
#include <unistd.h>

#include <cstdint>
#include <cstring>
#include <iostream>

#include "pico_protocol.h"

// Robot Pose representation
struct RobotPose {
  double x = 0.0;
  double y = 0.0;
  double theta = 0.0;
  uint64_t estimated_at_us = 0;  // Host steady_clock timestamp in microseconds
};

// Linux Serial Port Setup Helper
inline int configure_serial(const char* port_name) {
  int fd = open(port_name, O_RDWR | O_NOCTTY | O_SYNC | O_CLOEXEC);
  if (fd < 0) {
    std::cerr << "Error opening " << port_name << "\n";
    return -1;
  }

  // Two readers on one tty would each receive fragments of the same frames.
  if (flock(fd, LOCK_EX | LOCK_NB) != 0) {
    std::cerr << "Cannot exclusively lock " << port_name << "\n";
    close(fd);
    return -1;
  }
  struct termios tty;
  if (tcgetattr(fd, &tty) != 0) {
    std::cerr << "Error from tcgetattr\n";
    close(fd);
    return -1;
  }

  cfsetospeed(&tty, B115200);
  cfsetispeed(&tty, B115200);

  tty.c_cflag |= (CLOCAL | CREAD);  // Ignore modem controls, enable reading
  tty.c_cflag &= ~CSIZE;
  tty.c_cflag |= CS8;       // 8-bit characters
  tty.c_cflag &= ~PARENB;   // No parity bit
  tty.c_cflag &= ~CSTOPB;   // Only need 1 stop bit
  tty.c_cflag &= ~CRTSCTS;  // No hardware flow control

  // Raw mode
  tty.c_lflag &= ~(ICANON | ECHO | ECHOE | ISIG);
  tty.c_iflag &= ~(IXON | IXOFF | IXANY);  // Turn off s/w flow ctrl
  tty.c_iflag &= ~(IGNBRK | BRKINT | PARMRK | ISTRIP | INLCR | IGNCR | ICRNL);
  tty.c_oflag &= ~OPOST;  // Prevent special interpretation of output bytes

  tty.c_cc[VMIN] = 0;
  tty.c_cc[VTIME] = 1;  // Short timeout (100ms)

  if (tcsetattr(fd, TCSANOW, &tty) != 0) {
    std::cerr << "Error from tcsetattr\n";
    close(fd);
    return -1;
  }
  return fd;
}
