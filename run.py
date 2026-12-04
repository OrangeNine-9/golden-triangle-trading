"""金三角交易系统 · localhost web server (Python + openpyxl)."""
import argparse
from contextlib import closing
from decimal import Decimal
import json
import random
import secrets
import sqlite3
import sys
import zlib
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from openpyxl import load_workbook
from src import trading as m
from src import replay, accounts, tick_detail, reconcile, storage

ROOT=Path(__file__).resolve().parent
DATA=ROOT/"data"
DB=DATA/"market.sqlite"
WORKBOOK=DATA/"工商银行历史数据.xlsx"
BASE="2026-11-30"


@lru_cache(maxsize=1)
def historical():
    wb=load_workbook(WORKBOOK,read_only=True,data_only=True)
    try:
        bars=[]
        for dt,op,cl,hi,lo,hands,amount,*_ in list(wb["历史日线"].values)[1:]:
            bars.append(dict(date=dt.date().isoformat(),open=round(op*100),close=round(cl*100),
                             high=round(hi*100),low=round(lo*100),vol=int(hands)*100,amount=round(amount*100),prev=round(_[0]*100),source="真实"))
        ticks=[[r[1],round(r[2]*100),r[3],round(r[4]*100),r[5],r[6],r[8],r[9],r[7],r[10],r[11]]
               for r in list(wb["逐笔成交样本"].values)[1:]]
        audit=dict(list(wb["来源与处理"].values)[1:])
        return bars,ticks,{k:audit[k] for k in ("历史范围与锚点","追加日线与取数时间","追加核验","日线交叉核对","逐笔核验","样本量额差异","验证边界") if k in audit}
    finally:
        wb.close()


@lru_cache(maxsize=1)
def cover_history():
    from datetime import date
    bars=historical()[0]
    end=date.fromisoformat(bars[-1]["date"])
    result={}
    for years in (1,3,5):
        try: start=end.replace(year=end.year-years)
        except ValueError: start=end.replace(year=end.year-years,day=28)
        selected=[b for b in bars if b["date"]>=start.isoformat()]
        candles=[];previous_key=None
        for b in selected:
            d=date.fromisoformat(b["date"])
            key=d.isocalendar()[:2] if years!=5 else (d.year,d.month)
            if key!=previous_key:
                candles.append({k:b[k] for k in ("date","open","high","low","close","vol")})
                previous_key=key
            else:
                c=candles[-1]
                c.update(date=b["date"],high=max(c["high"],b["high"]),low=min(c["low"],b["low"]),
                         close=b["close"],vol=c["vol"]+b["vol"])
        result[years]=dict(first=selected[0]["date"],last=bars[-1]["date"],period="月 K" if years==5 else "周 K",bars=candles)
    return result


@lru_cache(maxsize=1)
def valuations():
    with closing(load_workbook(WORKBOOK, read_only=True, data_only=True)) as book:
        if "估值参数" in book.sheetnames:
            return list(book["估值参数"].values)[1:]
    from src.prepare_history import valuation_rows
    return valuation_rows()


@lru_cache(maxsize=1)
def sample_ordered():
    ticks = historical()[1]
    if not ticks:
        raise ValueError("此场次使用真实逐笔，请导入完整工行底表并重新启动")
    return tick_detail.rows_for_real(ticks)


def uses_sample(s):
    # Sessions created before the offline daily mode always had the original sample.
    return s["day"] == replay.SAMPLE and s.get("realSample", True)


def pack(obj):
    return zlib.compress(json.dumps(obj,ensure_ascii=False,separators=(",",":")).encode(),1)


def unpack(blob):
    return json.loads(zlib.decompress(blob))


def initialize(path=None):
    DATA.mkdir(exist_ok=True)
    with closing(sqlite3.connect(path or DB,timeout=12)) as db, db:
        db.executescript("""CREATE TABLE IF NOT EXISTS session(mode TEXT PRIMARY KEY, state BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS day(mode TEXT, date TEXT, tape BLOB, archive BLOB, PRIMARY KEY(mode,date));
        CREATE TABLE IF NOT EXISTS account_name(name TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS closed_account(id INTEGER PRIMARY KEY, system TEXT, name TEXT, day TEXT, equity INTEGER, state BLOB);
        CREATE TABLE IF NOT EXISTS history_save(id TEXT PRIMARY KEY, start TEXT, day TEXT, names TEXT, state BLOB);""")
        db.execute("begin immediate")
        for mode in storage.MODES:
            if not db.execute("select 1 from session where mode=?",(mode,)).fetchone():
                db.execute("insert into session values(?,?)",(mode,pack(new_session(db,mode))))
        accounts.migrate(db,pack,unpack)


