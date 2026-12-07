from pathlib import Path
from PIL import Image, ImageDraw
import sys
root=Path(__file__).resolve().parent.parent
image=Image.new("RGBA",(1024,1024),(0,0,0,0))
draw=ImageDraw.Draw(image)
draw.rounded_rectangle((32,32,992,992),radius=245,fill="#235CE5")
draw.line([(290,735),(290,289),(734,735),(734,289)],fill="white",width=106,joint="curve")
for x,y in [(290,735),(290,289),(734,735),(734,289)]:draw.ellipse((x-53,y-53,x+53,y+53),fill="white")
if sys.platform=="darwin":
    image.save(root/"assets/icon.icns",format="ICNS")
elif sys.platform=="win32":
    image.save(root/"assets/icon.ico",format="ICO",sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])
