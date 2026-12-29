#include "unix_socket.h"

#include <sys/socket.h>

#include <cerrno>
#include <system_error>

#include "mechanism/common/ipc_benchmark/stream_io.h"

namespace ipc {
namespace {
class UnixSocket final : public TransportFactory {
 public:
  explicit UnixSocket(Channel data) : data_(std::move(data)) {}
  const char* name() const override { return "unix_stream"; }
  std::unique_ptr<Publisher> publisher(Deadline) override {
    data_.reader.reset();
    return std::make_unique<StreamPublisher>(std::move(data_.writer));
  }
  std::unique_ptr<Subscriber> subscriber(Deadline) override {
    data_.writer.reset();
    return std::make_unique<StreamSubscriber>(std::move(data_.reader));
  }

 private:
  Channel data_;
};
}  // namespace

std::unique_ptr<TransportFactory> unix_socket() {
  int pair[2];
  if (socketpair(AF_UNIX, SOCK_STREAM, 0, pair))
    throw std::system_error(errno, std::generic_category(), "socketpair");
  // Own both descriptors before allocating the factory.
  Channel data(pair[0], pair[1]);
  return std::make_unique<UnixSocket>(std::move(data));
}
}  // namespace ipc
