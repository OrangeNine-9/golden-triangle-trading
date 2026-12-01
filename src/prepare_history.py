"""Rebuild the fixed ICBC research workbook from its public sources."""
import argparse
import hashlib
import tempfile
from concurrent.futures import ThreadPoolExecutor
import json
import os
import shutil
import subprocess
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data" / "工商银行历史数据.xlsx"
START, END = "2006-10-27", "2026-12-01"
SAMPLE = "2020-08-13"
TICKS = "https://www.ciis.com.hk/hongkong/en/uploadfiles/202102/03/2021020318021140364627.xlsx"
TENCENT = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh601398,day,{},{},640,"
CST = timezone(timedelta(hours=8))


def east_url(start, end):
    fields = "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"
    params = dict(secid="1.601398", klt=101, fqt=0, lmt=10000, beg=start.replace("-", ""),
                  end=end.replace("-", ""), fields1="f1,f2,f3,f4,f5,f6", fields2=fields)
    return "https://push2his.eastmoney.com/api/qt/stock/kline/get?" + urlencode(params, safe=",")


def download(url):
    request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urlopen(request, timeout=30) as response:
            return response.read()
    except OSError:
        # Windows' HTTP client also works on networks with differing TLS support.
        shell = shutil.which("pwsh") or shutil.which("powershell")
        if os.name != "nt" or not shell:
            raise
        command = ("$ErrorActionPreference='Stop'; "
                   "$s=(Invoke-WebRequest -UseBasicParsing -Uri $env:ICBC_FETCH_URL -TimeoutSec 30).RawContentStream; "
                   "$s.Position=0; $s.CopyTo([Console]::OpenStandardOutput())")
        return subprocess.check_output([shell, "-NoProfile", "-NonInteractive", "-Command", command],
                                       env={**os.environ, "ICBC_FETCH_URL": url}, timeout=45)


def parse_days(raw):
    data = json.loads(raw)["data"]
    if data["code"] != "601398" or data["name"] != "工商银行":
        raise ValueError("日线标的不符")
    records = {}
    for line in data["klines"]:
        day, *fields = line.split(",")
        op, close, high, low, hands, money, amp, pct, change, turn = map(Decimal, fields)
        if day in records or not (0 < low <= min(op, close) <= max(op, close) <= high):
            raise ValueError(f"日期重复或价位错误：{day}")
        if hands < 0 or hands != int(hands) or money < 0:
            raise ValueError(f"成交量额无效：{day}")
        records[day] = (op, close, high, low, int(hands), money, close-change, amp, pct, change, turn)
    if list(records) != sorted(records):
        raise ValueError("日线日期未按升序排列")
    return records


def make_sheet(book, name, columns, widths):
    sheet = book.create_sheet(name)
    sheet.append(columns)
    for i, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(i)].width = width
    for cell in sheet[1]:
        cell.font = Font(name="Microsoft YaHei", color="FFFFFF", bold=True)
        cell.fill = PatternFill("solid", fgColor="174B86")
    sheet.row_dimensions[1].height = 27
    sheet.freeze_panes = "B2"
    sheet.sheet_view.showGridLines = False
    return sheet


def append_ticks(sheet, raw):
    source = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    try:
        rows = source.active.values
        header = ("SecurityID","SendingTime","TradeTime","TradePrice","TradeQty","TradeAmount",
                  "BuyNo","SellNo","TradeBSFlag","TradeIndex","TradeChannel")
        if tuple(next(rows)) != header:
            raise ValueError("官方逐笔字段已变更")
        volume = amount_raw = 0
        prices, seen = [], set()
        for code, sent, time, price, size, amount, buy, sell, side, index, channel in rows:
            clock = format(Decimal(str(time)), "f")
            price, size, amount = int(price), int(size), int(amount)
            key = (channel, index)
            if (code != "601398.sh" or clock[:8] != SAMPLE.replace("-", "") or key in seen
                    or size <= 0 or price <= 0 or price*size != amount or side not in ("B","S","N")):
                raise ValueError(f"逐笔记录校验失败：{key}")
            seen.add(key)
            prices.append(Decimal(price) / 100000)
            volume += size
            amount_raw += amount
            text_time = f"{clock[8:10]}:{clock[10:12]}:{clock[12:14]}.{clock[14:17]}"
            sheet.append((SAMPLE, text_time, prices[-1], size, Decimal(amount)/100000,
                          int(buy), int(sell), side, int(index), int(channel),
                          format(Decimal(str(sent)), "f"), clock))
        return (len(seen), (prices[0], prices[-1], max(prices), min(prices)),
                volume, Decimal(amount_raw)/100000)
    finally:
        source.close()


