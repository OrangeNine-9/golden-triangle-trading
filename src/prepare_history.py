"""Rebuild the fixed ICBC research workbook from its public sources."""
import hashlib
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
START, END = "2025-12-01", "2026-11-30"
SAMPLE = "2020-08-13"
TICKS = "https://www.ciis.com.hk/hongkong/en/uploadfiles/202102/03/2021020318021140364627.xlsx"
TENCENT = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh601398,day,{START},{END},640,"
CST = timezone(timedelta(hours=8))


def east_url(start, end):
    fields = "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"
    params = dict(secid="1.601398", klt=101, fqt=0, beg=start.replace("-", ""),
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


def main():
    if OUTPUT.exists():
        raise SystemExit(f"历史底表已存在，保留原文件：{OUTPUT}")
    urls = {"东方财富·基线日线": east_url(START, END), "腾讯·独立日线": TENCENT,
            "中国投资信息·上交所逐笔": TICKS, "东方财富·样本日核对": east_url(SAMPLE, SAMPLE)}
    blobs = {label: download(url) for label, url in urls.items()}
    daily = parse_days(blobs["东方财富·基线日线"])
    other = json.loads(blobs["腾讯·独立日线"])["data"]["sh601398"]["day"]
    if (list(daily) != [r[0] for r in other] or min(daily) != START or max(daily) != END):
        raise ValueError("两源交易日或请求起止日不一致")
    volume_diffs = []
    for day, op, close, high, low, vol, *_ in other:
        if daily[day][:4] != tuple(map(Decimal,(op,close,high,low))):
            raise ValueError(f"日线 OHLC 两源不符：{day}")
        volume_diffs.append(abs(daily[day][4] - Decimal(vol)))

    book = Workbook()
    book.remove(book.active)
    notes = make_sheet(book,"来源与处理",["项目","记录"],[29,105])
    days = make_sheet(book,"历史日线",
                      ["交易日","开盘价(元)","收盘价(元)","最高价(元)","最低价(元)","成交量(手)",
                       "成交额(元)","参考昨收(元)","振幅(%)","涨跌幅(%)","涨跌额(元)","换手率(%)"],
                      [16,15,15,15,15,17,23,18,14,14,15,14])
    for day, values in daily.items():
        days.append((date.fromisoformat(day), *values))
        for i, cell in enumerate(days[days.max_row], 1):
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
        ("日线交叉核对",f"腾讯不复权日线与东方财富逐日核对：日期与全部 {len(daily)} 日开高低收一致。成交量字段最大绝对差 {max(volume_diffs)} 手。"),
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
    for sheet in (days,ticks):
        sheet.auto_filter.ref = sheet.dimensions
    book.properties.title = "金三角交易系统｜工商银行历史数据"
    book.properties.creator = "金三角交易系统"
    buffer = BytesIO()
    book.save(buffer)
    OUTPUT.parent.mkdir(exist_ok=True)
    with OUTPUT.open("xb") as dest:
        dest.write(buffer.getvalue())
    print(f"{OUTPUT.name}：{len(daily)} 个交易日，{n:,} 笔样本，末日收盘 {daily[END][1]:.2f} 元")


if __name__ == "__main__":
    main()
