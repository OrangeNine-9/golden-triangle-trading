"""Historical tape queries constrained to the traded prefix of the current session."""
import csv
import io
import re

from . import replay


def clock_ms(seconds):
    ms = round(seconds*1000)
    return f"{ms//3600000:02d}:{ms//60000%60:02d}:{ms//1000%60:02d}.{ms%1000:03d}"


def time_bound(value, upper=False):
    if not value:
        return ""
    match = re.fullmatch(r"([01][0-9]|2[0-3]):([0-5][0-9])(?::([0-5][0-9])(?:\.([0-9]{1,3}))?)?", value)
    if not match:
        raise ValueError("请输入有效的时分秒")
    hour, minute, second, fraction = match.groups()
    second = second or ("59" if upper else "00")
    fraction = fraction.ljust(3, "0") if fraction else ("999" if upper else "000")
    return f"{hour}:{minute}:{second}.{fraction}"


def rows_for_real(ticks):
    return sorted(ticks,key=lambda x:(replay.clock(x[0]),int(x[6])))


def page(s, q, real, simulated):
    arg=lambda key,default="":q.get(key,[default])[0]
    if arg("date",s["day"])!=s["day"] or arg("scene",s["room"])!=s["room"]:
        raise ValueError("历史场次已切换，请重新打开当日逐笔")
    count=min(len(s["public"]),max(0,int(arg("cut",len(s["public"])))))
    size=50
    offset=max(0,int(arg("offset",0)))
    side=arg("side")
    number=arg("number").strip()
    start = time_bound(arg("from"))
    end = time_bound(arg("to"), upper=True)
    if start and end and start>end: raise ValueError("起始时间应早于结束时间")
    if side not in ("","B","S","N"): raise ValueError("方向无效")
    export=arg("format")=="csv"
    matched=matched_qty=matched_value=0
    prints=s["public"]
    total_qty=sum(prints[i][2] for i in range(count))
    total_value=sum(prints[i][1]*prints[i][2] for i in range(count))
    records=[]
    for idx in range(count-1,-1,-1):
        sec,price,qty,_=prints[idx]
        if real is not None:
            t,_,_,amount,buy,sell,seq,channel,direction,send,exchange=real[idx]
        else:
            t,amount=clock_ms(sec),price*qty
            direction,seq=simulated[idx][4:6]
            buy=sell=channel=send=exchange=None
        cum_qty,cum_value=total_qty,total_value
        total_qty-=qty; total_value-=amount
        if (side and side!=direction) or (start and t<start) or (end and t>end):
            continue
        if number and number not in (str(seq),str(buy or ""),str(sell or "")):
            continue
        matched_qty+=qty; matched_value+=amount
        if export or offset<=matched<offset+size:
            prior=prints[idx-1][1] if idx else s["prev"]
            records.append(dict(index=idx+1,time=t,p=price,qty=qty,value=amount,delta=price-prior,side=direction,
                                trade=str(seq),buy=buy,sell=sell,channel=channel,send=send,exchange=exchange,
                                cumQty=cum_qty,cumValue=cum_value))
        matched+=1
    source="交易所逐笔样本" if real is not None else "日线约束下的模拟逐笔"
    if export:
        output=io.StringIO(newline="")
        writer=csv.writer(output)
        writer.writerow(["交易日","数据类型","场内次序","成交时间","成交价(元)","成交量(股)","成交额(元)",
                         "较上笔变动(元)","方向标志","成交序号","买方委托号","卖方委托号","通道",
                         "原报送时间","原成交时间","累计成交量(股)","累计成交额(元)"])
        for r in records:
            writer.writerow([s["day"],source,r["index"],r["time"],f'{r["p"]/100:.2f}',r["qty"],f'{r["value"]/100:.2f}',
                             f'{r["delta"]/100:.2f}',r["side"],r["trade"],r["buy"],r["sell"],r["channel"],r["send"],
                             r["exchange"],r["cumQty"],f'{r["cumValue"]/100:.2f}'])
        return output.getvalue().encode("utf-8-sig")
    return dict(day=s["day"],scene=s["room"],clock=s["t"],requestedEnd=replay.clock(end) if end else None,cut=count,matched=matched,volume=matched_qty,
                amount=matched_value,rows=records,offset=offset,size=size,source=source)
