#include "benchmark_runner.h"
#include "transports/unix_socket.h"

#include <charconv>
#include <iostream>
#include <map>
#include <stdexcept>
#include <string_view>

namespace {
uint64_t number(std::string_view arg) {
  uint64_t value;
  const auto end = arg.data() + arg.size();
  auto result = std::from_chars(arg.data(), end, value);
  if (result.ec != std::errc{} || result.ptr != end || !value)
    throw std::invalid_argument("expected positive integer");
  return value;
}

ipc::Settings parse(int argc, char** argv) {
  if (argc == 4) return {number(argv[1]), number(argv[2]), number(argv[3])};
  std::map<std::string_view, std::string_view> flags;
  for (int i = 1; i < argc; i += 2) {
    std::string_view key(argv[i]);
    if (i + 1 == argc || (key != "--transport" && key != "--bytes" &&
                          key != "--hz" && key != "--count") ||
        !flags.emplace(key, argv[i + 1]).second)
      throw std::invalid_argument("unknown, incomplete or repeated option");
  }
  if (flags.count("--transport") && flags.at("--transport") != "unix_stream")
    throw std::invalid_argument("unsupported transport");
  return {number(flags["--bytes"]), number(flags["--hz"]), number(flags["--count"])};
}
}  // namespace

int main(int argc, char** argv) {
  try {
    const auto settings = parse(argc, argv);
    auto factory = ipc::unix_socket();
    std::cout << ipc::run_benchmark(settings, *factory).dump() << std::endl;
    return std::cout ? 0 : 1;
  } catch (const std::exception& e) {
    std::cerr << e.what() << "\nusage: ipc_benchmark [--transport unix_stream] "
                 "--bytes N --hz N --count N\n       ipc_benchmark BYTES HZ COUNT\n";
    return 1;
  }
}
