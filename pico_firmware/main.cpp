#include "command_state.h"
#include "hardware/i2c.h"
#include "hardware/irq.h"
#include "hardware/pio.h"
#include "hardware/pwm.h"
#include "hardware/sync.h"
#include "hardware/timer.h"
#include "hardware/watchdog.h"
#include "pico/rand.h"
#include "pico/stdlib.h"
#include "quadrature_encoder.pio.h"
#include "telemetry_tx.h"
#include "tusb.h"

// Safety configuration for desktop testing.
const bool DESK_TEST_MODE = false;

// Hardware Pin Definitions - Aligned with requested wiring setup
// Encoders (Quadrature Phase A Pins)
const uint PIN_ENC_FL_A =
    2;  // Front-Left Encoder: GP2 (Phase A) & GP3 (Phase B)
const uint PIN_ENC_RL_A =
    4;  // Rear-Left Encoder:  GP4 (Phase A) & GP5 (Phase B)
const uint PIN_ENC_FR_A =
    6;  // Front-Right Encoder: GP6 (Phase A) & GP7 (Phase B)
const uint PIN_ENC_RR_A =
    8;  // Rear-Right Encoder:  GP8 (Phase A) & GP9 (Phase B)

// Left Motor Driver Control (Board L)
const uint PIN_PWM_LEFT =
    12;  // Left PWM Speed Control: GP12 (PWMA bridged to PWMB)
const uint PIN_DIR_L1 =
    10;  // Left Direction Pin 1:   GP10 (AIN1 bridged to BIN1)
const uint PIN_DIR_L2 =
    11;  // Left Direction Pin 2:   GP11 (AIN2 bridged to BIN2)

// Right Motor Driver Control (Board R)
const uint PIN_PWM_RIGHT =
    13;  // Right PWM Speed Control: GP13 (PWMA bridged to PWMB)
const uint PIN_DIR_R1 =
    14;  // Right Direction Pin 1:   GP14 (AIN1 bridged to BIN1)
const uint PIN_DIR_R2 =
    15;  // Right Direction Pin 2:   GP15 (AIN2 bridged to BIN2)

// MPU-6050 IMU Pin Definitions (I2C0 Block)
const uint PIN_SDA = 16;     // I2C0 SDA: GP16 (Pico Pin 21)
const uint PIN_SCL = 17;     // I2C0 SCL: GP17 (Pico Pin 22)
const uint MPU_ADDR = 0x68;  // Default MPU-6050 I2C Address

static CommandState commands;
static constexpr uint32_t directions = (1u << PIN_DIR_L1) | (1u << PIN_DIR_L2) |
                                       (1u << PIN_DIR_R1) | (1u << PIN_DIR_R2);

static void stop_outputs() {
  pwm_set_both_levels(pwm_gpio_to_slice_num(PIN_PWM_LEFT), 0, 0);
  gpio_clr_mask(directions);
}

static void check_deadline(uint alarm) {
  if (commands.expire(time_us_64())) stop_outputs();
  if (hardware_alarm_set_target(alarm, make_timeout_time_us(1000)))
    hardware_alarm_force_irq(alarm);
}

static void apply_target() {
  // Only main changes target. The interrupt can disarm while we calculate PWM.
  const auto target = commands.target;
  auto duty = [](float speed) {
    float magnitude = fabsf(speed);
    if (magnitude <= 0.01f) return 0;
    float scaled = magnitude * (255.0f / 15.0f);
    int limit = DESK_TEST_MODE ? 65 : 255;
    return scaled >= limit ? limit : static_cast<int>(scaled);
  };
  int left = duty(target.left_rad_sec), right = duty(target.right_rad_sec);
  uint32_t pins = 0;
  if (left) pins |= 1u << (target.left_rad_sec > 0 ? PIN_DIR_L1 : PIN_DIR_L2);
  if (right) pins |= 1u << (target.right_rad_sec > 0 ? PIN_DIR_R1 : PIN_DIR_R2);

  uint32_t flags = save_and_disable_interrupts();
  commands.expire(time_us_64());
  if (commands.health.armed) {
    gpio_put_masked(directions, pins);
    pwm_set_both_levels(pwm_gpio_to_slice_num(PIN_PWM_LEFT), left, right);
    commands.health.applied = target.seq;
  } else {
    stop_outputs();
  }
  restore_interrupts(flags);
}

