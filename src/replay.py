"""Immutable public prints and explicitly synthetic order-book depth for historical sessions."""
import math
import random
from . import trading as m

SAMPLE = "2020-08-13"


def clock(value):
    h, mi, sec = value.split(":")
    return int(h)*3600 + int(mi)*60 + float(sec)


def reconstruct(bar):
    """Interpolate within observed OHLC. Allocate integer shares to reproduce volume and value."""
    rng = random.Random("icbc-replay-1/"+bar["date"])
    times = [m.OPEN] + list(range(m.CONT,m.LUNCH,60)) + list(range(m.PM,m.CALL,60)) + [m.CLOSE]
    small, large = bar["low"], bar["high"]
    extremes = [small,large]
    rng.shuffle(extremes)
    knots = [(0,bar["open"]),(rng.randrange(25,95),extremes[0]),
             (rng.randrange(130,210),extremes[1]),(len(times)-1,bar["close"])]
    prices = []
    for (i,p),(j,q) in zip(knots,knots[1:]):
        for k in range(i,j):
            z=(k-i)/(j-i)
            shake=(large-small)*math.sin(math.pi*z)*rng.uniform(-.09,.09)
            prices.append(max(small,min(large,round(p+(q-p)*z+shake))))
    prices.append(bar["close"])
    total=bar["vol"]; amount=bar["amount"]
    weights=[rng.uniform(.7,1.35)*(1+.8*abs(2*i/(len(times)-1)-1)) for i in range(len(times))]
    span=max(1,large-small)
    # Tilt volumes toward the reported VWAP while keeping the price path fixed.
    lower,upper=-50.,50.
    for _ in range(45):
        beta=(lower+upper)/2
        w=[v*math.exp(beta*(p-small)/span) for p,v in zip(prices,weights)]
        target=(amount-sum(prices))/max(1,total-len(prices))
        if sum(v*p for v,p in zip(w,prices))/sum(w)<target: lower=beta
        else: upper=beta
    remain=total-len(times); unit=remain/sum(w)
    shares=[1+int(v*unit) for v in w]
    for idx in sorted(range(len(w)),key=lambda i:w[i]*unit%1,reverse=True)[:total-sum(shares)]:
        shares[idx]+=1
    residual=amount-sum(p*n for p,n in zip(prices,shares))
    extra=[]
    # Reprice a few interior shares without changing the day's first/last print or range.
    for i in sorted(range(1,len(times)-1),key=lambda i:prices[i],reverse=residual<0):
        if not residual: break
        direction=1 if residual>0 else -1
        room=(large-prices[i]) if direction>0 else (prices[i]-small)
        if not room: continue
        n=min(shares[i]-1,abs(residual)//room)
        if n:
            shares[i]-=n; residual-=direction*room*n
            extra.append((times[i]+.1,prices[i]+direction*room,n))
        if 0<abs(residual)<room and shares[i]>1:
            shares[i]-=1; extra.append((times[i]+.2,prices[i]+residual,1)); residual=0
    prints=sorted(list(zip(times,prices,shares))+extra)
    return [[t,"print",p,n,rng.choice(("B","S")),f"合成-{i}"] for i,(t,p,n) in enumerate(prints,1)]


def frames(bar,ticks):
    if bar["date"]==SAMPLE and ticks:
        pts=[[clock(x[0]),"print",x[1],x[2],x[8],str(x[6])] for x in ticks]
        # Preserve source order for equal timestamps and the exchange trade identifier.
        pts.sort(key=lambda x:(x[0],int(x[5])))
    else:
        pts=reconstruct(bar)
    end=max(m.CLOSE,pts[-1][0])
    return [[m.START,"depth"],*pts,[end,"history-close"],[m.END,"end"]]


def depth(s,p,serial):
    # Renew only when the public price or the 30-second bucket changes.
    seed=f'{s["day"]}/{p}/{int(s["t"])//30}'
    if s.get("depthKey")==seed: return
    s["depthKey"]=seed
    rng=random.Random(seed); s["book"]={}
    low=max(1,m.rounded(s["prev"]*9,10)); high=m.rounded(s["prev"]*11,10)
    for side,sign in (("B",-1),("S",1)):
        for step in range(1,9):
            price=p+sign*step
            if not low<=price<=high: continue
            ident=f"估-{serial}-{side}{step}"; s["seq"]+=1
            n=rng.randint(2,35)*1000
            s["book"][ident]=dict(id=ident,seq=s["seq"],side=side,p=price,n=n,avail=n,kind="限价")


def consume(s,f):
    s["t"]=f[0]; typ=f[1]
    if typ=="depth":
        depth(s,s["prev"],0); return
    if typ in ("history-close","end"):
        if typ=="history-close": s["closed"]=s["last"] or s["prev"]
        for o in list(m.active_orders(s)): m.cancel(s,o,True)
        s["book"]={}; return
    _,_,p,n,side,ref=f
    m.record_price(s,p,n,ref)
    if side not in ("B","S"):
        # Unclassified auction prints allocate a finite synthetic contra-side budget.
        side="B" if s["cursor"]%2 else "S"
    m.background_flow(s,side,p,n,ref,"限价",p)
    depth(s,p,s["cursor"])
