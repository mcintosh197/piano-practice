#!/usr/bin/env python3
"""WS2812B strip test: red, green, blue fills, then a white chase.
Run with: sudo ~/leds/bin/python ~/ledtest.py
Optional: sudo ~/leds/bin/python ~/ledtest.py GRB   (try another colour order)
"""
import sys
import time
from rpi_ws281x import PixelStrip, Color, ws

LED_COUNT = 144        # assumed: 1 metre. Real count found later.
LED_PIN = 18           # GPIO18 = physical pin 12 (PWM)
LED_FREQ_HZ = 800000
LED_DMA = 10
LED_BRIGHTNESS = 30    # out of 255. Keep low: supply is only 6A.
LED_INVERT = False
LED_CHANNEL = 0

ORDERS = {
    "GRB": ws.WS2811_STRIP_GRB, "RGB": ws.WS2811_STRIP_RGB,
    "BRG": ws.WS2811_STRIP_BRG, "BGR": ws.WS2811_STRIP_BGR,
    "RBG": ws.WS2811_STRIP_RBG, "GBR": ws.WS2811_STRIP_GBR,
}
order_name = sys.argv[1].upper() if len(sys.argv) > 1 else "GRB"
STRIP_TYPE = ORDERS[order_name]


def fill(strip, colour):
    for i in range(strip.numPixels()):
        strip.setPixelColor(i, colour)
    strip.show()


def clear(strip):
    fill(strip, Color(0, 0, 0))


strip = PixelStrip(LED_COUNT, LED_PIN, LED_FREQ_HZ, LED_DMA, LED_INVERT,
                   LED_BRIGHTNESS, LED_CHANNEL, STRIP_TYPE)
strip.begin()
print(f"Strip type {order_name}, {LED_COUNT} LEDs, brightness {LED_BRIGHTNESS}/255")

try:
    for name, colour in (("RED", Color(255, 0, 0)),
                         ("GREEN", Color(0, 255, 0)),
                         ("BLUE", Color(0, 0, 255))):
        print(f"Showing {name}")
        fill(strip, colour)
        time.sleep(2)

    clear(strip)
    print("White chase")
    for i in range(LED_COUNT):
        strip.setPixelColor(i, Color(255, 255, 255))
        if i > 0:
            strip.setPixelColor(i - 1, Color(0, 0, 0))
        strip.show()
        time.sleep(0.03)
    print("Done")
except KeyboardInterrupt:
    print("Stopped")
finally:
    clear(strip)
