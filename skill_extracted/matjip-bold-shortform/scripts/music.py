"""배경음악: 밝은 3/4박 뜯는 현 소리. 코드로 직접 만든 곡이라 저작권 걱정이 없다."""
import sys
import numpy as np
from scipy.io import wavfile
from scipy.signal import butter,sosfilt,lfilter


def make(D,path):
    sr=48000;N=int(D*sr);L=np.zeros(N+3*sr);R=L.copy();
    rng=np.random.default_rng(5)
    hz=lambda m:440*2**((m-69)/12)
    def ks(m,d,bright=.5,dec=.996):   # 뜯는 현 소리
        f=hz(m);p=int(sr/f-.5);n=int(d*sr);x=np.zeros(n);b=rng.uniform(-1,1,p);b=lfilter([bright],[1,-(1-bright)],b);x[:p]=b-b.mean()
        a=np.zeros(p+2);a[0]=1;a[p]=-dec*.5;a[p+1]=-dec*.5
        y=lfilter([1],a,x);y*=np.minimum(1,(n-np.arange(n))/(.04*sr));return y/abs(y).max()
    def add(x,t,g,pan=0):
        i=int(t*sr)
        if i>=N:return
        x=x[:len(L)-i];L[i:i+len(x)]+=x*g*(1-pan);R[i:i+len(x)]+=x*g*(1+pan)
    b=.4  # 3/4박 왈츠, 150bpm
    ch=[(48,[64,67,72]),(48,[64,67,72]),(43,[62,67,71]),(43,[62,65,71]),(41,[60,65,69]),(43,[62,65,71]),(48,[64,67,72]),(48,[64,67,72])]
    mel=[[76,None,79],[84,None,79],[83,81,79],[77,None,74],[77,None,81],[79,77,74],[76,None,79],[72,None,None],
         [76,77,79],[84,None,88],[86,84,83],[79,None,74],[81,None,77],[79,None,83],[84,None,79],[84,None,None]]
    bar=3*b
    for k in range(int(D/bar)+1):
        t=k*bar;root,c=ch[k%8]
        if t>D-2*bar:
            if t<D-bar:
                for j,n in enumerate([48,55,64,67,72,76,84]):add(ks(n,2.6),t+j*.045,.3,(j-3)*.1)
            break
        add(ks(root,1.1,.35),t,.55)
        for h in(1,2):
            for j,n in enumerate(c):add(ks(n,.5,.45,.99),t+h*b+j*.012,.17,-.25)
        if k>=1:
            for h,n in enumerate(mel[(k-1)%16]):
                if n:   # 만돌린처럼 두 번 튕기기
                    add(ks(n,.8,.75),t+h*b,.3,.2);
                    if n and h==0:add(ks(n,.5,.75),t+b*.5,.14,.2)
    x=np.stack([L,R],1)[:N]
    wet=np.zeros_like(x)
    for d,g in((.031,.22),(.047,.18),(.073,.13),(.109,.09)):
        q=int(d*sr);wet[q:]+=x[:-q]*g
    x=x+wet[:,::-1];f=int(.25*sr);x[-f:]*=np.linspace(1,0,f)[:,None];x/=abs(x).max()*1.12
    wavfile.write(path,sr,(x*32767).astype(np.int16))


if __name__ == "__main__":
    make(float(sys.argv[1]), sys.argv[2])
