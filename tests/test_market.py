"""Regression checks for the classroom cases. No test writes to the live account database."""
import copy
import sqlite3
import unittest
from contextlib import closing

import run
from src import replay
from src import trading as m


class TradingTests(unittest.TestCase):
    def test_price_priority_queue_and_partial_cancel(self):
        s = m.initial("lab", "2026-12-01", 900)
        def place(who, side, price, qty):
            m.submit(s, dict(who=who, side=side, price=price, qty=qty))
        place(1, m.SELL, "9.00", 200)
        place(1, m.SELL, "8.98", 100)
        place(1, m.SELL, "9.00", 300)
        place(0, m.BUY, "9.05", 400)
        self.assertEqual([r[1:] for r in s["public"]],
                         [[898, 100, "2/4"], [900, 200, "1/4"], [900, 100, "3/4"]])
        self.assertEqual(s["orders"][2]["left"], 200)
        self.assertEqual(m.holdings(s, 0)["sellable"], 0)
        m.cancel(s, s["orders"][2])
        self.assertEqual(s["orders"][2]["status"], "部成部撤")
        self.assertEqual(m.holdings(s, 1)["sellable"], 9600)

    def test_self_trade_check_stops_at_executable_quantity(self):
        s=m.initial("lab","2026-12-02",900)
        def place(who,side,price,n):
            m.submit(s,dict(who=who,side=side,price=price,qty=n))
        place(1,"S","9",200)
        place(0,"B","9",200)
        s["day"]="2026-12-03"
        for account in s["accounts"]: account["today"]=0
        place(1,"S","9.00",100)
        place(0,"S","9.05",100)
        before=copy.deepcopy(s)
        with self.assertRaisesRegex(ValueError,"自己的挂单"):
            place(0,"B","9.05",200)
        self.assertEqual(s,before)
        place(0,"B","9.05",100)
        self.assertEqual(s["public"][-1][1:],[900,100,"3/5"])
        self.assertEqual(list(m.active_orders(s))[0]["left"],100)

    def test_public_level_cannot_be_spent_twice(self):
        s=m.initial("sim","2026-12-02",900)
        s["accounts"] += [m.account("stock",0,1000,900),m.account("cash",10000000,0,900)]
        s["t"]=m.CONT
        m.submit(s,dict(who=1,side="S",price="9.01",qty=100))
        m.consume_frame(s,[m.CONT+35,"flow",[["B",899,300],["S",901,300]],"B",200])
        ask=next(r for r in s["book"].values() if r["side"]=="S")
        self.assertEqual((ask["n"],ask["avail"]),(100,100))
        ask["avail"]=200  # A quote saved by an older version.
        public=copy.deepcopy(s["public"])
        for who in [0,2]:
            m.submit(s,dict(who=who,side="B",price="9.01",qty=100))
        self.assertEqual([s["accounts"][i]["shares"] for i in (0,2)],[100,0])
        self.assertEqual(s["orders"][-1]["left"],100)
        self.assertEqual(s["public"],public)

    def test_reconciliation_detects_wrong_fifo_even_if_trade_reports_agree(self):
        from src import reconcile
        s=m.initial("lab","2026-12-02",900)
        for who,side in [(1,"S"),(1,"S"),(0,"B")]:
            m.submit(s,dict(who=who,side=side,price="9",qty=100))
        self.assertTrue(all(c["errors"]==0 for c in reconcile.report(s)["checks"]))
        # Same price and quantity, but change all three reports to point to the later seller.
        s["public"][0][3]="2/3"
        s["trades"][0]["id"]=2
        s["trades"][1]["peer"]="2"
        checks=reconcile.report(s)["checks"]
        self.assertEqual(checks[2]["first"],"当日第 1 笔")
        self.assertTrue(all(c["errors"]>0 for c in checks))
        s["accounts"][0]["cash"]+=1
        self.assertGreater(reconcile.execution_checks(s)[1]["errors"],0)

    def test_history_check_uses_only_source_rows_available_at_clock(self):
        from src import reconcile
        raw=run.sample_ordered()
        s=m.initial("history",replay.SAMPLE,499)
        first=raw[0]
        s["t"]=replay.clock(first[0])
        due=[r for r in raw if replay.clock(r[0])<=s["t"]]
        s["public"]=[[replay.clock(r[0]),r[1],r[2],str(r[6])] for r in due]
        check=reconcile.report(s,raw=raw)["checks"][-1]
        self.assertEqual((check["count"],check["errors"]),(len(due),0))
        wrong_amount=[list(raw[0]),*raw[1:]]
        wrong_amount[0][3]+=1
        self.assertEqual(reconcile.report(s,raw=wrong_amount)["checks"][-1]["errors"],1)
        s["public"].pop()
        self.assertEqual(reconcile.report(s,raw=raw)["checks"][-1]["errors"],1)
        bar=run.historical()[0][-1]
        s=m.initial("history",bar["date"],bar["prev"])
        check=reconcile.report(s,bar=bar)["checks"][-1]
        self.assertEqual((check["status"],check["count"]),("待收盘",0))

    def test_seeded_accounts_and_rollover(self):
        def run_round(seed):
            with closing(sqlite3.connect(":memory:")) as db:
                db.execute("CREATE TABLE day(mode, date, tape, archive, PRIMARY KEY(mode,date))")
                s = m.initial("lab", "2026-12-01", 900)
                s.update(room="auto", demo={"seed":seed, "index":0, "log":[]})
                run.start_day(db, s, "随机")
                for i in range(85):
                    run.auto_step(db, s)
                    a, b = (m.holdings(s, who) for who in range(2))
                    self.assertEqual(a["cash"] + b["cash"], 10000000)
                    self.assertEqual(a["shares"] + b["shares"], 10000)
                    for balance in (a,b):
                        self.assertGreaterEqual(min(balance["free"], balance["sellable"]), 0)
                        self.assertEqual(balance["profit"], balance["realized"] + balance["floating"])
                    if i==40:
                        self.assertEqual(len(s["archives"]), 1)
                        for who, balance in enumerate((a,b)):
                            last_close = db.execute("select archive from day where date=?", ("2026-12-01",)).fetchone()[0]
                            overnight_shares = run.unpack(last_close)["accounts"][who]["shares"]
                            sold = sum(t["n"] for t in s["trades"] if t["day"]==s["day"] and t["who"]==who and t["side"]==m.SELL)
                            self.assertEqual(balance["sellable"] + balance["stockLocked"], overnight_shares - sold)
                return s["orders"], s["trades"], s["ledger"], s["accounts"], s["archives"], s["demo"]
        first = run_round(42)
        self.assertEqual(first, run_round(42))
        self.assertNotEqual(first[0], run_round(43)[0])
        self.assertEqual(first[1][0]["p"], 898)
        self.assertTrue(all(t["fees"] == [0,0,0] for t in first[1]))

    def test_visual_match_detail_and_point_in_time_average(self):
        s=m.initial("lab","2026-12-02",900)
        for side,owner,price,qty in [("S",1,"9.03",100),("S",1,"9.05",200),
                                    ("B",0,"9.08",200),("B",0,"9.06",100)]:
            m.submit(s,dict(who=owner,side=side,price=price,qty=qty))
        first,second,last=[run.match_detail(s,i) for i in range(3)]
        self.assertEqual((first["maker"]["id"],first["taker"]["id"],first["price"]),(1,3,903))
        self.assertEqual((second["maker"]["before"],second["maker"]["after"]),(200,100))
        self.assertEqual((second["taker"]["before"],second["taker"]["after"]),(100,0))
        self.assertEqual((last["maker"]["before"],last["maker"]["after"]),(100,0))
        self.assertEqual([p[3] for p in run.state_view(s)["points"]],[903,904,(903+905+905)/3])
        with self.assertRaises(ValueError): run.match_detail(s,3)

        s=m.initial("sim","2026-12-02",900)
        s["public"]=[[34200,900,100,"1"],[34210,910,300,"2"],[34260,890,200,"3"]]
        points=run.state_view(s)["points"]
        self.assertEqual(points,[[34210,910,400,907.5],[34260,890,200,541000/600]])

    def test_fixed_close_price_fifo_and_fees(self):
        s=m.initial("sim","2026-12-02",900)
        s["accounts"].append(m.account("second",10000000,1000,900))
        s["t"],s["closed"]=m.CLOSE,900
        def queue(who,side,limit,qty):
            m.submit(s,dict(who=who,side=side,price=limit,qty=qty,kind="收盘定价"))
        queue(0,m.BUY,"9.01",200)
        queue(1,m.BUY,"9.09",100)
        queue(1,m.SELL,"8.95",300)
        s["t"]=m.AFTER
        m.background_flow(s,m.SELL,900,100,"offer1","收盘定价")
        m.background_flow(s,m.SELL,900,200,"offer2","收盘定价")
        m.background_flow(s,m.BUY,900,100,"bid1","收盘定价")
        self.assertEqual([(t["id"],t["p"],t["n"]) for t in s["trades"]],
                         [(1,900,100),(1,900,100),(2,900,100),(3,900,100)])
        self.assertEqual(s["orders"][0]["fees"],m.fees(900*200,m.BUY,False))
        self.assertEqual(s["orders"][2]["fees"],m.fees(900*100,m.SELL,False))
        self.assertEqual(m.holdings(s,1)["stockLocked"],200)
        m.cancel(s,s["orders"][2])
        self.assertEqual(m.holdings(s,1)["stockLocked"],0)
        self.assertEqual(m.holdings(s,0)["free"],10000000-180000-sum(s["orders"][0]["fees"]))
        for who in (0,1):
            a=m.holdings(s,who)
            self.assertEqual(a["profit"],a["realized"]+a["floating"])

    def test_history_stops_after_last_published_print(self):
        bars,ticks,_=run.historical()
        for bar in [next(b for b in bars if b["date"]==replay.SAMPLE),bars[-1]]:
            s=m.initial("history",bar["date"],bar["prev"])
            tape=replay.frames(bar,ticks)
            run.advance(s,tape,m.END)
            snapshot=run.state_view(s)
            self.assertEqual(snapshot["phase"],"已收盘")
            self.assertEqual(s["t"],run.market_end(s))
            self.assertEqual(len(s["public"]),sum(f[1]=="print" for f in tape))
            self.assertFalse(s["book"])
            self.assertFalse(list(m.active_orders(s)))

    def test_history_account_fills_do_not_change_the_public_tape(self):
        bars, ticks, _ = run.historical()
        days = [next(b for b in bars if b["date"] == replay.SAMPLE),
                next(b for b in bars if b["date"] > replay.SAMPLE)]
        for bar in days:
            with self.subTest(day=bar["date"]):
                tape = replay.frames(bar, ticks)
                idle = m.initial("history", bar["date"], bar["prev"])
                run.advance(idle, tape, m.CONT)
                active = copy.deepcopy(idle)
                ask = min(q["p"] for q in active["book"].values() if q["side"] == m.SELL and q["avail"])
                m.submit(active, dict(who=0, side=m.BUY, price=ask/100, qty=100))
                self.assertEqual(m.holdings(active,0)["shares"], 100)
                self.assertEqual(m.holdings(active,0)["sellable"], 0)
                for target in (m.LUNCH, m.PM, m.END):
                    run.advance(idle, tape, target)
                    run.advance(active, tape, target)
                    self.assertEqual(active["public"], idle["public"])
                    self.assertEqual(m.bar(active), m.bar(idle))
                self.assertEqual(idle["trades"], [])

    def test_user_trades_preserve_future_prints(self):
        tape = m.tape(42, 907, "震荡")
        idle = m.initial("sim", "2026-12-02", 907)
        m.advance(idle, tape, m.CONT)
        active = copy.deepcopy(idle)
        ask = min(q["p"] for q in active["book"].values() if q["side"] == m.SELL)
        m.submit(active, dict(who=0, side=m.BUY, price=ask/100, qty=100))
        self.assertTrue(active["trades"])
        m.advance(idle, tape, m.END)
        m.advance(active, tape, m.END)
        self.assertEqual(active["public"], idle["public"])
        self.assertEqual(m.bar(active), m.bar(idle))
        with self.assertRaises(ValueError):
            m.advance(active, tape, m.CONT)

    def test_future_restart_restores_opening_and_isolates_other_books(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        with TemporaryDirectory() as folder, patch.object(run,"DB",Path(folder)/"market.sqlite"):
            run.initialize()
            test_path=run.database("test")
            with closing(sqlite3.connect(test_path)) as test, test:
                before=test.execute("select state from session where mode='sim'").fetchone()[0]
            with closing(sqlite3.connect(run.DB)) as db, db:
                s=run.unpack(db.execute("select state from session where mode='sim'").fetchone()[0])
                def act(action,**data): run.act(db,s,dict(action=action,**data))
                def quotes(side):
                    return [r["p"] for r in s["book"].values() if r["side"]==side and r["avail"]]
                act("account",name="隔夜持仓")
                act("advance",target=m.CONT)
                act("submit",orders=[dict(who=0,side="B",price=min(quotes("S"))/100,qty=200)])
                act("next",style="震荡")
                first=copy.deepcopy(s)
                expected=s["accounts"][0].copy()
                self.assertEqual((expected["shares"],expected["today"]),(200,0))
                previous_archive=db.execute("select archive from day where mode='sim' and date=?",(s["archives"][-1]["date"],)).fetchone()[0]
                old_tape=run.read_tape(db,s)
                def path(frames):
                    idle=m.initial("sim",s["day"],s["prev"]);m.advance(idle,frames,m.END)
                    return {int(t)//60:p for t,p,_,_ in idle["public"]}
                act("account",name="盘中新户")
                act("advance",target=m.CONT)
                act("submit",orders=[dict(who=0,side="S",price=max(quotes("B"))/100,qty=100)])
                act("submit",orders=[dict(who=1,side="B",price=min(quotes("S"))/100,qty=100)])
                act("close_account",who=0,confirmName="隔夜持仓")
                act("close_account",who=1,confirmName="盘中新户")
                self.assertEqual(db.execute("select count(*) from closed_account where system='sim'").fetchone()[0],2)
                s.pop("openingAccounts")  # Restore an existing pre-upgrade session from its prior close.
                act("restart_day",day=s["day"],round=1,style="震荡")
                self.assertNotEqual(path(old_tape),path(run.read_tape(db,s)))
                for k in ("day","prev","accounts","archives","orders","trades","ledger"):
                    self.assertEqual(s[k],first[k],k)
                self.assertEqual((s["t"],s["dayRound"],s["public"],s["closed"]),(m.START,2,[],None))
                self.assertEqual(m.holdings(s,0)["sellable"],200)
                self.assertEqual(db.execute("select count(*) from closed_account where system='sim'").fetchone()[0],0)
                self.assertEqual(db.execute("select archive from day where mode='sim' and date=?",(s["archives"][-1]["date"],)).fetchone()[0],previous_archive)
                self.assertEqual(db.execute("select name from account_name").fetchall(),[("隔夜持仓",)])
                with self.assertRaises(ValueError): act("restart_day",day=s["day"],round=1)
                act("account",name="盘中新户")
                act("restart_day",day=s["day"],round=2)
                self.assertEqual(s["accounts"],[expected])
                self.assertNotIn("openingAccounts",run.state_view(s))
                self.assertTrue(all(c["errors"]==0 for c in run.reconcile.report(s,frames=run.read_tape(db,s))["checks"]))
            with closing(sqlite3.connect(test_path)) as test:
                self.assertEqual(test.execute("select state from session where mode='sim'").fetchone()[0],before)

    def test_reusable_ledgers_backup_and_scoped_cleanup(self):
        import json
        import threading
        from http.server import ThreadingHTTPServer
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from urllib.error import HTTPError
        from urllib.request import Request, urlopen

        with TemporaryDirectory() as folder, patch.object(run,"DB",Path(folder)/"market.sqlite"):
            run.initialize()
            with ThreadingHTTPServer(("127.0.0.1",0),run.Handler) as server:
                worker=threading.Thread(target=server.serve_forever,daemon=True)
                worker.start()
                def request(path,data=None):
                    url=f"http://127.0.0.1:{server.server_port}/api/"+path
                    payload=json.dumps(data).encode() if data is not None else None
                    try:
                        with urlopen(Request(url,payload,{"Content-Type":"application/json"}),timeout=10) as res:
                            raw=res.read()
                            return res.status,(raw if path.startswith("backup") else json.loads(raw))
                    except HTTPError as err:
                        with err: return err.code,json.load(err)

                def inventory(book):
                    return request("storage?workspace="+book)[1]
                def act(book,mode,action,**kw):
                    rev=inventory(book)[mode]["rev"]
                    result=request("action",dict(workspace=book,mode=mode,rev=rev,action=action,**kw))
                    self.assertEqual(result[0],200,result)
                def clear(book,mode,scope,counts):
                    keys=[mode] if scope=="mode" else counts.keys()
                    return request("clear",dict(workspace=book,mode=mode,scope=scope,confirm=True,
                                                revisions={key:counts[key]["rev"] for key in keys}))[0]
                try:
                    for book in ("main","test"):
                        act(book,"sim","account",name="同名账户")
                    act("main","history","account",name="历史原场")
                    act("main","history","choose",date="2020-08-14")
                    act("main","history","account",name="历史新场")
                    act("main","history","close_account",who=0,confirmName="历史新场")
                    before=inventory("main")
                    self.assertEqual([before["history"][k] for k in ("accounts","closed","saved")],[2,1,1])
                    practice=inventory("test")
                    self.assertEqual(clear("main","history","all",before),422)
                    self.assertEqual(inventory("main"),before)
                    status,backup=request("backup?workspace=main")
                    self.assertEqual(status,200)
                    with closing(sqlite3.connect(":memory:")) as copy_db:
                        copy_db.deserialize(backup)
                        self.assertEqual(copy_db.execute("pragma integrity_check").fetchone(),("ok",))
                        self.assertEqual(run.storage.inventory(copy_db,run.unpack),before)
                    self.assertEqual(clear("main","history","mode",before),200)
                    after=inventory("main")
                    self.assertEqual([after["history"][k] for k in ("accounts","orders","closed","saved","days")],
                                     [0,0,0,0,1])
                    for other in ("lab","auto","sim"): self.assertEqual(before[other],after[other])
                    self.assertEqual(inventory("test"),practice)
                    act("main","history","account",name="历史原场")
                    act("main","history","account",name="历史新场")
                    act("test","lab","account",names=["手动资金","手动持仓"])
                    act("test","lab","close_account",who=0,pair=True,confirmName="手动资金")
                    act("test","auto","auto_seed",seed=71)
                    act("test","auto","auto_step")
                    latest=inventory("test")
                    self.assertEqual(latest["lab"]["closed"],2)
                    self.assertEqual(clear("test","sim","all",practice),409)
                    self.assertEqual(inventory("test"),latest)
                    formal=inventory("main")
                    self.assertEqual(clear("test","sim","all",latest),200)
                    for key,row in inventory("test").items():
                        self.assertEqual([row[k] for k in ("accounts","orders","closed","saved","days")],
                                         [0,0,0,0,1],key)
                        self.assertGreater(row["rev"],latest[key]["rev"])
                    self.assertEqual(inventory("main"),formal)
                    with closing(sqlite3.connect(run.database("test"))) as db:
                        self.assertEqual(db.execute("select count(*) from account_name").fetchone(),(0,))
                    act("test","lab","account",names=["手动资金","手动持仓"])
                    run.initialize(run.database("test"))
                    self.assertEqual(inventory("test")["lab"]["accounts"],2)
                finally:
                    server.shutdown()
                    worker.join()

    def test_basic_custom_wallets_sweep_depth_in_both_directions(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from unittest.mock import patch
        with TemporaryDirectory() as tmp, patch.object(run,"DB",Path(tmp)/"db"):
            run.initialize()
            with closing(sqlite3.connect(run.DB)) as db, db:
                for side in ("B","S"):
                    s=m.initial("lab","2026-12-01",900)
                    s["room"]="lab"
                    run.act(db,s,dict(action="account",names=["客户"+side,"对手"+side],
                        endowments=[{"cash":"1000000.50","shares":5000},{"cash":"500000","shares":7000}]))
                    for i,wallet in enumerate(s["accounts"]):
                        self.assertEqual(m.holdings(s,i)["profit"],0)
                        self.assertEqual(m.holdings(s,i)["sellable"],wallet["initialShares"])
                    opposite="S" if side=="B" else "B"
                    run.act(db,s,dict(action="ladder",who=1,side=opposite,price="9.00",qty=500,levels=3,stepTicks=1))
                    self.assertFalse(s["public"])
                    self.assertEqual(len(list(m.active_orders(s))),3)
                    def take(quantity):
                        model=copy.deepcopy(s)
                        run.act(db,model,dict(action="submit",orders=[dict(who=0,side=side,price="9.05" if side=="B" else "8.95",qty=quantity)]))
                        return model
                    small=take(100);big=take(1200)
                    self.assertEqual(small["last"],900)
                    self.assertEqual(big["last"],902 if side=="B" else 898)
                    step=1 if side=="B" else -1
                    sweep=big["orders"][-1]["sweep"]
                    self.assertEqual(sweep["levels"],[(900,500),(900+step,500),(900+step*2,200)])
                    self.assertEqual(sweep["before"],900)
                    self.assertEqual(sum(r[2] for r in big["public"]),1200)
                    self.assertEqual(sum(a["cash"] for a in big["accounts"]),150000050)
                    self.assertEqual(sum(a["shares"] for a in big["accounts"]),12000)
                    self.assertTrue(all(c["errors"]==0 for c in run.reconcile.report(big)["checks"]))
                future=m.initial("sim","2026-12-01",900);future["room"]="sim"
                with self.assertRaises(ValueError):
                    run.act(db,future,dict(action="account",name="无权自定义",endowments=[{"cash":0,"shares":50000}]))
                with self.assertRaises(ValueError): run.act(db,future,dict(action="ladder",levels=3))
                for bad in (dict(cash=0,shares=0),dict(cash="1.001",shares=1),dict(cash=-1,shares=1)):
                    with self.assertRaises(ValueError): run.accounts.opening_assets(bad,900)
                demo=run.unpack(db.execute("select state from session where mode='auto'").fetchone()[0])
                run.act(db,demo,dict(action="auto_seed",seed=71,endowments=[dict(cash=0,shares=500000),dict(cash=50000000,shares=0)]))
                for _ in range(55):run.act(db,demo,dict(action="auto_step"))
                self.assertTrue(demo["trades"])
                self.assertTrue(all(c["errors"]==0 for c in run.reconcile.report(demo)["checks"]))

    def test_release_data_and_cover_match_latest_workbook(self):
        from openpyxl import load_workbook
        from src.distribution import TEMPLATE
        bars,ticks,_=run.historical()
        with closing(load_workbook(TEMPLATE,read_only=True,data_only=True)) as book:
            daily=list(book["历史日线"].values)[1:]
            self.assertEqual([(r[0].date().isoformat(),round(r[2]*100),int(r[5])*100) for r in daily],
                             [(b["date"],b["close"],b["vol"]) for b in bars[:len(daily)]])
            self.assertEqual(book["逐笔成交样本"].max_row,1)
        self.assertEqual(len(ticks),29633)
        for years,view in run.cover_history().items():
            current=bars[-1]["date"]
            self.assertEqual(view["last"],current)
            self.assertEqual(view["bars"][-1]["close"],bars[-1]["close"])
            self.assertEqual(int(view["first"][:4]),int(current[:4])-years)
            selected=[b for b in bars if view["first"]<=b["date"]<=current]
            self.assertEqual(sum(c["vol"] for c in view["bars"]),sum(b["vol"] for b in selected))
            self.assertEqual(view["bars"][0]["open"],selected[0]["open"])
            self.assertEqual(max(c["high"] for c in view["bars"]),max(b["high"] for b in selected))
            self.assertEqual(min(c["low"] for c in view["bars"]),min(b["low"] for b in selected))

    def test_news_releases_only_as_market_clock_advances(self):
        for mode,start in [("lab",m.CONT),("history",m.START),("sim",m.START)]:
            s=m.initial(mode,"2026-12-02",900)
            self.assertEqual(run.day_news(s),[])
            s["t"]=start+59
            self.assertEqual(run.day_news(s),[])
            s["t"]+=1
            events=run.day_news(s)
            self.assertEqual([e[0] for e in events],[start+60])
            self.assertEqual(run.day_news(s),events)
            s["t"]=47000
            self.assertTrue(all(e[0]<=s["t"] for e in run.day_news(s)))
            self.assertEqual(run.day_news(s)[-1][0],47000)

    def test_clock_jump_and_event_steps_settle_identically(self):
        bars,ticks,_=run.historical()
        bar=next(b for b in bars if b["date"]==replay.SAMPLE)
        fixtures=[
            ("sim","2026-12-02",907,m.tape(12,907,"上涨")),
            ("history",bar["date"],bar["prev"],replay.frames(bar,ticks)),
        ]
        for mode,day,prev,frames in fixtures:
            with self.subTest(mode=mode):
                jump=m.initial(mode,day,prev)
                run.advance(jump,frames,m.START)
                m.submit(jump,dict(who=0,side=m.BUY,price=(prev+5)/100,qty=400))
                stepped=copy.deepcopy(jump)
                run.advance(jump,frames,m.END)
                for t in dict.fromkeys(f[0] for f in frames if f[0]>m.START):
                    run.advance(stepped,frames,t)
                self.assertTrue(jump["trades"])
                self.assertEqual(stepped,jump)
                self.assertEqual(m.holdings(stepped,0),m.holdings(jump,0))

    def test_historical_prints_and_daily_constraints(self):
        bars, ticks, _ = run.historical()
        actual = next(b for b in bars if b["date"]==replay.SAMPLE)
        s = m.initial("history", actual["date"], actual["prev"])
        frames = replay.frames(actual, ticks)
        run.advance(s, frames, m.END)
        self.assertEqual(len(s["public"]), len(ticks))
        expected = sorted(([replay.clock(x[0]),x[1],x[2],str(x[6])] for x in ticks),
                          key=lambda t:(t[0],int(t[3])))
        self.assertEqual(s["public"], expected)
        for bar in [b for b in bars if b["date"]>replay.SAMPLE][::120] + bars[-1:]:
            s = m.initial("history", bar["date"], bar["prev"])
            run.advance(s, replay.frames(bar, ticks), m.END)
            result = m.bar(s)
            self.assertEqual([result[k] for k in ("open","high","low","close","vol","amount")],
                             [bar[k] for k in ("open","high","low","close","vol","amount")], bar["date"])


    def test_named_accounts_dates_and_cancellation(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        with TemporaryDirectory() as directory, patch.object(run, "DB", Path(directory)/"test.sqlite"):
            run.initialize()
            with closing(sqlite3.connect(run.DB)) as db:
                def load(mode):
                    return run.unpack(db.execute("select state from session where mode=?",(mode,)).fetchone()[0])
                history, future = load("history"), load("sim")
                buy = dict(who=0,side=m.BUY,price="4.99",qty=100)
                with self.assertRaisesRegex(ValueError,"开户"):
                    run.act(db,history,dict(action="submit",orders=[buy]))
                run.act(db,history,dict(action="account",name="历史账户"))
                with self.assertRaisesRegex(ValueError,"已使用"):
                    run.act(db,future,dict(action="account",name=" 历史账户 "))
                run.act(db,history,dict(action="submit",orders=[buy]))
                run.act(db,history,dict(action="advance",target=33630))
                self.assertEqual(m.holdings(history,0)["locked"],50400)
                run.act(db,history,dict(action="cancel",id=history["orders"][0]["id"],who=0))
                account=m.holdings(history,0)
                self.assertEqual((account["free"],account["locked"]),(10000000,0))
                original_room=history["room"]
                run.act(db,history,dict(action="choose",date="2022-01-04"))
                self.assertFalse(any(a.get("registered") for a in history["accounts"]))
                run.act(db,history,dict(action="account",name="另一场次"))
                with self.assertRaisesRegex(ValueError,"交易日"):
                    run.act(db,history,dict(action="choose",date="2022-01-01"))
                run.act(db,history,dict(action="resume",scene=original_room))
                self.assertEqual((history["day"],history["t"],history["accounts"][0]["name"]),
                                 ("2020-08-13",33630,"历史账户"))
                with self.assertRaises(ValueError):
                    run.act(db,history,dict(action="advance",target=m.START))


    def test_demo_replacement_and_personal_closure(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        with TemporaryDirectory() as directory, patch.object(run,"DB",Path(directory)/"test.sqlite"):
            run.initialize()
            with closing(sqlite3.connect(run.DB)) as db:
                get=lambda mode:run.unpack(db.execute("select state from session where mode=?",(mode,)).fetchone()[0])
                demo,manual,future=get("auto"),get("lab"),get("sim")
                run.act(db,manual,dict(action="account",names=["个人现金","个人持股"]))
                def replay_round():
                    run.act(db,demo,dict(action="auto_seed",seed=42))
                    for _ in range(8):
                        run.act(db,demo,dict(action="auto_step"))
                    return [a["name"] for a in demo["accounts"]],list(demo["public"])
                old,old_trades=replay_round()
                new,new_trades=replay_round()
                self.assertTrue(all(n.startswith("系统") for n in old+new))
                self.assertFalse(set(old)&set(new))
                self.assertEqual(old_trades,new_trades)
                self.assertEqual(db.execute("select count(*) from account_name where name in (?,?)",old).fetchone()[0],0)
                self.assertEqual(manual["accounts"][0]["name"],"个人现金")
                run.act(db,future,dict(action="account",name="独立账户"))
                run.act(db,future,dict(action="submit",orders=[dict(who=0,side="B",price="9.07",qty=100)]))
                run.act(db,future,dict(action="close_account",who=0,confirmName="独立账户"))
                record=run.unpack(db.execute("select state from closed_account where system='sim'").fetchone()[0])
                self.assertEqual(record["orders"][0]["status"],"已撤")
                self.assertEqual(record["account"]["locked"],0)
                with self.assertRaisesRegex(ValueError,"开户"):
                    run.act(db,future,dict(action="submit",orders=[dict(who=0,side="B",price="9.07",qty=100)]))
                with self.assertRaisesRegex(ValueError,"已使用"):
                    run.act(db,future,dict(action="account",name="独立账户"))


    def test_full_sample_export_matches_workbook_through_last_millisecond(self):
        import csv
        import io
        from decimal import Decimal
        from openpyxl import load_workbook
        from src import tick_detail

        workbook = load_workbook(run.WORKBOOK, read_only=True, data_only=True)
        try:
            source = sorted(list(workbook["逐笔成交样本"].values)[1:], key=lambda row: (row[1], int(row[8])))
        finally:
            workbook.close()
        bars, ticks, _ = run.historical()
        day = next(b for b in bars if b["date"] == replay.SAMPLE)
        session = m.initial("history", day["date"], day["prev"])
        session["room"] = "history"
        frames = replay.frames(day, ticks)
        run.advance(session, frames, m.CLOSE)
        self.assertEqual(len(session["public"]), sum(row[1] <= "15:00:00.000" for row in source))
        self.assertLess(len(session["public"]), len(source))
        run.advance(session, frames, run.market_end(session))
        export = tick_detail.page(session, {"format": ["csv"]}, run.sample_ordered(), [])
        rows = list(csv.DictReader(io.StringIO(export.decode("utf-8-sig"))))
        self.assertEqual(len(rows), len(source))
        volume, amount = 0, Decimal(0)
        for index, (row, expected) in enumerate(zip(reversed(rows), source), 1):
            volume += expected[3]
            amount += Decimal(str(expected[4]))
            self.assertEqual(
                (row["交易日"], row["成交时间"], Decimal(row["成交价(元)"]), int(row["成交量(股)"]),
                 Decimal(row["成交额(元)"]), row["买方委托号"], row["卖方委托号"], row["方向标志"],
                 row["成交序号"], row["通道"], row["原报送时间"], row["原成交时间"]),
                (*expected[:2], Decimal(str(expected[2])), expected[3], Decimal(str(expected[4])),
                 *map(str, expected[5:12])), f"原表第 {index} 笔"
            )
            self.assertEqual((int(row["场内次序"]), int(row["累计成交量(股)"]), Decimal(row["累计成交额(元)"])),
                             (index, volume, amount), f"累计至第 {index} 笔")

    def test_historical_interval_query_and_replay_cutoff(self):
        import csv
        import io
        from src import tick_detail

        day = replay.SAMPLE
        session = m.initial("history", day, 499)
        session["room"] = "history"
        bars, ticks, _ = run.historical()
        frames = replay.frames(next(b for b in bars if b["date"] == day), ticks)
        raw = run.sample_ordered()
        interval = {"from": ["10:11:40"], "to": ["13:08:47"]}

        def query(**options):
            return tick_detail.page(session, {**interval, **options}, raw, [])

        before = query()
        self.assertEqual((before["clock"], before["matched"]), (session["t"], 0))
        self.assertEqual(before["requestedEnd"], replay.clock("13:08:47.999"))
        run.advance(session, frames, replay.clock("13:08:47.000"))
        partial = query()
        self.assertEqual(partial["matched"], 11872)
        run.advance(session, frames, before["requestedEnd"])
        full = query()
        self.assertEqual((full["cut"], full["matched"], full["volume"], full["amount"]),
                         (18370, 11874, 36277582, 18076325738))
        self.assertEqual(full["rows"][0]["time"], "13:08:47.800")
        self.assertEqual(query(cut=[partial["cut"]])["matched"], 11872)
        last = query(**{"from": ["13:08:47.800"], "to": ["13:08:47.800"]})
        self.assertEqual([r["trade"] for r in last["rows"]], ["1878535"])
        self.assertEqual(query(**{"from": ["11:45"], "to": ["12:30"]})["matched"], 0)
        export = csv.reader(io.StringIO(query(format=["csv"]).decode("utf-8-sig")))
        next(export)
        expected = [str(t[6]) for t in reversed(raw) if "10:11:40" <= t[0][:8] <= "13:08:47"]
        self.assertEqual([r[9] for r in export], expected)
        for invalid in ("14:00", "24:00", "10:11:99"):
            with self.assertRaises(ValueError):
                query(**{"from": [invalid]})

    def test_tick_details_reveal_only_released_trades(self):
        import csv, io
        from src import tick_detail
        day="2020-08-13"
        s=m.initial("history",day,499);s["room"]="history"
        raw=run.sample_ordered()
        self.assertEqual(tick_detail.page(s,{"cut":["999999"]},raw,[])["matched"],0)
        frames=replay.frames(next(b for b in run.historical()[0] if b["date"]==day),run.historical()[1])
        run.advance(s,frames,replay.clock(raw[0][0]))
        count=len(s["public"])
        first=tick_detail.page(s,{"number":[str(raw[0][6])]},raw,[])["rows"][-1]
        self.assertEqual([first[k] for k in ("time","qty","buy","sell","channel","send","exchange")],
                         [raw[0][0],raw[0][2],raw[0][4],raw[0][5],raw[0][7],raw[0][9],raw[0][10]])
        self.assertEqual(first["cumQty"],first["qty"])
        csv_data=tick_detail.page(s,{"format":["csv"],"cut":["1"]},raw,[]).decode("utf-8-sig")
        self.assertEqual(len(list(csv.reader(io.StringIO(csv_data)))),2)
        self.assertLess(count,len(raw))


if __name__ == "__main__":
    unittest.main()
