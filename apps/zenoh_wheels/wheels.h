#pragma once

#include <optional>
#include <string>
#include <string_view>

#include <nlohmann/json.hpp>

struct Wheels {
  double left;
  double right;
};

inline std::string encode(Wheels values) {
  return nlohmann::json{{"left", values.left}, {"right", values.right}}.dump();
}

inline std::optional<Wheels> decode(std::string_view bytes) {
  auto json = nlohmann::json::parse(bytes, nullptr, false);
  if (!json.contains("left") || !json["left"].is_number() ||
      !json.contains("right") || !json["right"].is_number()) {
    return std::nullopt;
  }
  return Wheels{json["left"].get<double>(), json["right"].get<double>()};
}
