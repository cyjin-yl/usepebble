idf_component_register(
    SRCS "main.c" "recovery_http.c" "../src/ota.c" "../src/sha256.c" "../src/button.c" "../src/recovery.c"
    INCLUDE_DIRS "../include"
    PRIV_REQUIRES app_update bootloader_support esp_driver_gpio esp_driver_i2c
                  esp_driver_usb_serial_jtag esp_event esp_http_server esp_netif
                  esp_timer esp_wifi)
