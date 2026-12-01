"""Inventory and scoped cleanup for one local SQLite trading ledger."""
MODES=("lab","auto","history","sim")


def account_names(db,mode,state,unpack):
    def names(s):
        return {a["name"].casefold() for a in s["accounts"] if a.get("registered")}
    result=names(state)
    result.update(name.casefold() for (name,) in db.execute(
        "select name from closed_account where system=?",(mode,)))
    if mode=="history":
        for (blob,) in db.execute("select state from history_save"):
            result.update(names(unpack(blob)))
    return result


def inventory(db,unpack):
    result={}
    for mode,blob in db.execute("select mode,state from session"):
        s=unpack(blob)
        days,=db.execute("select count(*) from day where mode=? or mode glob ?",(mode,mode+"-*")).fetchone()
        closed,=db.execute("select count(*) from closed_account where system=?",(mode,)).fetchone()
        saved=db.execute("select count(*) from history_save").fetchone()[0] if mode=="history" else 0
        result[mode]=dict(rev=s["rev"],day=s["day"],accounts=len(account_names(db,mode,s,unpack)),
                          orders=len(s["orders"]),trades=len(s["trades"]),ledger=len(s["ledger"]),
                          days=days,closed=closed,saved=saved)
    return result


def discard_mode(db,mode,state,unpack):
    names=account_names(db,mode,state,unpack)
    db.executemany("delete from account_name where name=?",[(name,) for name in names])
    db.execute("delete from day where mode=? or mode glob ?",(mode,mode+"-*"))
    db.execute("delete from closed_account where system=?",(mode,))
    if mode=="history": db.execute("delete from history_save")
