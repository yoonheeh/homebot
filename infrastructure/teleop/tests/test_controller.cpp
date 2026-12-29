// test_controller.cpp
#include <gtest/gtest.h>

#include "infrastructure/teleop/teleop_controller.h"

// Simple Mocks
class MockInput : public IInputProvider {
 public:
  char next_char = '\0';
  bool readChar(char &ch) override {
    if (next_char != '\0') {
      ch = next_char;
      next_char = '\0';
      return true;
    }
    return false;
  }
};

class MockMotors : public IMotorDriver {
 public:
  float last_left = 0.0f;
  float last_right = 0.0f;
  void sendVelocityCommand(float left, float right) override {
    last_left = left;
    last_right = right;
  }
};

class MockTelemetry : public ITelemetryPublisher {
  void publishAction(float left, float right) override {}
};

// The Test
TEST(TeleopControllerTest, ForwardKeySendsPositiveVelocity) {
  MockInput input;
  MockMotors motors;
  MockTelemetry telemetry;
  TeleopController controller(input, motors, telemetry);

  // Simulate pressing 'W'
  input.next_char = 'w';

  // Run one loop iteration
  controller.step();

  // The hardware driver applies motor inversion after this interface.
  EXPECT_FLOAT_EQ(motors.last_left, 10.0f);
  EXPECT_FLOAT_EQ(motors.last_right, 10.0f);
}
