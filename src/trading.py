"""Single-stock exchange. All prices, money and costs are integer cents."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import math
import random

ANCHOR = 900
START, OPEN, CONT, LUNCH, PM, CALL, CLOSE, AFTER, END = (33300,33900,34200,41400,46800,53820,54000,54300,55800)
STYLES = ("随机","上涨","下跌","震荡")
BUY, SELL = "B", "S"


def rounded(n, d):
    return (2*n+d)//(2*d)


def fees(gross, side, lab):
    if lab or not gross:
        return [0,0,0]
    return [max(500,rounded(gross,4000)),rounded(gross,100000),
            rounded(gross,2000) if side==SELL else 0]


def next_date(day):
    day = date.fromisoformat(day) + timedelta(days=1)
    while day.weekday() >= 5 or (day.month,day.day) in {(1,1),(5,1),(10,1),(10,2),(10,3)}:
        day += timedelta(days=1)
    return day.isoformat()


def phase(t):
    if t < OPEN: return "开盘集合"
    if t < CONT: return "开盘间隔"
    if t < LUNCH or PM <= t < CALL: return "连续竞价"
    if t < PM: return "午间休市"
    if t < CLOSE: return "收盘集合"
    if t < AFTER: return "竞价收盘"
    return "盘后定价" if t < END else "已收盘"


def accepted_kinds(mode, t):
    if mode == "lab":
        return ["限价"]
    kinds = []
    if phase(t) in ("开盘集合", "连续竞价", "收盘集合"):
        kinds.append("限价")
    if mode == "sim" and (CONT <= t < LUNCH or PM <= t < END):
        kinds.append("收盘定价")
    return kinds


def account(name,cash,shares,price):
    return dict(name=name,cash=cash,shares=shares,today=0,cost=shares*price,
                initial=cash+shares*price,realized=0)


def initial(mode,day,price):
    lab = mode == "lab"
    accounts = ([account("账户 A",10000000,0,price),account("账户 B",0,10000,price)] if lab
                else [account("模拟账户 01",10000000,0,price)])
    return dict(mode=mode,day=day,prev=price,last=None,accounts=accounts,t=CONT if lab else START,
                seq=0,orders=[],trades=[],ledger=[],public=[],book={},cursor=0,
                style="随机",news=[],closed=None,archives=[],rev=0)


def active_orders(s):
    return (o for o in s["orders"] if o["left"] and o["status"] in ("已报未成","部分成交"))


def reserved(o, lab):
    """Cash (cents) and shares still tied to one live order."""
    if o["side"] == SELL:
        return 0, o["left"]
    rest = o["p"] * o["left"]
    future_fees = sum(fees(o["gross"] + rest, BUY, lab)) - sum(o["fees"])
    return rest + future_fees, 0


def holdings(s,who):
    a=s["accounts"][who]
    locked=stock=0
    for o in active_orders(s):
        if o["who"]!=who: continue
        cash, shares = reserved(o, s["mode"]=="lab")
        locked += cash
        stock += shares
    mark=a.get("closingMark") or s["closed"] or s["last"] or s["prev"]
    value=a["shares"]*mark
    return dict(**a,locked=locked,free=a["cash"]-locked,sellable=a["shares"]-a["today"]-stock,
                stockLocked=stock,equity=a["cash"]+value,profit=a["cash"]+value-a["initial"],
                floating=value-a["cost"])


def log(s,o,kind,amount=0):
    a=holdings(s,o["who"])
    s["ledger"].append(dict(day=s["day"],t=s["t"],id=o["id"],who=o["who"],kind=kind,
                            amount=amount,cash=a["cash"],free=a["free"],locked=a["locked"],
                            shares=a["shares"],sellable=a["sellable"]))


def fill(s,o,p,n,peer):
    a=s["accounts"][o["who"]]
    value=p*n
    o["left"]-=n
    o["gross"]+=value
    total=fees(o["gross"],o["side"],s["mode"]=="lab")
    diff=[x-y for x,y in zip(total,o["fees"])]
    o["fees"]=total
    if o["side"]==BUY:
        change=-value-sum(diff)
        a["cost"]-=change
        a["shares"]+=n
        a["today"]+=n
    else:
        change=value-sum(diff)
        cost=rounded(a["cost"]*n,a["shares"])
        a["cost"]-=cost
        a["shares"]-=n
        a["realized"]+=change-cost
    a["cash"]+=change
    o["status"]="部分成交" if o["left"] else "全部成交"
    s["trades"].append(dict(day=s["day"],t=s["t"],id=o["id"],who=o["who"],side=o["side"],
                            p=p,n=n,peer=str(peer),fees=diff))
    log(s,o,"买入成交" if o["side"]==BUY else "卖出成交",change)


def ordered(rows,side):
    return sorted(rows,key=lambda x:((-x["p"] if side==BUY else x["p"]),x["seq"]))


def queue_position(s,order):
    if s["mode"]!="lab" or not order["left"]: return None
    same_count=same_shares=better_shares=0
    opposite=[]
    for row in active_orders(s):
        if row["side"]!=order["side"]:
            opposite.append(row["p"])
        elif row["p"]==order["p"]:
            if row["seq"]<order["seq"]:
                same_count+=1
                same_shares+=row["left"]
        elif (row["p"]>order["p"] if order["side"]==BUY else row["p"]<order["p"]):
            better_shares+=row["left"]
    best=(min(opposite) if order["side"]==BUY else max(opposite)) if opposite else None
    return dict(sameCount=same_count,sameShares=same_shares,betterShares=better_shares,opposite=best)


def crosses(side,limit,quote):
    return limit>=quote if side==BUY else limit<=quote


def record_price(s,p,n,ref):
    s["last"]=p
    s["public"].append([s["t"],p,n,str(ref)])


def cancel(s,o,expire=False):
    o["canceled"]=o["left"]
    o["left"]=0
    o["status"]=("部成到期" if o["gross"] else "到期") if expire else ("部成部撤" if o["gross"] else "已撤")
    log(s,o,o["status"])


def submit(s,data):
    side,who=data.get("side"),data.get("who")
    if side not in (BUY,SELL) or type(who)!=int or not 0<=who<len(s["accounts"]):
        raise ValueError("买卖方向或账户无效")
    try:
        raw=Decimal(str(data["price"]))*100
        if not raw.is_finite() or raw!=int(raw) or not 0<raw<=100000000: raise ValueError()
        p=int(raw)
        n=int(str(data["qty"]))
    except (InvalidOperation,ValueError,KeyError,OverflowError):
        raise ValueError("价格需为正数并精确到分，数量需为整数股") from None
    market=s["mode"]!="lab"
    kind=data.get("kind","限价") if market else "限价"
    if kind not in ("限价","收盘定价"): raise ValueError("委托类型无效")
    stage=phase(s["t"])
    if s["mode"]=="history" and kind=="收盘定价": raise ValueError("历史回放使用日间竞价委托")
    if market:
        if kind not in accepted_kinds(s["mode"], s["t"]):
            raise ValueError(f"{stage}时段不接受{kind}委托")
        lo,hi=max(1,rounded(s["prev"]*9,10)),rounded(s["prev"]*11,10)
        if stage=="连续竞价" and kind=="限价":
            public=s["book"].values()
            bids=[r["p"] for r in public if r["side"]==BUY]
            asks=[r["p"] for r in public if r["side"]==SELL]
            ref=(min(asks) if asks else max(bids) if bids else s["last"] or s["prev"]) if side==BUY else (max(bids) if bids else min(asks) if asks else s["last"] or s["prev"])
            if side==BUY: hi=min(hi,max(ref+10,rounded(ref*102,100)))
            else: lo=max(lo,min(ref-10,rounded(ref*98,100)))
        if not lo<=p<=hi: raise ValueError(f"当前有效报价区间 {lo/100:.2f} 至 {hi/100:.2f} 元")
        if kind=="收盘定价" and s["closed"] and not crosses(side,p,s["closed"]):
            raise ValueError("限价与收盘价不相容")
    a=holdings(s,who)
    if n<=0 or n>1000000 or (n%100 and (side==BUY or n%100!=a["sellable"]%100)):
        raise ValueError("1 手为 100 股；零股尾数须一次性卖出，单笔至多 100 万股")
    if side==BUY and p*n+sum(fees(p*n,side,not market))>a["free"]:
        raise ValueError("可用资金不足")
    if side==SELL and n>a["sellable"]: raise ValueError("可卖股份不足；当日买入下一交易日可卖")
    opp=SELL if side==BUY else BUY
    matches=[]
    if not market:
        remaining=n
        for other in ordered([x for x in active_orders(s) if x["side"]==opp],opp):
            if not remaining or not crosses(side,p,other["p"]): break
            if other["who"]==who:
                raise ValueError("报价会与自己的挂单成交，请先撤销对应余单")
            qty=min(remaining,other["left"])
            matches.append((other,qty))
            remaining-=qty
    s["seq"]+=1
    o=dict(id=s["seq"],seq=s["seq"],day=s["day"],t=s["t"],who=who,side=side,p=p,n=n,left=n,
           gross=0,fees=[0,0,0],status="已报未成",kind=kind,canceled=0)
    s["orders"].append(o)
    log(s,o,"委托冻结")
    if market and (stage!="连续竞价" or kind!="限价"):
        if stage=="盘后定价" and kind=="收盘定价": take_visible(s,o,"收盘定价")
        return
    if market:
        take_visible(s,o,"限价")
    else:
        if matches:
            levels={}
            for other,qty in matches:
                levels[other["p"]]=levels.get(other["p"],0)+qty
            o["sweep"]=dict(before=s["last"] or s["prev"],levels=list(levels.items()))
        for other,q in matches:
            record_price(s,other["p"],q,f'{other["id"]}/{o["id"]}')
            fill(s,other,other["p"],q,o["id"])
            fill(s,o,other["p"],q,other["id"])


def take_visible(s,o,kind):
    opp=SELL if o["side"]==BUY else BUY
    for bg in ordered([b for b in s["book"].values() if b["side"]==opp and b["kind"]==kind],opp):
        if not o["left"] or not crosses(o["side"],o["p"],bg["p"]): break
        available=min(bg["n"],bg["avail"])
        q=min(o["left"],available)
        if q:
            bg["avail"]=available-q
            fill(s,o,bg["p"],q,bg["id"])


def background_flow(s,side,p,n,ident,kind,auction_price=None):
    # Same queue for all local accounts. Reference fills are processed separately.
    opp=SELL if side==BUY else BUY
    rows=[b for b in s["book"].values() if b["side"]==opp and b["kind"]==kind and b["avail"]]
    rows+= [o for o in active_orders(s) if o["side"]==opp and o["kind"]==kind]
    # Closing-price limits determine eligibility. Eligible orders queue by receipt time.
    if kind=="收盘定价":
        rows=sorted((r for r in rows if crosses(side,p,r["p"])),key=lambda r:r["seq"])
    else:
        rows=ordered(rows,opp)
    for row in rows:
        if not n or not crosses(side,p,row["p"]): break
        if "who" in row:
            q=min(row["left"],n)
            execution_price = s["closed"] if kind=="收盘定价" else auction_price or row["p"]
            fill(s,row,execution_price,q,ident)
        else:
            q=min(row["avail"],row["n"],n)
            row["avail"]-=q
        n-=q
    return n


def trim_book(s):
    # The public print and the account queue can consume different resting orders.
    s["book"]={k:r for k,r in s["book"].items() if r["n"]}
    for row in s["book"].values():
        row["avail"]=min(row["avail"],row["n"])


def auction(s,ident):
    book=list(s["book"].values())
    bids=ordered([x for x in book if x["side"]==BUY],BUY)
    asks=ordered([x for x in book if x["side"]==SELL],SELL)
    if not bids or not asks or bids[0]["p"]<asks[0]["p"]: return
    best=(0,0); choices=[]
    for p in range(asks[0]["p"],bids[0]["p"]+1):
        b=sum(x["n"] for x in bids if x["p"]>=p); a=sum(x["n"] for x in asks if x["p"]<=p)
        volume=min(b,a)
        if sum(x["n"] for x in bids if x["p"]>p)>volume or sum(x["n"] for x in asks if x["p"]<p)>volume: continue
        score=(volume,-abs(b-a))
        if score>best: best,choices=score,[p]
        elif score==best: choices.append(p)
    if not choices: return
    p=rounded(choices[0]+choices[-1],2)
    for side in (BUY,SELL): background_flow(s,side,p,best[0],ident,"限价",p)
    i=j=0
    while i<len(bids) and j<len(asks) and bids[i]["p"]>=p>=asks[j]["p"]:
        b,a=bids[i],asks[j]; q=min(b["n"],a["n"])
        record_price(s,p,q,ident)
        b["n"]-=q; a["n"]-=q
        if not b["n"]: i+=1
        if not a["n"]: j+=1
    trim_book(s)


def tape(seed,prev,style):
    """Emit dealer quotes and incoming orders. No account state enters the generator."""
    rng=random.Random(seed); trend=rng.choice(("上涨","下跌","震荡")) if style=="随机" else style
    sign={"上涨":1,"下跌":-1,"震荡":0}[trend]
    gap=rng.uniform(-.007,.007); drift=rng.uniform(.017,.043)*sign
    noise=0.; angle=rng.random()*6.28
    lo,hi=max(1,rounded(prev*9,10)),rounded(prev*11,10)
    def clip(v): return max(lo,min(hi,round(v)))
    frames=[]
    def frame(t,center,action,depth=7):
        center=clip(center)
        quotes=[]
        for side in (BUY,SELL):
            for i in range(depth):
                delta=(i+1)*(1 if side==SELL else -1)
                if action=="auction": delta=(i-2)*(1 if side==SELL else -1)
                p=clip(center+delta)
                quotes.append([side,p,rng.randrange(4,45)*10000])
        flow=BUY if rng.random()<.5+sign*.08 else SELL
        volume=rng.randrange(1,60)*10000
        frames.append([t,action,quotes,flow,volume])
    frame(START,prev*(1+gap),"openbook")
    frames[0][2].extend([[BUY,clip(prev*(1+gap)),600000],[SELL,clip(prev*(1+gap)),600000]])
    frames.append([OPEN,"cross",[],BUY,0])
    times=list(range(CONT,LUNCH,35))+list(range(PM,CALL,35))
    for i,t in enumerate(times):
        progress=i/(len(times)-1)
        noise=.91*noise+rng.gauss(0,.0012)
        shift=gap*(1-progress)+drift*progress+.005*math.sin(progress*12+angle)+noise
        mid=prev*(1+shift)
        frame(t,mid,"flow")
    frame(CALL,mid,"auction")
    frames.append([CLOSE,"close",[],BUY,0])
    for t in range(AFTER,END,90):
        frames.append([t,"after",[],rng.choice((BUY,SELL)),rng.randrange(2,35)*10000])
    frames.append([END,"end",[],BUY,0])
    return frames


def consume_frame(s,frame):
    t,action,quotes,side,size=frame
    s["t"]=t
    identity=f'M{s["cursor"]}'
    if action in ("cross","close"):
        auction(s,identity)
        if action=="close":
            s["closed"]=s["last"] or s["prev"]
            s["book"]={}
            for o in list(active_orders(s)):
                if o["kind"]=="限价" or not crosses(o["side"],o["p"],s["closed"]): cancel(s,o,True)
        return
    if action=="end":
        for o in list(active_orders(s)): cancel(s,o,True)
        s["book"]={}
        return
    # A quote round replaces the previous dealer orders. Displayed size is real for this round.
    s["book"]={}
    after=action=="after"
    kind="收盘定价" if after else "限价"
    if after: quotes=[[BUY,s["closed"],size],[SELL,s["closed"],size]]
    for i,(direction,p,q) in enumerate(quotes):
        ident=f"{identity}.{i+1}"
        s["seq"]+=1
        avail=q
        if action=="flow" or after:
            avail=background_flow(s,direction,p,q,ident,kind)
        s["book"][ident]=dict(id=ident,side=direction,p=p,n=q,avail=avail,seq=s["seq"],kind=kind)
    if action!="flow" and not after: return
    opp=SELL if side==BUY else BUY
    levels=ordered([x for x in s["book"].values() if x["side"]==opp],opp)
    if not levels: return
    limit=levels[min(2,len(levels)-1)]["p"]
    background_flow(s,side,limit,size,identity,kind)
    for bg in levels:
        if not size or not crosses(side,limit,bg["p"]): break
        q=min(size,bg["n"])
        record_price(s,bg["p"],q,bg["id"])
        bg["n"]-=q; size-=q
    trim_book(s)


def advance(s,frames,target):
    if type(target)!=int or not s["t"]<=target<=END: raise ValueError("时钟只能向前推进至当日收盘")
    while s["cursor"]<len(frames) and frames[s["cursor"]][0]<=target:
        frame=frames[s["cursor"]]; s["cursor"]+=1
        consume_frame(s,frame)
    s["t"]=target


def bar(s):
    ticks=s["public"]; prices=[x[1] for x in ticks]
    last=s["closed"] or s["last"] or s["prev"]
    return dict(date=s["day"],open=prices[0] if prices else last,high=max(prices,default=last),
                low=min(prices,default=last),close=last,vol=sum(x[2] for x in ticks),
                amount=sum(x[1]*x[2] for x in ticks),source="实验" if s["mode"]=="lab" else "模拟")
