"""用撮合引擎复现实验报告的交易，不读写用户账本。运行 python -m release.export_experiment 输出文件.xlsx。"""
import argparse
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from src import trading as m


def fresh():
    return m.initial("lab", "2026-12-01", 900)


def order(s, who, side, price, qty):
    m.submit(s, dict(who=who, side=side, price=price, qty=qty))


def seed_book(s):
    for price, qty in (("9.02", 200), ("9.01", 200), ("9.01", 300)):
        order(s, 1, "S", price, qty)


def export(path):
    book = Workbook()
    book.remove(book.active)

    def sheet(name, headers):
        page = book.create_sheet(name)
        page.append(headers)
        page.freeze_panes = "A2"
        return page

    s = fresh()
    wallets = sheet("账户快照", ["步骤", "账户", "现金（元）", "冻结资金（元）", "可用资金（元）",
                                     "持股（股）", "可卖（股）", "冻结股份（股）", "净资产（元）", "总盈亏（元）"])
    def snapshot(step):
        for who, name in enumerate(("甲", "乙")):
            a = m.holdings(s, who)
            wallets.append([step, name, a["cash"]/100, a["locked"]/100, a["free"]/100, a["shares"],
                            a["sellable"], a["stockLocked"], a["equity"]/100, a["profit"]/100])
    snapshot("开局")
    seed_book(s)
    order(s, 0, "B", "9.00", 500)
    snapshot("四笔委托在簿")
    m.cancel(s, s["orders"][-1])
    order(s, 0, "B", "9.03", 600)
    snapshot("600股买单成交")
    m.cancel(s, s["orders"][0])
    snapshot("乙撤余100股")

    orders = sheet("委托终态", ["委托号", "账户", "方向", "限价（元）", "申报股数", "成交股数",
                                 "待成股数", "撤余股数", "成交额（元）", "状态"])
    for o in s["orders"]:
        orders.append([o["id"], ("甲","乙")[o["who"]], o["side"], o["p"]/100, o["n"],
                       o["n"]-o["left"]-o["canceled"], o["left"], o["canceled"], o["gross"]/100, o["status"]])
    prints = sheet("市场逐笔", ["场内次序", "在簿委托号/主动委托号", "成交价（元）", "成交股数", "成交额（元）"])
    for i, (_, price, n, ref) in enumerate(s["public"], 1):
        prints.append([i, ref, price/100, n, price*n/100])
    fills = sheet("双方成交回报", ["回报次序", "账户", "委托号", "对手委托号", "方向", "成交价（元）", "成交股数"])
    for i,t in enumerate(s["trades"],1):
        fills.append([i, ("甲","乙")[t["who"]], t["id"], t["peer"], t["side"], t["p"]/100, t["n"]])
    ledger = sheet("资金股份流水", ["事件次序", "账户", "委托号", "事项", "现金变动（元）", "现金（元）",
                                  "可用资金（元）", "冻结资金（元）", "持股（股）", "可卖（股）"])
    for i,r in enumerate(s["ledger"],1):
        ledger.append([i, ("甲","乙")[r["who"]], r["id"], r["kind"], r["amount"]/100, r["cash"]/100,
                       r["free"]/100, r["locked"]/100, r["shares"], r["sellable"]])
    sizes = sheet("买量对照", ["申报股数", "成交股数", "成交笔数", "末价（元）", "成交额（元）", "待成股数"])
    for qty in (400,500,600,800):
        trial = fresh()
        seed_book(trial)
        order(trial,0,"B","9.03",qty)
        o=trial["orders"][-1]
        sizes.append([qty,qty-o["left"],len(trial["public"]),trial["last"]/100,o["gross"]/100,o["left"]])
    for ws in book:
        ws.auto_filter.ref=ws.dimensions
        for cell in ws[1]:
            cell.font=Font(name="微软雅黑",bold=True,color="FFFFFF")
            cell.fill=PatternFill("solid",fgColor="174B70")
            ws.column_dimensions[cell.column_letter].width=24 if cell.column==1 else 20
    book.save(path)
    book.close()


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    opts=parser.parse_args()
    export(opts.output)
