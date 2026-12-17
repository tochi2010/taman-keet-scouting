"""Probe AMD encoder once; retry the same clip with CPU if AMF fails."""
import subprocess
from functools import lru_cache

@lru_cache(maxsize=1)
def encoder():
    try:
        test=subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=s=128x128:d=0.2','-c:v','h264_amf','-f','null','-'],capture_output=True,timeout=15)
        if test.returncode==0:return 'h264_amf'
    except (OSError,subprocess.TimeoutExpired):pass
    return 'libx264'

def encode_clip(source,target,start,end):
    base=['ffmpeg','-nostdin','-y','-v','error','-ss',str(start),'-i',str(source),'-t',str(end-start)]
    for codec in dict.fromkeys([encoder(),'libx264']):
        options=['-c:v',codec]+(['-preset','veryfast','-crf','23'] if codec=='libx264' else ['-quality','speed','-b:v','2500k'])
        p=subprocess.run(base+options+['-c:a','aac','-movflags','+faststart',str(target)],capture_output=True,timeout=600)
        if p.returncode==0:return
    raise RuntimeError('FFmpeg no pudo generar el MP4')
