"""Read-only reconciliation of exchange prints, order execution and account balances."""
from collections import Counter, defaultdict
from datetime import time

from . import replay
from . import trading as m


def check(label, unit, count, differences, method, pending="等待记录"):
    return dict(label=label,unit=unit,count=count,errors=len(differences),
                first=next(iter(differences),""),method=method,
                status="有差异" if differences else "一致" if count else pending)


def execution_checks(s):
    totals=defaultdict(Counter)
    accounts=[dict(cash=a["initial"],shares=0,cost=0,realized=0,today=0) for a in s["accounts"]]
    if s["mode"]=="lab":
        accounts[1].update(cash=0,shares=10000,cost=s["accounts"][1]["initial"])
    for initial,a in zip(accounts,s["accounts"]):
        if "initialCash" in a: initial.update(cash=a["initialCash"],shares=a["initialShares"],cost=a["initialCost"])
    running=[a["cash"] for a in accounts]
    orders={o["id"]:o for o in s["orders"]}
    bad_orders=set()
    reserved_cash=Counter()
    reserved_shares=Counter()
    expected_cash=Counter()
    for t in s["trades"]:
        key=t["id"]
        order=orders.get(key)
        if not order or order["who"]!=t["who"] or order["side"]!=t["side"]:
            bad_orders.add(key)
            continue
        qty=t["n"]
        value=qty*t["p"]
        fees=sum(t["fees"])
        buy=t["side"]=="B"
        if qty<=0 or not m.crosses(t["side"],order["p"],t["p"]): bad_orders.add(key)
        totals[key].update(qty=qty,gross=value)
        totals[key].update(dict(enumerate(t["fees"])))
        a=accounts[t["who"]]
        cash=-value-fees if buy else value-fees
        expected_cash[(t["who"],key,t["day"],t["t"],cash)]+=1
        a["cash"]+=cash
        if buy:
            a["shares"]+=qty
            a["cost"]+=value+fees
            if t["day"]==s["day"]: a["today"]+=qty
        elif a["shares"]>=qty>0:
            cost=(2*a["cost"]*qty+a["shares"])//(2*a["shares"])
            a["realized"]+=cash-cost
            a["cost"]-=cost
            a["shares"]-=qty
        else:
            bad_orders.add(key)
    for key,o in orders.items():
        v=totals[key]
        fee=m.fees(v["gross"],o["side"],s["mode"]=="lab")
        if fee!=o["fees"]: bad_orders.add(key)
        if o["left"] and o["side"]=="B":
            rest=o["left"]*o["p"]
            maximum=m.fees(v["gross"]+rest,"B",s["mode"]=="lab")
            reserved_cash[o["who"]]+=rest+sum(maximum)-sum(fee)
        elif o["left"]: reserved_shares[o["who"]]+=o["left"]
        if (v["qty"]+o["left"]+o["canceled"]!=o["n"] or v["gross"]!=o["gross"]
                or [v[i] for i in range(3)]!=o["fees"] or min(o["left"],o["canceled"])<0):
            bad_orders.add(key)
    journal=Counter((r["who"],r["id"],r["day"],r["t"],r["amount"]) for r in s["ledger"]
                    if r["kind"] in ("买入成交","卖出成交"))
    bad_accounts={x[0] for x in (journal-expected_cash)} | {x[0] for x in (expected_cash-journal)}
    for row in s["ledger"]:
        i=row["who"]
        running[i]+=row["amount"]
        if row["cash"]!=running[i]: bad_accounts.add(i)
    participating={i for i,a in enumerate(s["accounts"]) if a.get("registered")}
    participating.update(o["who"] for o in orders.values())
    for i in participating:
        current=m.holdings(s,i)
        if any(current[k]!=v for k,v in accounts[i].items()) or min(current["free"],current["sellable"])<0:
            bad_accounts.add(i)
        mark=current.get("closingMark") or s["closed"] or s["last"] or s["prev"]
        equity=accounts[i]["cash"]+accounts[i]["shares"]*mark
        if (reserved_cash[i]!=current["locked"] or reserved_shares[i]!=current["stockLocked"]
                or current["free"]!=accounts[i]["cash"]-reserved_cash[i]
                or current["sellable"]!=accounts[i]["shares"]-accounts[i]["today"]-reserved_shares[i]):
            bad_accounts.add(i)
        if equity!=current["equity"] or current["profit"]!=current["realized"]+current["floating"]:
            bad_accounts.add(i)
    return [
        check("委托与成交","张",len(orders),[f"委托 #{i}" for i in sorted(bad_orders)],
              "逐张核对买卖方向、成交限价、成交金额、费用及已成、待成、撤余股数。"),
        check("账户与流水","户",len(participating),[f"账户序号 {i+1}" for i in sorted(bad_accounts)],
              "由成交重算现金、成本、盈亏和当日买入，由余单重算冻结及可卖数量，再核对资金流水。","等待开户"),
    ]


