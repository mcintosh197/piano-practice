from rpi_ws281x import PixelStrip
s=PixelStrip(750,18,800000,10,False,30,0)
s.begin()
for i in range(750): s.setPixelColor(i,0)
s.show()
print("cleared")
