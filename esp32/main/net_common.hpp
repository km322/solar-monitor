#pragma once

namespace net {

/// What both kinds of network need first. From then on wait_until_online() follows the board's address.
void start_common();

/// For a link that is lost before its address is.
void set_offline();

/// Whether a connection attempt succeeded, once select() says that the socket can be written to.
bool is_connected(int socket);

}