static_assert(CFG_TUD_CDC_TX_BUFSIZE >= sizeof(EncoderIMUTelemetry) + 2,
              "USB FIFO must hold a full control frame");

struct UsbSerial {
  size_t available() const { return tud_cdc_write_available(); }
  size_t write(const uint8_t* bytes, size_t length) const {
    return tud_cdc_write(bytes, length);
  }
};

int main() {
  constexpr uint32_t outputs =
      directions | (1u << PIN_PWM_LEFT) | (1u << PIN_PWM_RIGHT);
  gpio_init_mask(outputs);
  gpio_set_dir_out_masked(outputs);
  stop_outputs();
  // Keep the SDK's USB descriptors and BOOTSEL interface. Service TinyUSB
  // here instead of running the stdio worker concurrently with CDC writes.
  tusb_init();
  UsbSerial usb;
  TelemetryTx tx;
  commands.health.boot_id = get_rand_64();
  commands.diagnostics.boot_id = commands.health.boot_id;
  commands.diagnostics.watchdog_reset = watchdog_enable_caused_reboot();

  // Initialize PIO and load the quadrature encoder program on pio0
  PIO pio = pio0;
  pio_add_program(pio, &quadrature_encoder_program);

  // Initialize all 4 encoders on separate state machines of pio0
  quadrature_encoder_program_init(pio, 0, PIN_ENC_FL_A, 0);
  quadrature_encoder_program_init(pio, 1, PIN_ENC_RL_A, 0);
  quadrature_encoder_program_init(pio, 2, PIN_ENC_FR_A, 0);
  quadrature_encoder_program_init(pio, 3, PIN_ENC_RR_A, 0);

  // Initialize PWM functions for GP12 (Left) and GP13 (Right)
  gpio_set_function(PIN_PWM_LEFT, GPIO_FUNC_PWM);
  gpio_set_function(PIN_PWM_RIGHT, GPIO_FUNC_PWM);

  // GP12 and GP13 share PWM Slice 6
  uint slice_num = pwm_gpio_to_slice_num(PIN_PWM_LEFT);
  pwm_set_wrap(slice_num, 255);
  pwm_set_clkdiv(slice_num, 64.0f);  // 7.63 kHz switching frequency
  pwm_set_enabled(slice_num, true);

  uint alarm = hardware_alarm_claim_unused(true);
  hardware_alarm_set_callback(alarm, check_deadline);
  irq_set_priority(TIMER_IRQ_0 + alarm, PICO_HIGHEST_IRQ_PRIORITY);
  hardware_alarm_force_irq(alarm);

  watchdog_enable(500, false);

  // Initialize I2C0 for MPU-6050 IMU on GP16 (SDA) / GP17 (SCL)
  i2c_init(i2c0, 400 * 1000);  // 400 kHz Fast Mode
  gpio_set_function(PIN_SDA, GPIO_FUNC_I2C);
  gpio_set_function(PIN_SCL, GPIO_FUNC_I2C);
  gpio_pull_up(PIN_SDA);
  gpio_pull_up(PIN_SCL);

  // Graceful IMU connection scan
  bool imu_present = false;
  uint8_t active_imu_addr = 0x68;
  uint8_t wake_cmd[] = {0x6B, 0x00};

  // Test both 0x68 and 0x69
  if (i2c_write_blocking(i2c0, 0x68, wake_cmd, 2, false) >= 0) {
    imu_present = true;
    active_imu_addr = 0x68;
  } else if (i2c_write_blocking(i2c0, 0x69, wake_cmd, 2, false) >= 0) {
    imu_present = true;
    active_imu_addr = 0x69;
  }

  uint64_t next_diagnostics_us = 0;
  PacketReader<VelocityTarget> reader;
  VelocityTarget incoming{};
  while (true) {
    uint64_t start_time = time_us_64();
    tud_task_ext(0, false);
    for (int i = 0; i < 256 && tud_cdc_connected(); ++i) {
      int c = tud_cdc_read_char();
      if (c < 0) break;
      auto result = reader.feed(c, incoming);
      if (result == FrameResult::Pending) continue;
      uint32_t flags = save_and_disable_interrupts();
      uint64_t now = time_us_64();
      if (commands.expire(now)) stop_outputs();
      if (result == FrameResult::Valid) {
        commands.receive(incoming, now);
        if (!commands.health.armed) stop_outputs();
      } else if (result == FrameResult::BadCRC) {
        ++commands.diagnostics.crc_errors;
      } else {
        ++commands.diagnostics.decode_errors;
      }
      restore_interrupts(flags);
    }
    apply_target();

    // B. Read Sensors and Pack Telemetry Packet
    EncoderIMUTelemetry telemetry = {0};
    telemetry.timestamp_us = time_us_32();

    // Background auto-detection: if IMU is not present, try to initialize it
    // once per second (every 50 loops at 50Hz)
    static uint32_t imu_detect_counter = 0;
    if (!imu_present) {
      imu_detect_counter++;
      if (imu_detect_counter >= 50) {
        imu_detect_counter = 0;
        uint8_t wake_cmd[] = {0x6B, 0x00};
        if (i2c_write_blocking(i2c0, 0x68, wake_cmd, 2, false) >= 0) {
          imu_present = true;
          active_imu_addr = 0x68;
        } else if (i2c_write_blocking(i2c0, 0x69, wake_cmd, 2, false) >= 0) {
          imu_present = true;
          active_imu_addr = 0x69;
        }
      }
    }

    // Read and drain the PIO encoder FIFO buffers
    telemetry.count_fl = quadrature_encoder_get_count(pio, 0);
    telemetry.count_rl = quadrature_encoder_get_count(pio, 1);
    telemetry.count_fr = quadrature_encoder_get_count(pio, 2);
    telemetry.count_rr = quadrature_encoder_get_count(pio, 3);

    // Read MPU-6050 Accelerometer & Gyroscope data if connected
    if (imu_present) {
      uint8_t reg = 0x3B;  // Accel X High register start address
      uint8_t raw_data[14];
      if (i2c_write_blocking(i2c0, active_imu_addr, &reg, 1, true) >= 0) {
        if (i2c_read_blocking(i2c0, active_imu_addr, raw_data, 14, false) >=
            0) {
          // Combine high and low bytes for 16-bit signed registers
          int16_t raw_acc_x = (raw_data[0] << 8) | raw_data[1];
          int16_t raw_acc_y = (raw_data[2] << 8) | raw_data[3];
          int16_t raw_acc_z = (raw_data[4] << 8) | raw_data[5];
          int16_t raw_gyro_x = (raw_data[8] << 8) | raw_data[9];
          int16_t raw_gyro_y = (raw_data[10] << 8) | raw_data[11];
          int16_t raw_gyro_z = (raw_data[12] << 8) | raw_data[13];

          // Convert raw LSB readings to standard physical units
          telemetry.accel_x = (float)raw_acc_x / 16384.0f;  // g-force scale
          telemetry.accel_y = (float)raw_acc_y / 16384.0f;
          telemetry.accel_z = (float)raw_acc_z / 16384.0f;
          telemetry.gyro_x = ((float)raw_gyro_x / 131.0f) *
                             (3.14159265f / 180.0f);  // rad/sec scale
          telemetry.gyro_y =
              ((float)raw_gyro_y / 131.0f) * (3.14159265f / 180.0f);
          telemetry.gyro_z =
              ((float)raw_gyro_z / 131.0f) * (3.14159265f / 180.0f);
        }
      }
    }

    uint32_t flags = save_and_disable_interrupts();
    telemetry.health = commands.snapshot(time_us_64());
    restore_interrupts(flags);

    tx.offer(telemetry);
    if (telemetry.health.sample_us >= next_diagnostics_us) {
      next_diagnostics_us = telemetry.health.sample_us + 1000000;
      flags = save_and_disable_interrupts();
      auto diagnostics = commands.diagnostics;
      restore_interrupts(flags);
      commands.percentiles(diagnostics);
      tx.offer(diagnostics);
    }

    watchdog_update();

    // Keep servicing USB events between samples without waiting for the host
    // to read. Only a completed control iteration feeds the watchdog.
    const uint64_t next_sample = start_time + 20000;
    do {
      tud_task_ext(0, false);
      if (tud_cdc_connected()) {
        tx.pump(usb);
        tud_cdc_write_flush();
      }
      uint64_t now = time_us_64();
      if (now >= next_sample) break;
      sleep_us(next_sample - now < 1000 ? next_sample - now : 1000);
    } while (time_us_64() < next_sample);
  }
}
