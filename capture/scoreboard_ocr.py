"""Selective CPU OCR and conservative scoreboard match boundaries."""
import re
import unicodedata
import cv2
import numpy as np

class ScoreboardOCR:
    def __init__(self, clock_region=None):
        self.clock_region=clock_region
        from rapidocr_onnxruntime import RapidOCR
        self.engine=RapidOCR(det_use_cuda=False,cls_use_cuda=False,rec_use_cuda=False,
                             intra_op_num_threads=2,inter_op_num_threads=1,
                             det_limit_type='max',det_limit_side_len=960)
        self.clock_box=None
        self.cached=None
        self.calls=0
        self.inspection_reference=None
        self.inspection_reading=None
        self.inspection_cache_hits=0
        self.engine_calls=0
    def read(self, frame):
        h,w=frame.shape[:2]
        self.calls+=1
        thumb=cv2.cvtColor(cv2.resize(frame,(160,90)),cv2.COLOR_BGR2GRAY)
        if self.clock_region is None and self.inspection_reference is not None and self.inspection_cache_hits<3:
            delta=cv2.absdiff(thumb,self.inspection_reference)
            if float(np.mean(delta))<4 and float(np.percentile(delta,95))<15:
                self.inspection_cache_hits+=1
                return dict(self.inspection_reading,cached_inspection=True)
        self.inspection_cache_hits=0
        if self.clock_region is not None:
            x1,y1,x2,y2=self.clock_region
            if not (0<=x1<x2<=1 and 0<=y1<y2<=1):
                raise ValueError('La región del reloj debe estar dentro de la imagen')
            crop=frame[int(y1*h):int(y2*h),int(x1*w):int(x2*w)]
            if not crop.size:raise ValueError('La región del reloj está vacía')
            crop=cv2.resize(crop,None,fx=3,fy=3,interpolation=cv2.INTER_LINEAR)
            self.engine_calls+=1
            words,_=self.engine.text_rec(crop)
            text,confidence=words[0] if words else ('',0)
            clock=re.fullmatch(r'([0-2])[:.]([0-5]\d)',text.strip())
            timer=int(clock[1])*60+int(clock[2]) if clock and confidence>=0.80 else None
            if timer is None and confidence>=0.75:
                digits=re.fullmatch(r'([0-2])([0-5]\d)',text.strip())
                if digits:timer=int(digits[1])*60+int(digits[2])
            if timer is not None and timer>150:timer=None
            return {'timer':timer,'match_number':None,'teams':[],'text':text,
                    'results':False,'clock_context':timer is not None}

        if self.clock_box and self.cached and self.calls%10:
            x1,y1,x2,y2=self.clock_box
            crop=frame[int(y1*h):int(y2*h),int(x1*w):int(x2*w)]
            if crop.size:
                self.engine_calls+=1
                words,_=self.engine.text_rec(crop)
                text,confidence=words[0] if words else ('',0)
                clock=re.fullmatch(r'([0-2]):([0-5]\d)',text)
                if clock and confidence>=0.85:
                    timer=int(clock[1])*60+int(clock[2])
                    previous=self.cached['timer']
                    if previous is not None and timer<=previous and previous-timer<=20:
                        self.cached=dict(self.cached,timer=timer,results=False)
                        return self.cached
        words=[];clock_box=None
        for y1,y2 in [(0.72,1.0),(0.0,0.30)]:
            band=frame[int(h*y1):int(h*y2)]
            self.engine_calls+=1
            result,_=self.engine(band,use_cls=False)
            for box,text,confidence in result or []:
                if float(confidence)<0.75:continue
                words.append(str(text))
                if re.fullmatch(r'[0-2]:[0-5]\d',str(text)):
                    points=np.asarray(box)
                    xlo,ylo=points.min(axis=0);xhi,yhi=points.max(axis=0)
                    clock_box=(max(0,(xlo-2)/w),max(0,y1+(ylo-2)/h),min(1,(xhi+2)/w),min(1,y1+(yhi+2)/h))
            if clock_box:break
        text=' '.join(words)
        clocks=re.findall(r'(?<!\d)([0-2]):([0-5]\d)(?!\d)',text)
        timer=int(clocks[0][0])*60+int(clocks[0][1]) if len(clocks)==1 else None
        normalized=''.join(c for c in unicodedata.normalize('NFKD',text) if not unicodedata.combining(c))
        match=re.search(r'(?:qualification|qualificacao|qualificatoria|qual|practice|treino|match|partido|partida|qm)\s*#?\s*(\d{1,3})',normalized,re.I)
        teams=sorted(set(int(n) for n in re.findall(r'(?<!\d)\d{3,5}(?!\d)',text)))
        reading={'timer':timer,'match_number':match[1] if match else None,'teams':teams,'text':text,
                 'results':bool(re.search(r'final|results|resultados|winner|victoria|leave.{0,10}park',text,re.I))}
        inspection=bool(re.search(r'robot\s*inspection|inspecao.{0,20}robo|inspection\s*status|not\s*started.{0,30}in\s*progress.{0,40}passed',normalized,re.I))
        reading['screen']='INSPECTION' if inspection else 'MATCH' if timer is not None and (match or len(teams)>=4) else 'OTHER'
        if inspection:
            reading.update(timer=None,match_number=None,results=False)
            self.inspection_reference=thumb
            self.inspection_reading=dict(reading)
            clock_box=None
        else:
            self.inspection_reference=None
            self.inspection_reading=None
        self.clock_box=clock_box;self.cached=reading
        return reading

