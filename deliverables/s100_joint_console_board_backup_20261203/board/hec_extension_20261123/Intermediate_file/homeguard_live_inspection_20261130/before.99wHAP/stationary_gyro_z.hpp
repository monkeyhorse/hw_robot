#pragma once

#include <algorithm>
#include <cmath>
#include <deque>
#include <numeric>

namespace wheeltec_calibration {

// All angular rates are in rad/s; time is monotonic seconds.
class StationaryGyroZ {
public:
  enum class Result { collecting, rejected, waiting_for_stability, updated };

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
  unsigned candidate_count() const { return static_cast<unsigned>(recent_.size()); }

private:
  void discard_stationary_run() {
    window_start_ = -1.0;
    count_ = 0;
    sum_ = squares_ = 0.0;
    recent_.clear();  // Keep the previously accepted bias for driving.
  }

  Result finish_minute() {
    last_mean_ = sum_ / count_;
    const double variance = squares_ / count_ - last_mean_ * last_mean_;
    // 20 Hz normally yields 1200 samples/min. Reject sparse or noisy windows.
    if (count_ < 960 || variance > 0.0015 * 0.0015) {
      recent_.clear();
      return Result::rejected;
    }
    recent_.push_back(last_mean_);
    if (recent_.size() > 3) recent_.pop_front();
    if (recent_.size() == 3) {
      const auto limits = std::minmax_element(recent_.begin(), recent_.end());
      // The full spread of three minute means may account for at most 0.5 deg/min.
      constexpr double max_spread = 0.5 * 3.141592653589793 / (180.0 * 60.0);
      if (*limits.second - *limits.first <= max_spread) {
        bias_ = std::accumulate(recent_.begin(), recent_.end(), 0.0) / recent_.size();
        return Result::updated;
      }
    }
    return Result::waiting_for_stability;
  }

  double bias_ = 0.0, last_mean_ = 0.0;
  double window_start_ = -1.0, last_time_ = 0.0;
  double sum_ = 0.0, squares_ = 0.0;
  unsigned count_ = 0;
  std::deque<double> recent_;
};

}  // namespace wheeltec_calibration
