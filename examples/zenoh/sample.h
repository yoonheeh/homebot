#pragma once

#include <array>
#include <nlohmann/json.hpp>
#include <optional>
#include <string>
#include <string_view>

using Sample = std::array<double, 2>;

inline std::string encode(const Sample& sample) {
  return nlohmann::json(sample).dump();
}

inline std::optional<Sample> decode(std::string_view bytes) {
  auto json = nlohmann::json::parse(bytes, nullptr, false);
  if (!json.is_array() || json.size() != 2 || !json[0].is_number() ||
      !json[1].is_number()) {
    return std::nullopt;
  }
  return json.get<Sample>();
}