def new_session(db,mode):
    bars=historical()[0]
    anchor=replay.SAMPLE if mode=="history" else BASE
    b=bars[-1] if mode=="sim" else next(b for b in bars if b["date"]==anchor)
    historical_mode=mode=="history"
    s=m.initial("lab" if mode=="auto" else mode,b["date"] if historical_mode else m.next_date(b["date"]),
                b["prev"] if historical_mode else b["close"])
    s["room"]=mode
    for a in s["accounts"]: a["registered"]=False
    if mode=="sim": s["anchorDay"]=b["date"]
    if mode=="auto": s["demo"]={"seed":42,"index":0,"log":[]}
    start_day(db,s,"随机")
    return s


@lru_cache(maxsize=4)
def test_database(path):
    initialize(path)
    return path


def database(workspace):
    if workspace=="main": return DB
    if workspace=="test": return test_database(DB.with_name(DB.stem+"-test.sqlite"))
    raise ValueError("账本无效")


def clear_records(db,body):
    workspace,mode,scope=body.get("workspace"),body.get("mode"),body.get("scope")
    if workspace not in ("main","test") or mode not in storage.MODES or body.get("confirm") is not True:
        raise ValueError("请先确认目标账本与清理范围")
    if scope=="mode": modes=(mode,)
    elif scope=="all" and workspace=="test": modes=storage.MODES
    else: raise ValueError("仅测试账本支持整本清空")
    states={key:unpack(db.execute("select state from session where mode=?",(key,)).fetchone()[0]) for key in modes}
    if body.get("revisions")!={key:s["rev"] for key,s in states.items()}:
        return False
    for key,s in states.items(): storage.discard_mode(db,key,s,unpack)
    if scope=="all": db.execute("delete from account_name")
    for key,previous in states.items():
        fresh=new_session(db,key)
        fresh["rev"]=previous["rev"]+1
        db.execute("update session set state=? where mode=?",(pack(fresh),key))
    return True


def start_day(db,s,style):
    s["style"]=style
    if s["mode"]=="sim":
        s["openingAccounts"]=[dict(a,registered=a.get("registered",False)) for a in s["accounts"]]
        s["dayRound"]=1
    frames=m.tape(secrets.randbits(64),s["prev"],style) if s["mode"]=="sim" else []
    if s["mode"]=="history":
        b=next(b for b in historical()[0] if b["date"]==s["day"])
        ticks = historical()[1]
        s["realSample"] = s["day"] == replay.SAMPLE and bool(ticks)
        frames=replay.frames(b,ticks)
        s["depthKey"]=None
    db.execute("insert into day(mode,date,tape) values(?,?,?)",(s.get("room",s["mode"]),s["day"],pack(frames)))
    if frames: advance(s,frames,m.START)


def opening_accounts(db,s):
    if "openingAccounts" in s:
        return [a.copy() for a in s["openingAccounts"]]
    # Older sessions have the previous close, before overnight shares become available.
    if not s["archives"]:
        return [dict(m.account("模拟账户 01",10000000,0,s["prev"]),registered=False)]
    prior=s["archives"][-1]["date"]
    row=db.execute("select archive from day where mode='sim' and date=?",(prior,)).fetchone()
    if not row or not row[0]:
        raise ValueError("缺少上日结算记录，无法还原当日开盘账户")
    derived={"locked","free","sellable","stockLocked","equity","profit","floating"}
    wallets=[]
    for snapshot in unpack(row[0])["accounts"]:
        a={k:v for k,v in snapshot.items() if k not in derived}
        a["today"]=0
        a.setdefault("registered",a["name"]!="模拟账户 01")
        wallets.append(a)
    return wallets


