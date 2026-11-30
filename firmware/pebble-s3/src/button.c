#include "pebble.h"

void pb_button_init(struct pb_button *button, bool pin_high, uint32_t now_ms)
{
    *button = (struct pb_button){ .raw_since_ms = now_ms, .raw_high = pin_high,
                                  .stable_high = pin_high };
}

enum pb_button_event pb_button_sample(struct pb_button *button, bool pin_high,
                                      uint32_t now_ms)
{
    enum pb_button_event event = PB_BUTTON_NONE;
    if (button->pending && (uint32_t)(now_ms - button->first_release_ms) >= PB_BUTTON_DOUBLE_MS) {
        button->pending = false;
        event = PB_BUTTON_SINGLE;
    }
    if (pin_high != button->raw_high) {
        button->raw_high = pin_high;
        button->raw_since_ms = now_ms;
    } else if (pin_high != button->stable_high &&
               (uint32_t)(now_ms - button->raw_since_ms) >= PB_BUTTON_DEBOUNCE_MS) {
        button->stable_high = pin_high;
        if (!pin_high) {
            button->pressed = true;
        } else if (button->pressed) {
            button->pressed = false;
            if (button->pending) {
                button->pending = false;
                return PB_BUTTON_DOUBLE;
            }
            button->pending = true;
            button->first_release_ms = now_ms;
        }
    }
    return event;
}
