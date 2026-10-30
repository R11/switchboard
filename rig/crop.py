import sys
from PIL import Image
out=sys.argv[1]; box=tuple(int(v) for v in sys.argv[2].split(',')); scale=int(sys.argv[3])
ims=[Image.open(p).convert('RGB').crop(box) for p in sys.argv[4:]]
ims=[i.resize((i.width*scale,i.height*scale),Image.NEAREST) for i in ims]
m=Image.new('RGB',(max(i.width for i in ims),sum(i.height+6 for i in ims)),(255,0,255)); y=0
for i in ims: m.paste(i,(0,y)); y+=i.height+6
m.save(out)
