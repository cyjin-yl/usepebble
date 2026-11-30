idf_component_register(
    SRCS "hooks.c" "../../src/recovery.c"
    INCLUDE_DIRS "../../include"
    PRIV_INCLUDE_DIRS "$ENV{IDF_PATH}/components/bootloader_support/private_include"
    PRIV_REQUIRES bootloader_support esp_rom hal soc)
