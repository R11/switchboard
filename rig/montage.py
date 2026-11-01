import sys
from PIL import Image
ims=[Image.open(p).convert('RGB') for p in sys.argv[2:]]
w=sum(i.width for i in ims)+8*(len(ims)-1); h=max(i.height for i in ims)
m=Image.new('RGB',(w,h),(255,255,255)); x=0
for i in ims: m.paste(i,(x,0)); x+=i.width+8
m.save(sys.argv[1])
