"""Named virtual accounts and migration of earlier local balances."""
from decimal import Decimal, InvalidOperation
import sqlite3
import unicodedata

from . import trading as m


def named(account, name, day):
    account.update(name=name, registered=True, opened=day)


def reserve_name(db, value):
    if not isinstance(value, str):
        raise ValueError("请输入账户名称")
    name = unicodedata.normalize("NFKC", value).strip()
    if not 1 <= len(name) <= 24 or any(ord(c) < 32 for c in name):
        raise ValueError("账户名称须为 1 至 24 个字符")
    try:
        db.execute("insert into account_name values(?)", (name.casefold(),))
    except sqlite3.IntegrityError:
        raise ValueError("该账户名称已使用，请换一个名称") from None
    return name


def migrate(db, pack, unpack):
    """Keep previous balances and orders. Old default wallets require a user name."""
    for mode, blob in db.execute("select mode,state from session").fetchall():
        s = unpack(blob)
        changed = False
        for a in s["accounts"]:
            if "registered" in a:
                continue
            explicit = mode in ("sim","history") and a["name"] != "模拟账户 01"
            a["registered"] = False
            if explicit:
                try:
                    named(a, reserve_name(db, a["name"]), s["day"])
                except ValueError:
                    pass
            changed = True
        if changed:
            db.execute("update session set state=? where mode=?", (pack(s),mode))


def opening_assets(entry, mark):
    if not isinstance(entry,dict): raise ValueError("初始资产无效")
    try:
        cash=Decimal(str(entry["cash"]))
        shares=Decimal(str(entry["shares"]))
        if not cash.is_finite() or not shares.is_finite() or not 0<=cash<=10**12 or not 0<=shares<=10**9:
            raise ValueError()
        if cash*100!=int(cash*100) or shares!=int(shares) or cash==shares==0: raise ValueError()
    except (KeyError,InvalidOperation,ValueError,OverflowError):
        raise ValueError("现金范围 0 至 1 万亿元，精确到分；持股范围 0 至 10 亿股，须为整数，至少一项为正") from None
    a=m.account("",int(cash*100),int(shares),mark)
    a.update(initialCash=a["cash"],initialShares=a["shares"],initialCost=a["cost"])
    return a


def open_accounts(db, s, body):
    configs=body.get("endowments")
    if configs is not None:
        if s["mode"]!="lab" or not isinstance(configs,list) or len(configs)!=2:
            raise ValueError("当前模式的初始配置无效")
        configs=[opening_assets(cfg,s["last"] or s["prev"]) for cfg in configs]
        for i,wallet in enumerate(s["accounts"]):
            if not wallet.get("registered") and any(o["who"]==i for o in s["orders"]):
                raise ValueError("旧账户已有交易记录，请沿用原有初始资产开户")
    if s["mode"] != "lab":
        name = reserve_name(db, body.get("name"))
        wallet = next((a for a in s["accounts"] if not a.get("registered")), None)
        if wallet is None:
            wallet = m.account(name, 10000000, 0, s["prev"])
            s["accounts"].append(wallet)
        named(wallet, name, s["day"])
        return
    if any(a.get("registered") for a in s["accounts"]):
        raise ValueError("本场双账户已开立")
    names = body.get("names")
    if not isinstance(names,list) or len(names)!=2:
        raise ValueError("请分别命名资金账户与持股账户")
    names = [reserve_name(db, name) for name in names]
    for i,(wallet,name) in enumerate(zip(s["accounts"],names)):
        if configs: wallet.update(configs[i])
        named(wallet,name,s["day"])


def require_account(s, who):
    if type(who)!=int or not 0<=who<len(s["accounts"]):
        raise ValueError("请先在当前交易模式开户")
    a=s["accounts"][who]
    if not a.get("registered") or a.get("closed"):
        raise ValueError("请先在当前交易模式开户")


def archive_account(db, s, who, system, pack):
    require_account(s, who)
    for order in list(m.active_orders(s)):
        if order["who"] == who:
            m.cancel(s, order)
    wallet = s["accounts"][who]
    wallet.update(closed=s["day"], closingMark=s["closed"] or s["last"] or s["prev"])
    snapshot = m.holdings(s, who)
    detail = {key:[r for r in s[key] if r["who"]==who] for key in ("orders","trades","ledger")}
    detail.update(account=snapshot,day=s["day"],time=s["t"])
    db.execute("insert into closed_account(system,name,day,equity,state) values(?,?,?,?,?)",
               (system,wallet["name"],s["day"],snapshot["equity"],pack(detail)))
