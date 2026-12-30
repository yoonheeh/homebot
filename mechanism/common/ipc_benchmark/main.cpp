#include "benchmark_runner.h"
#include "transports/unix_socket.h"
#include "transports/zeromq.h"
#ifdef IPC_ZENOH
#include "transports/zenoh.h"
#endif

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

ipc::Settings parse(int argc, char** argv, std::string_view& mode,
                    ipc::CpuUsage& cpu, uint16_t& port) {
  if (argc == 4) return {number(argv[1]), number(argv[2]), number(argv[3])};
  std::map<std::string_view, std::string_view> flags;
  for (int i = 1; i < argc; i += 2) {
    std::string_view key(argv[i]);
    if (i + 1 == argc ||
        (key != "--transport" && key != "--bytes" && key != "--payload" &&
         key != "--trace-dir" && key != "--port" && key != "--cpu" &&
         key != "--hz" && key != "--count") ||
        !flags.emplace(key, argv[i + 1]).second)
      throw std::invalid_argument("unknown, incomplete or repeated option");
  }
  if (!flags.count("--transport")) flags["--transport"] = "unix_stream";
  mode = flags["--transport"];
  bool wheel = flags.count("--payload");
  if (wheel && (flags["--payload"] != "wheel" || flags.count("--bytes")))
    throw std::invalid_argument("expected either --payload wheel or --bytes N");
  ipc::Settings settings{
      wheel ? sizeof ipc::wheel_json - 1 : number(flags["--bytes"]),
      number(flags["--hz"]), number(flags["--count"])};
  if (flags.count("--cpu")) {
    if (flags["--cpu"] != "process")
      throw std::invalid_argument("expected --cpu process");
    settings.cpu = &cpu;
  }
  if (flags.count("--trace-dir")) {
    settings.trace_dir = flags["--trace-dir"];
    if (settings.trace_dir.empty() || !settings.cpu || mode == "unix_stream")
      throw std::invalid_argument(
          "trace requires transport, directory and process CPU");
  }
  if (flags.count("--port")) {
    auto value = number(flags["--port"]);
    if (value > 65535 || (mode != "zenoh_tcp" && mode != "zenoh_shm"))
      throw std::invalid_argument("invalid TCP port");
    port = value;
  }
  settings.wheel = wheel;
  return settings;
}
}  // namespace

int main(int argc, char** argv) {
  try {
#ifdef IPC_ZENOH
    // The last mapping can outlive session teardown until process exit.
    if (argc == 2 && std::string_view(argv[1]) == "--cleanup-zenoh-shm") {
      ipc::cleanup_zenoh_shm();
      return 0;
    }
#endif
    std::string_view mode = "unix_stream";
    ipc::CpuUsage cpu;
    uint16_t port = 27391;
    const auto settings = parse(argc, argv, mode, cpu, port);
    std::unique_ptr<ipc::TransportFactory> factory;
    if (mode == "unix_stream")
      factory = ipc::unix_socket();
    else if (mode == "zeromq")
      factory = ipc::zeromq();
#ifdef IPC_ZENOH
    else
      factory = ipc::zenoh(mode, port);
#else
    else
      throw std::invalid_argument("unsupported transport");
#endif
    std::cout << ipc::run_benchmark(settings, *factory).dump() << std::endl;
    if (settings.cpu)
      std::cerr << nlohmann::json{{"sender_cpu_ns", cpu.sender_ns},
                                  {"receiver_cpu_ns", cpu.receiver_ns}}
                       .dump()
                << std::endl;
    return std::cout ? 0 : 1;
  } catch (const std::exception& e) {
    std::cerr << e.what()
              << "\nusage: ipc_benchmark [--transport MODE] [--cpu process] "
                 "[--trace-dir DIR] [--port N] "
                 "(--bytes N | --payload wheel) --hz N --count N\n       "
                 "ipc_benchmark BYTES HZ COUNT\n";
    return 1;
  }
}