def valuation_rows():
    """年度 EPS 单位为元。各年数据统一在次年 5 月 1 日启用。"""
    prefix = "https://v.icbc.com.cn/userfiles/"
    annual = [
        (2019, .86, "Resources/ICBCLTD/download/2020/920200328.pdf"),
        (2020, .86, "Resources/ICBCLTD/download/2023/2022bgzyA20230330.pdf#page=3"),
        (2021, .95, "Resources/ICBCLTD/download/2023/2022bgzyA20230330.pdf#page=3"),
        (2022, .97, "Resources/ICBCLTD/download/2023/2022bgzyA20230330.pdf#page=3"),
        (2023, .98, "resources/icbcltd/download/2025/8.pdf#page=313"),
        (2024, .98, "resources/icbcltd/download/2025/8.pdf#page=313"),
        (2025, 1.00, "resources/icbcltd/download/2026/2026032706.pdf#page=310"),
    ]
    shares = 269612212539
    return [(f"{year+1}-05-01", year, eps, shares, None, prefix+path, 356406257089) for year,eps,path in annual] + [
        ("2026-11-01", 2025, 1.00, shares, 1.05,
         prefix+"resources/icbcltd/download/2026/Announce20261030_5.pdf#page=9", 356406257089)]


def add_valuations(book):
    sheet = make_sheet(book,"估值参数",["模型启用日","年报年度","年度基本 EPS（元）",
                       "流通 A 股（股）","滚动 EPS 估算（元）","收益数据来源","普通股总股本（股）"],[17,14,24,25,24,85,24])
    for row in valuation_rows():
        sheet.append(row)
    sheet.auto_filter.ref = sheet.dimensions
    notes = book["来源与处理"]
    notes.append(("估值指标与处理", "年度基本 EPS 人工转录自工行年报并用比较栏核对。"
        "历史回放统一在次年 5 月 1 日切入新年报口径。2026-11-01 起另展示滚动估算 1.00+0.78−0.73。"
        "总市值按 A 股估值价乘普通股总股本 356,406,257,089 股；流通 A 股市值与换手率采用 269,612,212,539 股。"
        "量额、均价和振幅逐笔累计，不提前引入当日收盘数据。"))
    notes.append(("流通股本核对", "2019 年末与 2026 年中报期末股本。"
        "https://v.icbc.com.cn/userfiles/Resources/ICBCLTD/download/2021/2020ndbgA20210326.pdf#page=112 "
        "https://v.icbc.com.cn/userfiles/resources/icbcltd/download/2026/2026100805.pdf#page=43"))
    notes.append(("估值参数核对时间（北京时间）", datetime.now(CST).isoformat(timespec="seconds")))


