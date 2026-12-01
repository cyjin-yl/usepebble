#ifndef PEBBLE_RADIO_GATEWAY_H
#define PEBBLE_RADIO_GATEWAY_H
#include <stdbool.h>
#include <stddef.h>
void pebble_radio_gateway_init(bool board_ready, bool normal_application);
bool pebble_radio_gateway_command(const char *line, char *response, size_t capacity);
#endif
