#pragma once

#include <cmath>

namespace wheeltec_calibration {

// All angular rates are in rad/s; time is monotonic seconds.
class StationaryGyroZ {
public:
  enum class Result { collecting, rejected, updated };

  Result observe(double time, bool wheels_still, double gx, double gy, double gz,
                 double accel_norm) {
    const bool quiet = wheels_still && accel_norm >= 9.15 && accel_norm <= 10.45
                       && gx*gx + gy*gy + gz*gz <= 0.012*0.012;
    if (!quiet || !std::isfinite(time)) {
      discard_stationary_run();
      return Result::collecting;
    }
    if (window_start_ >= 0.0 && (time <= last_time_ || time - last_time_ > 0.5)) {
      discard_stationary_run();
    }
    last_time_ = time;
    if (window_start_ < 0.0) {
      window_start_ = time;
    }

    Result result = Result::collecting;
    if (time - window_start_ >= 60.0) {
      result = finish_minute();
      window_start_ += 60.0;
      count_ = 0;
      sum_ = squares_ = 0.0;
    }
    // Always observe the uncorrected sensor. A moving sample never enters a window.
    ++count_;
    sum_ += gz;
    squares_ += gz * gz;
    return result;
  }

  double bias() const { return bias_; }
  double last_mean() const { return last_mean_; }

private:
  void discard_stationary_run() {
    window_start_ = -1.0;
    count_ = 0;
    sum_ = squares_ = 0.0;
    // Keep the applied bias until another full, quiet minute is measured.
  }

  Result finish_minute() {
    last_mean_ = sum_ / count_;
    const double variance = squares_ / count_ - last_mean_ * last_mean_;
    // 20 Hz normally yields 1200 samples/min. Reject sparse or noisy windows.
    if (count_ < 960 || variance > 0.0015 * 0.0015) {
      return Result::rejected;
    }
    bias_ = last_mean_;
    return Result::updated;
  }

  // Initial value from this S100's stationary measurements.
  double bias_ = -0.00303, last_mean_ = 0.0;
  double window_start_ = -1.0, last_time_ = 0.0;
  double sum_ = 0.0, squares_ = 0.0;
  unsigned count_ = 0;
};

}  // namespace wheeltec_calibration
