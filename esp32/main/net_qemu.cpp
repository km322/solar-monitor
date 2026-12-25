#include "sdkconfig.h"

#if CONFIG_SM_NETWORK_QEMU

#include "esp_eth.h"
#include "esp_eth_mac_openeth.h"
#include "esp_netif.h"
#include "net.hpp"
#include "net_common.hpp"

namespace net {

void start_station(const char*, const char*) {
    start_common();
    eth_mac_config_t mac = ETH_MAC_DEFAULT_CONFIG();
    eth_phy_config_t phy = ETH_PHY_DEFAULT_CONFIG();
    phy.autonego_timeout_ms = 100;
    phy.reset_gpio_num = -1;
    esp_eth_config_t config = ETH_DEFAULT_CONFIG(esp_eth_mac_new_openeth(&mac), esp_eth_phy_new_generic(&phy));
    esp_eth_handle_t driver = nullptr;
    ESP_ERROR_CHECK(esp_eth_driver_install(&config, &driver));

    esp_netif_config_t netif_config = ESP_NETIF_DEFAULT_ETH();
    esp_netif_t* netif = esp_netif_new(&netif_config);
    esp_netif_set_hostname(netif, kHostName);
    ESP_ERROR_CHECK(esp_netif_attach(netif, esp_eth_new_netif_glue(driver)));
    ESP_ERROR_CHECK(esp_eth_start(driver));
}

int find_networks(solar::Text<33>*, int) { return 0; }

void start_setup_network(const char*, const char*) { start_station("", ""); }

}

#endif