def append_close(day):
    """Append one completed session without fetching or replacing older rows."""
    quote_url = TENCENT.format(day, day)
    check_url = ("https://quotes.sina.cn/cn/api/openapi.php/"
                 "CN_MarketDataService.getKLineData?symbol=sh601398&scale=240&ma=no&datalen=5")
    first, second = download(quote_url), download(check_url)
    reply = json.loads(first)["data"]["sh601398"]
    row = next(r for r in reply["day"] if r[0] == day)
    snap = reply["qt"]["sh601398"]
    if snap[30][:8] != day.replace("-","") or snap[30][8:12] < "1500":
        raise ValueError("快照日期或收盘时刻不匹配，底表未改动")
    other = next(r for r in json.loads(second)["result"]["data"] if r["day"] == day)
    op, cl, hi, lo, lots = map(Decimal,row[1:6])
    if (op,cl,hi,lo) != tuple(Decimal(other[k]) for k in ("open","close","high","low")):
        raise ValueError("两源日线价格不符")
    if abs(lots*100-Decimal(other["volume"]))>=100:
        raise ValueError("两源成交量差异超过一手")
    amount=Decimal(snap[35].split("/")[-1]); prev=Decimal(snap[4])
    vals=(op,cl,hi,lo,int(lots),amount,prev,Decimal(snap[43]),Decimal(snap[32]),cl-prev,Decimal(snap[38]))
    wb=load_workbook(OUTPUT)
    sheet=wb["历史日线"]; notes=wb["来源与处理"]
    last=sheet.cell(sheet.max_row,1).value.date()
    dt=date.fromisoformat(day)
    if dt<=last: raise ValueError("日期未向后延伸")
    sheet.append((dt,*vals))
    for i in range(1,13):
        sheet.cell(sheet.max_row,i).number_format=sheet.cell(sheet.max_row-1,i).number_format
    sheet.auto_filter.ref=sheet.dimensions
    for item, value in [
        ("追加日线与取数时间",day+" / "+datetime.now(CST).isoformat(timespec="seconds")),
        ("最新日来源与处理","腾讯不复权日线及收盘快照；成交额为快照字段 35 最后一项（元），成交量为手。新浪按股核对，保留腾讯整数手。"),
        ("最新日行情链接",quote_url),("最新日原始响应 SHA-256",hashlib.sha256(first).hexdigest()),
        ("新浪交叉来源",check_url),("新浪原始响应 SHA-256",hashlib.sha256(second).hexdigest()),
        ("追加核验",f"开高低收一致。腾讯 {int(lots):,} 手；新浪 {int(other['volume']):,} 股。"),
        ("追加处理脚本 SHA-256",hashlib.sha256(Path(__file__).read_bytes()).hexdigest())]:
        notes.append((item,value))
    with tempfile.NamedTemporaryFile(dir=OUTPUT.parent,suffix=".xlsx",delete=False) as f: temp=Path(f.name)
    try:
        wb.save(temp); wb.close(); os.replace(temp,OUTPUT)
    finally: temp.unlink(missing_ok=True)
    print(day, "收盘",cl, "日线",sheet.max_row-1)



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extend", action="store_true", help="校验并向前扩充现有底表")
    parser.add_argument("--append-close", help="单独追加已结束的最近一个交易日 YYYY-MM-DD")
    args = parser.parse_args()
    if args.append_close: return append_close(args.append_close)
    if OUTPUT.exists() and not args.extend:
        raise SystemExit(f"历史底表已存在，保留原文件：{OUTPUT}")
    urls = {"东方财富·基线日线": east_url(START, END),
            "中国投资信息·上交所逐笔": TICKS, "东方财富·样本日核对": east_url(SAMPLE, SAMPLE)}
    for year in range(2006, 2027, 2):
        begin = max(START, f"{year}-01-01")
        end = min(END, f"{year+1}-12-31")
        urls[f"腾讯·{year}至{year+1}"] = TENCENT.format(begin, end)
    with ThreadPoolExecutor(max_workers=3) as pool:
        blobs = dict(zip(urls, pool.map(download, urls.values())))
    daily = parse_days(blobs["东方财富·基线日线"])
    other = {}
    for label, blob in blobs.items():
        if label.startswith("腾讯"):
            for day, *fields in json.loads(blob)["data"]["sh601398"]["day"]:
                if day in other:
                    raise ValueError(f"交叉数据重复：{day}")
                other[day] = tuple(map(Decimal, fields[:5]))
    if min(daily) != START or max(daily) != END or len(other) < len(daily)*0.95:
        raise ValueError("覆盖不足，保留原工作簿")
    common = sorted(daily.keys() & other.keys())
    mismatch = [d for d in common if daily[d][:4] != other[d][:4]]
    missing = sorted(daily.keys() ^ other.keys())
    volume_diffs = [abs(daily[d][4]-other[d][4]) for d in common]
    differences = [(d, str(daily.get(d, ())[:5]), str(other.get(d, ())))
                   for d in sorted(set(mismatch + missing) | {d for d in common if daily[d][4] != other[d][4]})]
    if len(mismatch) > len(daily)*0.02 or len(missing) > len(daily)*0.02:
        raise ValueError("两源存在大量差异，停止更新")

    book = Workbook()
    book.remove(book.active)
    notes = make_sheet(book,"来源与处理",["项目","记录"],[29,105])
    days = make_sheet(book,"历史日线",
                      ["交易日","开盘价(元)","收盘价(元)","最高价(元)","最低价(元)","成交量(手)",
                       "成交额(元)","参考昨收(元)","振幅(%)","涨跌幅(%)","涨跌额(元)","换手率(%)"],
                      [16,15,15,15,15,17,23,18,14,14,15,14])
    for row_index, (day, values) in enumerate(daily.items(), 2):
        days.append((date.fromisoformat(day), *values))
        for i in range(1,13):
            cell = days.cell(row_index, i)
            cell.number_format = "yyyy-mm-dd" if i == 1 else "#,##0" if i == 6 else "#,##0.00"
    ticks = make_sheet(book,"逐笔成交样本",
                       ["交易日","成交时间","成交价(元)","成交量(股)","成交额(元)","买方委托号","卖方委托号",
                        "方向标志","成交序号","通道","原报送时间(文本)","原成交时间(文本)"],
                       [15,18,15,16,20,18,18,13,15,12,26,26])
    n, ohlc, volume, amount = append_ticks(ticks, blobs["中国投资信息·上交所逐笔"])
    ref = parse_days(blobs["东方财富·样本日核对"])[SAMPLE]
    if ohlc != ref[:4]:
        raise ValueError("逐笔聚合开高低收与样本日日线不符")
    vol_diff, cash_diff = volume - 100*ref[4], amount - ref[5]
    captured = datetime.now(CST).isoformat(timespec="seconds")
    notes_rows = [
        ("系统与标的","金三角交易系统｜工商银行 601398.SH｜真实历史，模拟流水另存 SQLite。"),
        ("获取时间（北京时间）",captured),
        ("历史范围与锚点",f"{START} 至 {END}，{len(daily)} 个交易日。末日收盘 {daily[END][1]:.2f} 元。"),
        ("日线取数","东方财富沪 A 工行，klt=101 日线，fqt=0 不复权。参考昨收 = 收盘价 − 日涨跌额，除权除息日可与上一日实际收盘不同。"),
        ("日线原字段","f51 至 f61 依次为日期、开、收、高、低、量(手)、额(元)、振幅、涨跌幅、涨跌额、换手率。保留源精度。"),
        ("单位","1 手 = 100 股。日线成交量以源数据的整数手保存；逐笔数量以股保存。百分数列以百分点表示，0.24 表示 0.24%。"),
        ("逐笔取数",f"中国投资信息有限公司公布的上交所工行 Level-2 逐笔样本。日期 {SAMPLE}，共 {n:,} 行，与日线锚点独立。"),
        ("逐笔换算","源 TradePrice、TradeAmount 除以 100,000，分别得到元/股和元；TradeQty 单位为股。逐行核对成交额 = 成交价 × 股数。"),
        ("原始字段映射","BuyNo、SellNo 为双方委托号，TradeIndex 为成交序号，TradeChannel 为通道。TradeBSFlag 原样保留。"),
        ("时间与排序","沿用官方文件行序。SendingTime 和 TradeTime 以源 Excel 已保存的数值转成文本，显示时间按该值拆分；源文件精度不能向上补全。"),
        ("日线交叉核对",f"共同 {len(common)} 日，OHLC 不同 {len(mismatch)} 日，单源日期 {len(missing)} 日，同日成交量最大差 {max(volume_diffs)} 手。差异保留东方财富原值。"),
        ("逐笔核验",f"{n:,} 个唯一的(通道,成交序号)，逐行价量额恒等。开/高/低/收为 {ohlc[0]:.2f}/{ohlc[2]:.2f}/{ohlc[3]:.2f}/{ohlc[1]:.2f} 元，和样本日独立日线一致。"),
        ("样本量额差异",f"逐笔 {volume:,} 股、{amount:,.2f} 元。日线 {ref[4]:,} 手、{ref[5]:,.2f} 元。逐笔减日线为 {vol_diff:+,} 股、{cash_diff:+,.2f} 元；保留两源数值。"),
        ("验证边界","样本提供成交和关联委托号。完整新增、撤单及初始队列须另有同股同日数据，不能由这张成交表推断。"),
        ("处理程序 SHA-256",hashlib.sha256(Path(__file__).read_bytes()).hexdigest()),
        ("来源页面","https://www.ciis.com.hk/hongkong/en/historicaldata1/sampledata/index.shtml"),
    ]
    for label, url in urls.items():
        notes_rows.extend([(label+" URL",url),
                           (label+" SHA-256",hashlib.sha256(blobs[label]).hexdigest())])
    for label, value in notes_rows:
        notes.append((label,value))
        dest = notes.cell(notes.max_row,2)
        dest.alignment = Alignment(wrap_text=True,vertical="center")
        if value.startswith("https://"):
            dest.hyperlink = value
            dest.style = "Hyperlink"
        notes.row_dimensions[notes.max_row].height = 33 if len(value) < 100 else 51
    add_valuations(book)
    for sheet in (days,ticks):
        sheet.auto_filter.ref = sheet.dimensions
    book.properties.title = "金三角交易系统｜工商银行历史数据"
    book.properties.creator = "金三角交易系统"
    for day, primary, secondary in differences:
        notes.append(("两源差异 "+day, "开、收、高、低、手数："+primary+" / "+secondary))
    if OUTPUT.exists():
        old = load_workbook(OUTPUT, read_only=True, data_only=True)
        try:
            if old.sheetnames != book.sheetnames:
                raise ValueError("旧底表包含额外工作表，停止覆盖")
            for dt, *vals in list(old["历史日线"].values)[1:]:
                if tuple(map(Decimal,map(str,vals))) != daily[dt.date().isoformat()]:
                    raise ValueError(f"原底表发生变更：{dt}")
            old_ticks = old["逐笔成交样本"].values
            from itertools import zip_longest
            for saved, fresh in zip_longest(old_ticks,ticks.values):
                if saved is None or fresh is None or any(str(a)!=str(b) and a!=b and
                    not (isinstance(a,(int,float)) and Decimal(str(a))==b) for a,b in zip(saved,fresh)):
                    raise ValueError("逐笔样本与原底表不一致")
            notes.append(("扩充前的底表 SHA-256",hashlib.sha256(OUTPUT.read_bytes()).hexdigest()))
            for k,v in old["来源与处理"].values:
                if k in ("获取时间（北京时间）","历史范围与锚点") or (k and k.endswith(" SHA-256")):
                    notes.append(("上版 "+k,v))
        finally:
            old.close()
    OUTPUT.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=OUTPUT.parent, suffix=".xlsx", delete=False) as tmp:
        temporary = Path(tmp.name)
    try:
        book.save(temporary)
        os.replace(temporary,OUTPUT)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"{OUTPUT.name}：{len(daily)} 个交易日，{n:,} 笔样本，末日收盘 {daily[END][1]:.2f} 元")


if __name__ == "__main__":
    main()
