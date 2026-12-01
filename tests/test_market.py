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