def lab_prints(s):
    trades=Counter((t["t"],str(t["id"]),t["peer"],t["p"],t["n"]) for t in s["trades"] if t["day"]==s["day"])
    orders={str(o["id"]):o for o in s["orders"]}
    # Rebuild the day from original order arrivals and cancellation events, ignoring fill events.
    waiting={}
    expected=[]
    for r in s["ledger"]:
        if r["day"]!=s["day"]: continue
        order_id=str(r["id"])
        if r["kind"] in ("已撤","部成部撤","到期","部成到期"):
            waiting.pop(order_id,None)
        if r["kind"]!="委托冻结" or order_id not in orders: continue
        o=orders[order_id]
        buy=o["side"]=="B"
        contra=[orders[k] for k in waiting if orders[k]["side"]!=o["side"]]
        contra.sort(key=lambda v:(v["p"] if buy else -v["p"],v["seq"]))
        left=o["n"]
        for other in contra:
            if not left or (other["p"]>o["p"] if buy else other["p"]<o["p"]): break
            k=str(other["id"])
            quantity=min(left,waiting[k])
            expected.append([r["t"],other["p"],quantity,k+"/"+order_id])
            left-=quantity
            waiting[k]-=quantity
            if not waiting[k]: del waiting[k]
        if left: waiting[order_id]=left
    bad=[]
    for i,(t,p,n,ref) in enumerate(s["public"],1):
        maker,_,taker=ref.partition("/")
        a,b=orders.get(maker),orders.get(taker)
        valid=(a and b and a["seq"]<b["seq"] and a["side"]!=b["side"] and a["who"]!=b["who"]
               and a["p"]==p and m.crosses(b["side"],b["p"],p))
        for owner,peer in ((maker,taker),(taker,maker)):
            leg=(t,owner,peer,p,n)
            if trades[leg]<=0: valid=False
            else: trades[leg]-=1
        if not valid or i>len(expected) or expected[i-1]!=[t,p,n,ref]: bad.append(f"当日第 {i} 笔")
    if len(expected)>len(s["public"]): bad.append(f"缺少第 {len(s['public'])+1} 笔起的成交")
    if any(trades.values()): bad.append("存在未与公共成交配对的账户成交")
    return check("公共成交与双方回报","笔",len(s["public"]),bad,
                 "按原委托和撤单独立重建价格、时间队列，再与市场逐笔、买方和卖方回报核对定价、次序及股数。")


def market_check(actual,reference,method):
    count=max(len(actual),len(reference))
    differences=[f"当日第 {i+1} 笔" for i in range(count)
                 if i>=len(actual) or i>=len(reference) or actual[i]!=reference[i]]
    return check("当日市场逐笔","笔",count,differences,method)


def report(s,frames=None,raw=None,bar=None):
    results=execution_checks(s)
    if s["mode"]=="lab":
        market=lab_prints(s)
    elif s["mode"]=="sim":
        idle=m.initial("sim",s["day"],s["prev"])
        m.advance(idle,frames,s["t"])
        market=market_check(s["public"],idle["public"],"用封存的背景订单流空跑到当前时刻，逐笔比较时间、价格、股数和标识。")
    elif s["day"]==replay.SAMPLE:
        cutoff=round(s["t"]*1000)
        reference=[]
        for r in raw:
            stamp=time.fromisoformat(r[0])
            ms=((stamp.hour*60+stamp.minute)*60+stamp.second)*1000+stamp.microsecond//1000
            if ms>cutoff: break
            reference.append((ms,r[1],r[2],r[3],str(r[6])))
        observed=[(round(t*1000),p,n,p*n,ident) for t,p,n,ident in s["public"]]
        market=market_check(observed,reference,"按原始样本独立解析毫秒时间，逐笔核对当时已公布的成交时间、价格、股数、成交额和序号。")
    else:
        closed=s["closed"] is not None
        result=m.bar(s)
        fields={"open":"开盘价","high":"最高价","low":"最低价","close":"收盘价","vol":"成交量","amount":"成交额"}
        bad=[name for k,name in fields.items() if closed and result[k]!=bar[k]]
        market=check("历史日线六项","项",len(fields) if closed else 0,bad,
                     "该日盘中逐笔由日线重建。收盘后与 Excel 核对开高低收及成交量额。","待收盘")
    return dict(day=s["day"],t=s["t"],checks=[*results,market])
