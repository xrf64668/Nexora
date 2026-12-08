from pathlib import Path
from PIL import Image
import sys
root=Path(__file__).resolve().parent.parent
with Image.open(root/"assets/icon.png") as image:
    if sys.platform=="darwin":
        image.save(root/"assets/icon.icns",format="ICNS")
    elif sys.platform=="win32":
        image.save(root/"assets/icon.ico",format="ICO",sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])
