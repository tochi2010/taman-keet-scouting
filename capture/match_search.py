"""Coarse match discovery with bounded look-back for the actual opening clock."""


class MatchSearch:
    """A coarse sample is a search cue, never sufficient evidence for a clip.

    The 30-second maximum gap is below a full match's duration. A contextual clock
    found part-way through a match triggers a fine scan around its estimated start.
    Boundaries still requires repeated countdown observations to confirm it.
    """

    def __init__(self,floor=0):
        self.floor=max(0,float(floor))
        self.refine_until=None
        self.anchor=None
        self.mode='SEARCH'
        self.step=30
        self.inspections=0
        self.candidates=0
        self.samples=0

    def advance(self,second,reading,bounds,interval=None):
        self.samples+=1
        if reading.get('screen')=='INSPECTION':self.inspections+=1
        if interval:
            self.floor=max(self.floor,interval[1])
            self.refine_until=None
            self.anchor=None
            self.mode='SEARCH'
            self.step=12
            return max(second+2,self.floor)
        if bounds.start is not None:
            self.refine_until=None
            self.anchor=None
            # No need to OCR every second of play to find its ending. The whole
            # source interval, including AUTO, is retained for the actual scouting.
            self.mode='MATCH_END'
            target=bounds.start+124
            self.step=max(2,target-second) if second<target else 2
            return second+self.step
        if self.refine_until is not None:
            if second<self.refine_until:
                self.mode='VERIFY_START'
                self.step=2
                return second+2
            second=max(second,self.anchor)
            self.refine_until=None
            self.anchor=None
            self.mode='SEARCH'
            self.step=12
            return second+self.step
        timer=reading.get('timer')
        context=reading.get('match_number') or len(reading.get('teams') or [])>=4 or reading.get('clock_context')
        if reading.get('screen')!='INSPECTION' and context and timer is not None and 0<timer<=150:
            self.candidates+=1
            self.mode='VERIFY_START'
            self.anchor=second
            self.refine_until=second+18
            estimate=second-(150-timer)
            lookback=max(self.floor,estimate-12)
            self.step=2
            return min(second+2,lookback)
        self.mode='SKIP_INSPECTION' if reading.get('screen')=='INSPECTION' else 'SEARCH'
        self.step=30 if self.mode=='SKIP_INSPECTION' or not context else 12
        return second+self.step
