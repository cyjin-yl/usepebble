#ifndef AIRKVM_PEBBLE_RECOVERY_HTTP_H
#define AIRKVM_PEBBLE_RECOVERY_HTTP_H

#include <stdbool.h>

#include "esp_err.h"

/* Call from the local factory console task only. Never logs credentials. */
esp_err_t pebble_recovery_ap_start(void);
void pebble_recovery_ap_poll(void);
void pebble_recovery_ap_stop(void);

#endif
