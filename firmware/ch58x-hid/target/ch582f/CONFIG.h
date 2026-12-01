/* Case-correct configuration shim for the pinned WCH HAL/RTC source on Linux. */
#ifndef PEBBLE_WCH_CONFIG_H
#define PEBBLE_WCH_CONFIG_H
#include "CH58x_common.h"
#include "CH58xBLE_LIB.h"
#define CLK_OSC32K 1
#define BLE_MEMHEAP_SIZE (6u * 1024u)
#define HAL_SLEEP FALSE
#define HAL_LED FALSE
#define HAL_KEY FALSE
#endif
