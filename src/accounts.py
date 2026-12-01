"""Named virtual accounts and migration of earlier local balances."""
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


def open_accounts(db, s, body):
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
    for wallet,name in zip(s["accounts"],names):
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
