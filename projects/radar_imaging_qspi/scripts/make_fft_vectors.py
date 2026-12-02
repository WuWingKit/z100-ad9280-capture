from pathlib import Path
import sys, math
r=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(r.parent/'radar_spi_header_only_20261119/report_20261119/_deps'))
import numpy as np
e=r/'evidence';v=[];checks=[]
def rev(n,b):
 return int(f'{n:0{b}b}'[::-1],2)
rr=np.array([rev(i,9) for i in range(512)])
dd=np.array([rev(i,5) for i in range(32)])
source=r.parent/'radar_spi_header_only_20261119/evidence/spi_only_real_20261119_154059'
if not source.is_dir():
 source=r.parent/'radar_spi_four_wire/evidence/spi_only_real_20261119_154059'
for j in range(11):
 if j==0:
  k=np.arange(512)[None,:];m=np.arange(32)[:,None]
  iq=np.rint(12000*np.exp(2j*np.pi*(37*k/512-5*m/32)).real)+1j*np.rint(12000*np.exp(2j*np.pi*(37*k/512-5*m/32)).imag)
 else:
  raw=(source/f'frame_{j-1}.bin').read_bytes()
  a=np.frombuffer(raw[32:],dtype='<i2').astype(np.int64).reshape(23,512,2)
  w=(np.rint(32767*np.hanning(23)).astype(np.int64)[:,None]*np.rint(32767*np.hanning(512)).astype(np.int64)[None,:])>>15
  a=(a*w[:,:,None])>>15
  iq=np.zeros((32,512),dtype=complex);iq[:23]=a[:,:,0]+1j*a[:,:,1]
 pi=iq.real.astype(np.int64)[np.ix_(dd,rr)]
 pq=iq.imag.astype(np.int64)[np.ix_(dd,rr)]
 v.extend(f'{int(x):08x}' for x in (((pq&65535)<<16)|(pi&65535)).ravel())
 # Bit-exact signed shifts, Q15 twiddle, stage saturation, natural-order power.
 for axis,length in ((1,512),(0,32)):
  p=pi if axis==1 else pi.T;q=pq if axis==1 else pq.T
  for stage in range(length.bit_length()-1):
   h=1<<stage
   a=(np.arange(0,length,2*h)[:,None]+np.arange(h)[None,:]).ravel();b=a+h
   w=np.exp(-2j*np.pi*np.arange(h)/(2*h));w=np.tile(w,length//(2*h))
   wr=np.rint(w.real*32767).astype(np.int64);wi=np.rint(w.imag*32767).astype(np.int64)
   ar=p[:,a].copy();ai=q[:,a].copy()
   tr=(p[:,b]*wr-q[:,b]*wi)>>15;ti=(p[:,b]*wi+q[:,b]*wr)>>15
   p[:,a]=np.clip((ar+tr)>>1,-32768,32767);q[:,a]=np.clip((ai+ti)>>1,-32768,32767)
   p[:,b]=np.clip((ar-tr)>>1,-32768,32767);q[:,b]=np.clip((ai-ti)>>1,-32768,32767)
 power=pi*pi+pq*pq
 if j==0:assert tuple(np.unravel_index(np.argmax(power),power.shape))==(27,37)
 checks.extend(f'{int(x):08x}' for x in power.ravel())
(e/'fft_input.hex').write_text('\n'.join(v)+'\n');(e/'fft_expected.hex').write_text('\n'.join(checks)+'\n')