def restart_future_day(db,s,body):
    if body.get("day")!=s["day"] or body.get("round")!=s.get("dayRound",1):
        raise ValueError("交易日或轮次已变更，请重新核对")
    style=body.get("style",s["style"])
    if style not in m.STYLES: raise ValueError("行情风格无效")
    day=s["day"]
    def minute_closes(frames):
        market=m.initial("sim",day,s["prev"])
        m.advance(market,frames,m.END)
        return {int(t)//60:p for t,p,_,_ in market["public"]}
    old_path=minute_closes(read_tape(db,s))
    for _ in range(8):
        frames=m.tape(secrets.randbits(64),s["prev"],style)
        if minute_closes(frames)!=old_path: break
    else:
        raise ValueError("未生成不同的分时走势，请重新尝试")

    wallets=opening_accounts(db,s)
    old_names={a["name"].casefold() for a in s["accounts"] if a.get("registered")}
    keep_names={a["name"].casefold() for a in wallets if a.get("registered")}
    db.executemany("delete from account_name where name=?",[(name,) for name in old_names-keep_names])
    db.execute("delete from closed_account where system='sim' and day=?",(day,))
    db.execute("update day set tape=? where mode='sim' and date=?",(pack(frames),day))
    for key in ("orders","trades","ledger"):
        s[key]=[r for r in s[key] if r["day"]!=day]
    # Keep the sequence high-water mark so discarded order IDs cannot target a new order.
    s.update(accounts=wallets,openingAccounts=[a.copy() for a in wallets],
             dayRound=s.get("dayRound",1)+1,style=style,t=m.START,cursor=0,book={},
             last=None,closed=None,public=[],news=[],newsKey=secrets.token_hex(8))
    advance(s,frames,m.START)


def market_end(s):
    if s["mode"] != "history":
        return m.END
    if uses_sample(s):
        # The closing prints in the sample arrive a fraction of a second after 15:00.
        return max(m.CLOSE, replay.clock(sample_ordered()[-1][0]))
    return m.CLOSE


def advance(s,frames,target):
    if s["mode"]!="history": return m.advance(s,frames,target)
    if type(target) not in (int,float) or not s["t"]<=target<=m.END:
        raise ValueError("时钟只允许向前")
    target=max(s["t"],min(target,market_end(s)))
    while s["cursor"]<len(frames) and frames[s["cursor"]][0]<=target:
        f=frames[s["cursor"]]; s["cursor"]+=1; replay.consume(s,f)
    s["t"]=target


@lru_cache(maxsize=4)
def decode_frames(blob):
    return unpack(blob)


def read_tape(db,s):
    row=db.execute("select tape from day where mode=? and date=?",(s.get("room",s["mode"]),s["day"])).fetchone()
    return decode_frames(row[0])


def day_news(s):
    rng = random.Random("news-v2/"+s["day"]+s.get("newsKey",""))
    items = [
        ("偏多","存款挂牌利率下调，工行负债成本有望回落","若定期存款到期后以较低利率续存，利息支出可能下降。"),
        ("偏空","贷款报价利率下调，工行存量贷款面临重定价","资产收益率可能先于存款成本下行，净息差承压。"),
        ("分化","降准预期升温，市场关注银行信贷投放","释放的流动性有助于放贷，收益仍取决于有效融资需求。"),
        ("偏多","基建项目融资需求回暖，工行对公业务受关注","重大项目提款可能带动中长期贷款余额增长。"),
        ("偏空","部分行业偿债压力上升，关注工行信用成本","企业现金流转弱可能增加计提减值准备的压力。"),
        ("分化","加息预期升温，工行存贷两端面临重定价","贷款利息收入和存款利息支出调整的速度可能不同。"),
        ("偏多","跨境结算需求增加，工行手续费收入受关注","企业跨境收付更活跃，有助于扩大结算服务规模。"),
        ("偏空","按揭提前还款增多，工行零售贷款增速承压","提前偿还的按揭需要新的优质信贷需求承接。"),
        ("分化","人民币汇率波动，企业外汇避险需求升温","结售汇业务机会增加的同时，风险管理要求也会上升。"),
        ("偏多","养老金业务扩容，工行托管与代销业务受关注","长期资金入市可能带来托管与财富管理服务需求。"),
        ("分化","国债收益率回落，关注工行债券投资组合","存量债券价格可能上涨，再投资收益率也可能下降。"),
        ("偏空","定期存款竞争升温，银行揽储成本受关注","高成本存款占比上升可能抵消部分资产端收益。"),
    ]
    rng.shuffle(items)
    start=m.CONT if s["mode"]=="lab" else m.START
    times = [start+60,start+300,35000,36600,38400,40500,47000,48900,51000,53500]
    return [[t,*item] for t,item in zip(times,items) if t<=s["t"]]


def state_view(s):
    v={k:value for k,value in s.items() if k not in ("book","accounts","orders","trades","ledger","newsKey","public","openingAccounts")}
    lab=s["mode"]=="lab"
    v["accounts"]=[m.holdings(s,i) for i in range(len(s["accounts"]))]
    v["orders"]=s["orders"][-250:][::-1]
    recent={}
    if not lab:
        for order in reversed(s["orders"]):
            group=recent.setdefault(order["who"],[])
            if len(group)<3: group.append(order)
    v["recentByAccount"]=recent
    v["trades"]=s["trades"][-250:][::-1]; v["ledger"]=s["ledger"][-250:][::-1]
    active=list(m.active_orders(s))
    v["working"]=[dict(o, reserve=m.reserved(o,lab)) for o in reversed(active)]
    v["levels"]=active if lab else [dict(r,avail=min(r["avail"],r["n"])) for r in s["book"].values()]
    if lab:
        v["latestSweep"]=next((o for o in reversed(s["orders"]) if o["day"]==s["day"] and o.get("sweep")),None)
    v["summary"]=m.bar(s)
    cutoff = s["day"] if s["mode"]=="history" else s.get("anchorDay",BASE)
    basis = next((v for v in reversed(valuations()) if v[0]<=cutoff), None)
    v["valuation"] = dict(year=basis[1],eps=basis[2],shares=basis[3],ttm=basis[4],totalShares=(basis[6] if len(basis)>6 else 356406257089)) if basis else {}
    points=[]
    volume=amount=0
    first_visible=max(0,len(s["public"])-500) if lab else 0
    for index,(t,p,n,_) in enumerate(s["public"]):
        volume+=n
        amount+=p*n
        if index<first_visible: continue
        bucket_volume=n
        if not lab and points and int(points[-1][0])//60==int(t)//60:
            bucket_volume+=points.pop()[2]
        points.append([t,p,bucket_volume,amount/volume])
    v["points"]=points
    v["public"]=s["public"][-80:]
    v["printCount"]=len(s["public"])
    v["source"]=("真实逐笔 · 模拟盘口" if uses_sample(s) else "真实日线 · 合成逐笔") if s["mode"]=="history" else ("双账户报价" if lab else "随机订单流")
    v["lastDay"]=historical()[0][-1]["date"]
    v["acceptedKinds"]=m.accepted_kinds(s["mode"],s["t"])
    v["marketEnd"]=market_end(s)
    v["phase"]="连续竞价" if lab else m.phase(s["t"])
    if s["mode"]=="history" and s["closed"] is not None:
        v["phase"]="已收盘"
    v["news"]=day_news(s)
    return v


def match_detail(s,index):
    """Explain one completed two-account match from its public print and original orders."""
    prints=s["public"]
    if s["mode"]!="lab" or not 0<=index<len(prints):
        raise ValueError("没有这笔双账户成交")
    t,price,qty,pair=prints[index]
    maker_id,taker_id=map(int,pair.split("/"))
    remaining={o["id"]:o["n"] for o in s["orders"] if o["id"] in (maker_id,taker_id)}
    for i in range(index):
        _,_,size,previous=prints[i]
        for key in map(int,previous.split("/")):
            if key in remaining: remaining[key]-=size
    def leg(order):
        return dict(id=order["id"],name=s["accounts"][order["who"]]["name"],side=order["side"],
                    limit=order["p"],entered=order["t"],before=remaining[order["id"]],
                    after=remaining[order["id"]]-qty)
    legs={o["id"]:leg(o) for o in s["orders"] if o["id"] in remaining}
    return dict(date=s["day"],index=index,total=len(prints),t=t,price=price,qty=qty,
                maker=legs[maker_id],taker=legs[taker_id])


def random_order(s, rng, active):
    """Choose one affordable order; prefer the opposite best quote on some draws."""
    choices = []
    mark = s["last"] or s["prev"]
    for who in range(2):
        balance = m.holdings(s, who)
        for side in (m.BUY, m.SELL):
            opposite = m.SELL if side == m.BUY else m.BUY
            book = m.ordered([o for o in active if o["side"] == opposite], opposite)
            price = max(1, mark + rng.randint(-5, 5))
            if book and rng.random() < .72:
                offset = rng.randrange(3)
                price = max(1, book[0]["p"] + (offset if side == m.BUY else -offset))
            if any(o["who"] == who and m.crosses(side, price, o["p"]) for o in book):
                continue
            shares = balance["free"] // price if side == m.BUY else balance["sellable"]
            # Classic seed exercises keep their original scale; custom wallets quote in proportion to capital.
            cap=min(10000,max(1,balance["initial"]//1200000)) if "initialCash" in balance else 8
            lots = min(cap, shares // 100)
            if lots:
                choices.append(dict(who=who, side=side, price=str(Decimal(price) / 100),
                                    qty=rng.randint(1, lots) * 100))
    return rng.choice(choices) if choices else None


def auto_step(db, s):
    demo = s["demo"]
    daily_steps = 40
    index = demo["index"]
    if index and index % daily_steps == 0:
        act(db, s, {"action": "next"})
    minute = (index % daily_steps) * 239 // (daily_steps - 1)
    s["t"] = m.CONT + minute * 60 if minute < 120 else m.PM + (minute - 120) * 60
    rng = random.Random(f'lab/v1/{demo["seed"]}/{index}')
    active = list(m.active_orders(s))
    request = None
    if not active or rng.random() >= .17:
        request = random_order(s, rng, active)
    if request:
        before = len(s["public"])
        m.submit(s, request)
        order = s["orders"][-1]
        verb = "买入" if order["side"] == m.BUY else "卖出"
        name = s["accounts"][order["who"]]["name"]
        message = f'{name} 报{verb} #{order["id"]}，{order["n"]} 股，限价 {order["p"]/100:.2f} 元。'
        fills = s["public"][before:]
        if fills:
            for _, price, qty, ref in fills:
                resting = ref.split("/")[0]
                message += f' 与在簿 #{resting} 成交 {qty} 股，按该单报价 {price/100:.2f} 元成交。'
            if order["left"]:
                message += f' 剩余 {order["left"]} 股继续挂单。'
        else:
            opposite = m.SELL if order["side"] == m.BUY else m.BUY
            queue = m.ordered([o for o in active if o["side"] == opposite], opposite)
            if queue:
                message += f' 对手最优报价 {queue[0]["p"]/100:.2f} 元，价格未交叉。'
            else:
                message += ' 对手一侧暂无挂单。'
            message += ' 委托入簿等候，最新成交价保持原值。'
    elif active:
        order = rng.choice(active)
        m.cancel(s, order)
        name = s["accounts"][order["who"]]["name"]
        message = f'{name} 撤销 #{order["id"]} 的剩余 {order["canceled"]} 股，冻结资产释放。'
    else:
        message = "两户当前均无可申报的整手数量，等待下一交易日。"
    demo["index"] = index + 1
    demo["log"].append([index + 1, s["day"], message])
    demo["log"] = demo["log"][-80:]


def switch_history(db, s, body):
    resuming = body.get("action") == "resume"
    current = s.get("room","history")
    if resuming:
        row = db.execute("select state from history_save where id=?", (body.get("scene"),)).fetchone()
        if not row:
            raise ValueError("未找到历史场次")
        new = unpack(row[0])
    else:
        day = body.get("date","")
        bar = next((b for b in historical()[0] if b["date"]==day and day>=replay.SAMPLE), None)
        if not bar:
            raise ValueError("请选择交易日列表中的日期")
        new = m.initial("history", day, bar["prev"])
        new.update(room="history-"+secrets.token_hex(8), startDay=day)
        for a in new["accounts"]: a["registered"] = False
        start_day(db, new, "随机")
    names = [a["name"] for a in s["accounts"] if a.get("registered")]
    if names or s["orders"] or s["archives"] or s["t"]!=m.START:
        first = s.get("startDay") or (s["archives"][0]["date"] if s["archives"] else s["day"])
        db.execute("insert or replace into history_save values(?,?,?,?,?)",
                   (current,first,s["day"],"、".join(names),pack(s)))
    else:
        db.execute("delete from day where mode=?", (current,))
    if resuming: db.execute("delete from history_save where id=?", (new["room"],))
    rev = s["rev"]
    s.clear(); s.update(new,rev=rev)


def start_demo(db,s,seed,configs=None):
    if configs is not None:
        if not isinstance(configs,list) or len(configs)!=2: raise ValueError("请配置两个演示账户的初始资产")
        configs=[accounts.opening_assets(c,m.ANCHOR) for c in configs]
    if type(seed)!=int or not 0<=seed<=2147483647:
        raise ValueError("请输入 0 至 2147483647 的整数种子")
    round_no=s.get("demo",{}).get("round",0)+1
    for wallet in s["accounts"]:
        if wallet.get("systemOwned"):
            db.execute("delete from account_name where name=?",(wallet["name"].casefold(),))
    while True:
        roles=("A 户","B 户") if configs else ("资金户","持股户")
        names=[f"系统{round_no:06d}·{role}" for role in roles]
        if not db.execute("select 1 from account_name where name in (?,?)",names).fetchone(): break
        round_no+=1
    db.execute("delete from day where mode='auto' or mode glob 'auto-[0-9a-f]*'")
    rev=s["rev"];s.clear();s.update(m.initial("lab",m.next_date(BASE),m.ANCHOR))
    s.update(room="auto",rev=rev,demo={"seed":seed,"round":round_no,"index":0,"log":[]})
    for i,(wallet,name) in enumerate(zip(s["accounts"],names)):
        if configs: wallet.update(configs[i])
        accounts.named(wallet,accounts.reserve_name(db,name),s["day"])
        wallet["systemOwned"]=True
    start_day(db,s,"随机")


def close_accounts(db,s,body):
    who = body.get("who")
    accounts.require_account(s,who)
    if body.get("confirmName") != s["accounts"][who]["name"]:
        raise ValueError("请核对待销户的账户名称")
    if s["mode"] != "lab":
        accounts.archive_account(db,s,who,s["mode"],pack)
        return
    if body.get("pair") is not True:
        raise ValueError("双账户实验须确认两户一同封存")
    for owner in range(2):
        accounts.archive_account(db,s,owner,"lab",pack)
    db.execute("update day set mode=? where mode='lab'",("lab-closed-"+secrets.token_hex(8),))
    rev=s["rev"];s.clear();s.update(m.initial("lab",m.next_date(BASE),m.ANCHOR),room="lab",rev=rev)
    for a in s["accounts"]: a["registered"]=False
    start_day(db,s,"随机")


def ladder_orders(s,body):
    if s.get("room")!="lab": raise ValueError("阶梯报价仅用于双账户手动交易")
    count,step=body.get("levels"),body.get("stepTicks")
    if type(count)!=int or not 2<=count<=10 or type(step)!=int or not 1<=step<=100:
        raise ValueError("选择 2 至 10 档，档距为 1 至 100 分")
    try: first=Decimal(str(body.get("price")))
    except ArithmeticError: raise ValueError("起始价无效") from None
    if not first.is_finite() or not Decimal(".01")<=first<=1000000 or first*100!=int(first*100):
        raise ValueError("起始价须为正数并精确到分")
    side=body.get("side")
    delta=Decimal(step if side=="S" else -step)/100
    return [dict(who=body.get("who"),side=side,qty=body.get("qty"),price=str(first+i*delta)) for i in range(count)]


def act(db,s,body):
    command=body.get("action")
    lab=s["mode"]=="lab"
    if s.get("room")=="auto" and command in ("close_account","account"):
        raise ValueError("演示账户在每轮开始时由系统自动更换")
    if command=="close_account":
        close_accounts(db,s,body)
        return
    if command=="account":
        accounts.open_accounts(db,s,body)
        return
    if command=="auto_step": accounts.require_account(s,0)
    if s.get("room")=="auto" and command not in ("auto_step","auto_seed","next"):
        raise ValueError("随机演示由两户自动报价")
    if command=="auto_step" and s.get("room")=="auto":
        auto_step(db,s)
    elif command=="auto_seed" and s.get("room")=="auto":
        start_demo(db,s,body.get("seed"),body.get("endowments"))
    elif command in ("submit","ladder"):
        batch=ladder_orders(s,body) if command=="ladder" else body.get("orders")
        if not isinstance(batch,list) or not 1<=len(batch)<=(10 if command=="ladder" else 2) or (len(batch)>1 and not lab):
            raise ValueError("委托数量不正确")
        if lab and s["room"]=="lab":
            s["t"]=min(s["t"]+60,m.CALL-1)
            if m.LUNCH<=s["t"]<m.PM: s["t"]=m.PM
        for order in batch:
            accounts.require_account(s,order.get("who"))
            m.submit(s,order)
    elif command=="cancel":
        accounts.require_account(s,body.get("who"))
        o=next((o for o in m.active_orders(s) if o["id"]==body.get("id") and o["who"]==body.get("who")),None)
        if not o: raise ValueError("该账户没有这笔可撤委托")
        m.cancel(s,o)
    elif command in ("choose","resume") and s["mode"]=="history":
        switch_history(db,s,body)
    elif command in ("advance","step") and not lab:
        frames=read_tape(db,s)
        target=body.get("target") if command=="advance" else (frames[s["cursor"]][0] if s["cursor"]<len(frames) else m.END)
        advance(s,frames,target)
    elif command=="restart_day" and s["mode"]=="sim":
        restart_future_day(db,s,body)
    elif command=="next":
        style=body.get("style","随机")
        if style not in m.STYLES: raise ValueError("行情风格无效")
        nextday=m.next_date(s["day"])
        if s["mode"]=="history":
            nextday=next((b["date"] for b in historical()[0] if b["date"]>s["day"]),None)
            if not nextday: raise ValueError("已到历史底表最后一个交易日")
        if not lab: advance(s,read_tape(db,s),m.END)
        for o in list(m.active_orders(s)): m.cancel(s,o,True)
        bar=m.bar(s)
        archive={"bar":bar,"public":s["public"],"accounts":[m.holdings(s,i) for i in range(len(s["accounts"]))],
                 "news":state_view(s)["news"]}
        db.execute("update day set archive=? where mode=? and date=?",(pack(archive),s.get("room",s["mode"]),s["day"]))
        s["archives"].append(bar)
        for a in s["accounts"]: a["today"]=0
        s.update(day=nextday,prev=next((b["prev"] for b in historical()[0] if s["mode"]=="history" and b["date"]==nextday),bar["close"]),last=None,closed=None,newsKey=secrets.token_hex(5),
                 t=m.CONT if lab else m.START,cursor=0,book={},public=[])
        start_day(db,s,style)
    else: raise ValueError("未知操作")


class Handler(BaseHTTPRequestHandler):
    def reply(self,code,data,kind="application/json; charset=utf-8"):
        if not isinstance(data,bytes): data=json.dumps(data,ensure_ascii=False,separators=(",",":")).encode()
        self.send_response(code); self.send_header("Content-Type",kind)
        self.send_header("Cache-Control","no-store"); self.send_header("Content-Length",str(len(data)))
        self.end_headers(); self.wfile.write(data)

    def do_GET(self):
        url=urlsplit(self.path); q=parse_qs(url.query)
        mode=q.get("mode",["lab"])[0]
        if mode not in ("sim","lab","history","auto"): return self.reply(400,{"error":"模式无效"})
        try:
            if url.path=="/wordmark.svg":
                return self.reply(200,(ROOT/"resources"/"wordmark.svg").read_bytes(),"image/svg+xml")
            if url.path=="/favicon.ico":
                return self.reply(200,(ROOT/"resources"/"app.ico").read_bytes(),"image/x-icon")
            if url.path in ("/","/app.js","/style.css"):
                name,typ={"/":("index.html" if q.get("mode") else "home.html","text/html"),"/app.js":("app.js","text/javascript"),"/style.css":("style.css","text/css")}[url.path]
                return self.reply(200,(ROOT/"src"/name).read_bytes(),typ+"; charset=utf-8")

            if url.path=="/api/overview":
                return self.reply(200,cover_history())
            if url.path=="/api/sample":
                if mode=="history": return self.reply(200,{"rows":[],"audit":{}})
                bars,ticks,audit=historical(); offset=max(0,int(q.get("offset",[0])[0]))
                return self.reply(200,dict(total=len(ticks),offset=offset,rows=ticks[offset:offset+35],audit=audit))
            path=database(q.get("workspace",["main"])[0])
            with closing(sqlite3.connect(path,timeout=12)) as db, db:
                if url.path=="/api/storage":
                    db.execute("begin")
                    return self.reply(200,storage.inventory(db,unpack))
                if url.path=="/api/backup":
                    with closing(sqlite3.connect(":memory:")) as backup:
                        db.backup(backup)
                        return self.reply(200,backup.serialize(),"application/octet-stream")
                s=unpack(db.execute("select state from session where mode=?",(mode,)).fetchone()[0])
                if url.path=="/api/closed":
                    ident=q.get("id",[None])[0]
                    if ident is None:
                        return self.reply(200,db.execute("select id,name,day,equity from closed_account where system=? order by id desc",(mode,)).fetchall())
                    item=db.execute("select state from closed_account where system=? and id=?",(mode,ident)).fetchone()
                    return self.reply(200,unpack(item[0])) if item else self.reply(404,{"error":"未找到该销户记录"})
                if url.path=="/api/ticks" and mode=="history":
                    real=sample_ordered() if uses_sample(s) else None
                    synthetic=[] if real is not None else [f for f in read_tape(db,s) if f[1]=="print"]
                    result=tick_detail.page(s,q,real,synthetic)
                    if isinstance(result,bytes): return self.reply(200,result,"text/csv; charset=utf-8")
                    return self.reply(200,result)
                if url.path=="/api/calendar" and mode=="history":
                    return self.reply(200,[b["date"] for b in historical()[0] if b["date"]>=replay.SAMPLE])
                if url.path=="/api/scenes" and mode=="history":
                    return self.reply(200,db.execute("select id,start,day,names from history_save order by start desc").fetchall())
                if url.path=="/api/state": return self.reply(200,state_view(s))
                if url.path=="/api/history":
                    bars=historical()[0]
                    if mode in ("lab","auto"): return self.reply(200,[b for b in bars if b["date"]<=BASE])
                    return self.reply(200,[b for b in bars if b["date"]<s["day"] and (mode!="sim" or b["date"]<=s.get("anchorDay",BASE))])
                if url.path=="/api/markettrades": return self.reply(200,s["public"][::-1])
                if url.path=="/api/archive":
                    row=db.execute("select archive from day where mode=? and date=?",(s.get("room",mode),q.get("date",[""])[0])).fetchone()
                    if row and row[0]: return self.reply(200,unpack(row[0]))
                if url.path=="/api/checks":
                    if q.get("rev")!=[str(s["rev"])]:
                        return self.reply(409,{"error":"行情已更新，请刷新核对结果"})
                    args={}
                    if mode=="sim":
                        args["frames"]=read_tape(db,s)
                    elif mode=="history":
                        if uses_sample(s): args["raw"]=sample_ordered()
                        else: args["bar"]=next(b for b in historical()[0] if b["date"]==s["day"])
                    return self.reply(200,reconcile.report(s,**args))
                if url.path=="/api/match":
                    if q.get("rev")!=[str(s["rev"])]:
                        return self.reply(409,{"error":"当前场次已更新，请重新打开撮合回放"})
                    return self.reply(200,match_detail(s,int(q.get("index",["-1"])[0])))
                if url.path=="/api/order":
                    ident=int(q.get("id",["0"])[0])
                    order=next((o for o in reversed(s["orders"]) if o["id"]==ident),None)
                    if (not order or q.get("scene")!=[s["room"]] or q.get("date")!=[order["day"]]
                            or q.get("owner")!=[s["accounts"][order["who"]]["name"]]):
                        return self.reply(404,{"error":"这笔委托已不在当前场次，请重新打开委托列表"})
                    return self.reply(200,dict(order=order,reserve=m.reserved(order,s["mode"]=="lab"),queue=m.queue_position(s,order),
                        trades=[r for r in s["trades"] if r["id"]==ident],
                        ledger=[r for r in s["ledger"] if r["id"]==ident]))
                if url.path=="/api/records":
                    key=q.get("type",["orders"])[0]
                    if key not in ("orders","trades","ledger"): raise ValueError("流水类型无效")
                    return self.reply(200,list(reversed(s[key])))
            self.reply(404,{"error":"资源不存在"})
        except (ValueError,TypeError) as exc: self.reply(400,{"error":str(exc)})

    def do_POST(self):
        if self.path not in ("/api/action","/api/preview","/api/clear"): return self.reply(404,{})
        preview=self.path=="/api/preview"
        if self.headers.get("Content-Type","").split(";")[0]!="application/json": return self.reply(415,{})
        try:
            length=int(self.headers.get("Content-Length",0))
            if not 0<length<=16384: raise ValueError("请求大小无效")
            b=json.loads(self.rfile.read(length))
            mode=b["mode"]
            if mode not in ("lab","auto","history","sim"): raise ValueError("模式无效")
            if preview and b.get("action") not in ("submit","ladder"): raise ValueError("试算仅接受委托")
            path=database(b.get("workspace","main"))
            with closing(sqlite3.connect(path,timeout=12)) as db, db:
                if not preview: db.execute("begin immediate")
                if self.path=="/api/clear":
                    if not clear_records(db,b): return self.reply(409,{"error":"数据已更新，请重新核对清理范围"})
                    db.commit()
                    return self.reply(200,{"cleared":True})
                s=unpack(db.execute("select state from session where mode=?",(mode,)).fetchone()[0])
                if s["rev"]!=b.get("rev"): return self.reply(409,{"error":"市场已更新，请核对新盘口再提交"})
                if preview:
                    # act/submit only changes the unpacked snapshot; no clock, orders or cash are saved.
                    old_orders,old_trades=len(s["orders"]),len(s["trades"])
                    act(db,s,b)
                    lab=s["mode"]=="lab"
                    orders=[dict(o,reserve=m.reserved(o,lab)) for o in s["orders"][old_orders:]]
                    owners={o["who"] for o in orders}
                    owners.update(trade["who"] for trade in s["trades"][old_trades:])
                    return self.reply(200,dict(orders=orders,accounts=[m.holdings(s,i) for i in sorted(owners)]))
                act(db,s,b)
                s["rev"]+=1
                db.execute("update session set state=? where mode=?",(pack(s),mode))
            self.reply(200,state_view(s))
        except (TypeError,ValueError,KeyError,AttributeError) as exc: self.reply(422,{"error":str(exc)})

    def log_message(self,*args):
        pass


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--port",type=int,default=8765)
    parser.add_argument("--workbook", type=Path, help="从指定的本地实验工作簿读取行情")
    parser.add_argument("--offline", action="store_true", help="离线启动，优先使用已有完整工作簿")
    args=parser.parse_args()
    from src.distribution import resolve_workbook
    if args.workbook and not args.workbook.is_file():
        parser.error("未找到指定的实验工作簿")
    WORKBOOK = args.workbook.resolve() if args.workbook else resolve_workbook(WORKBOOK, offline=args.offline)
    initialize()
    print(f"金三角交易系统  http://127.0.0.1:{args.port}",flush=True)
    ThreadingHTTPServer(("127.0.0.1",args.port),Handler).serve_forever()