class Boundaries:
    """Require repeated contextual clock observations. Unknown layouts stay reviewable."""
    def __init__(self):
        self.start=None;self.last=None;self.confirmations=0;self.identity=None;self.ready_seen=False;self.near_zero=[]
    def observe(self, second, reading):
        timer=reading.get('timer')
        if reading.get('clock_context') and timer==150:self.ready_seen=True
        context=reading.get('clock_context') or reading.get('match_number') or len(reading.get('teams',[]))>=4
        if self.start is None:
            if context and timer is not None and ((self.ready_seen and 0<timer<=150) if reading.get('clock_context') else 135<=timer<=150):
                if self.last and 0<second-self.last[0]<=16 and 0<self.last[1]-timer and abs((self.last[1]-timer)-(second-self.last[0]))<=3:
                    self.confirmations+=1
                else:self.confirmations=1
                self.last=(second,timer)
                if self.confirmations>=(3 if reading.get('clock_context') else 2):
                    self.start=max(0,second-(150-timer)-2)
                    self.identity=reading.get('match_number')
                    self.ready_seen=False
            else:self.confirmations=0;self.last=None
            return None
        # A physical display can switch to results before OCR reads exactly zero.
        # Require two near-zero readings with real countdown timing, then a hidden clock.
        if second-self.start>=135 and timer is not None:
            if 0<timer<=10:
                if self.near_zero and 0<second-self.near_zero[-1][0]<=8 and 0<self.near_zero[-1][1]-timer and abs((self.near_zero[-1][1]-timer)-(second-self.near_zero[-1][0]))<=2:
                    self.near_zero.append((second,timer))
                else:self.near_zero=[(second,timer)]
            elif timer>10:self.near_zero=[]
        if reading.get('clock_context') is False and timer is None and len(self.near_zero)>=2 and 8<=second-self.near_zero[-1][0]<=20:
            interval=(self.start,second+8)
            self.start=None;self.last=None;self.confirmations=0;self.near_zero=[]
            return interval
        # Finish only on a visible result or stopped clock with consistent elapsed time.
        if second-self.start>=140 and (reading.get('results') or timer==0):
            interval=(self.start,second+8)
            self.start=None;self.last=None;self.confirmations=0;self.near_zero=[]
            return interval
        if second-self.start>330:
            self.start=None;self.confirmations=0;self.last=None;self.ready_seen=False
        return None
