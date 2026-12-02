"""Windows desktop launcher for the local trading terminal."""
import argparse
import os
import queue
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from tkinter import Tk, StringVar, filedialog, ttk

import run
from src.distribution import TEMPLATE, WORKBOOK_NAME, resolve_workbook


def chrome_path():
    paths = [Path(os.environ[key]) / "Google/Chrome/Application/chrome.exe"
             for key in ("LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)") if os.environ.get(key)]
    return next((path for path in paths if path.is_file()), shutil.which("chrome"))


def serve(args, notify):
    run.DATA = args.data_dir
    run.DB = run.DATA / "market.sqlite"
    seed = Path(sys.executable).with_name(WORKBOOK_NAME) if getattr(sys, "frozen", False) else None
    run.WORKBOOK = resolve_workbook(run.DATA / WORKBOOK_NAME, seed=seed, offline=args.offline,
                                    progress=lambda msg: notify("status", msg))
    notify("status", "正在载入行情和本地账本…")
    run.initialize()
    try:
        server = run.ThreadingHTTPServer(("127.0.0.1", args.port), run.Handler)
    except OSError:
        if args.port != 8766:
            raise
        server = run.ThreadingHTTPServer(("127.0.0.1", 0), run.Handler)
    with server:
        notify("ready", server)
        server.serve_forever()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path,
                        default=Path(os.environ["LOCALAPPDATA"]) / "GoldenTriangleTrader" / "data")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--offline", action="store_true", help="优先使用本机已有数据，不访问网络")
    args = parser.parse_args()
    root = Tk()
    root.title("金三角交易系统")
    root.iconbitmap(str(run.ROOT / "resources" / "app.ico"))
    root.geometry("495x245")
    root.minsize(465, 225)
    root.configure(bg="#f1f5f8")
    panel = ttk.Frame(root, padding=20)
    panel.pack(expand=True, fill="both")
    ttk.Label(panel, text="金三角交易系统", font=("Microsoft YaHei UI", 18, "bold"),
              foreground="#143e60").pack(anchor="w")
    status = StringVar(value="正在启动本地交易服务…")
    address = StringVar()
    ttk.Label(panel, textvariable=status, wraplength=440).pack(anchor="w", pady=(10, 4))
    address_field = ttk.Entry(panel, textvariable=address, state="readonly")
    address_field.pack(fill="x", pady=(0, 10))
    controls = ttk.Frame(panel)
    controls.pack(fill="x")
    events = queue.Queue()
    server = None

    def launch():
        path = chrome_path()
        if path:
            subprocess.Popen([str(path), address.get()])
        else:
            status.set("服务已就绪。可复制下方地址，在浏览器中打开。")

    def start():
        retry.pack_forget()
        import_data.pack_forget()
        def worker():
            try:
                serve(args, lambda kind, value: events.put((kind, value)))
            except Exception as exc:
                events.put(("error", str(exc)))
        threading.Thread(target=worker, daemon=True).start()

    def import_file():
        filename = filedialog.askopenfilename(title="选择完整的工商银行历史数据", filetypes=[("Excel", "*.xlsx")])
        if not filename:
            return
        from openpyxl import load_workbook
        from contextlib import closing
        from tempfile import NamedTemporaryFile
        target = args.data_dir / WORKBOOK_NAME
        try:
            args.data_dir.mkdir(parents=True, exist_ok=True)
            with closing(load_workbook(filename, read_only=True)) as book:
                if not {"历史日线","来源与处理","逐笔成交样本","估值参数"}.issubset(book.sheetnames) or book["逐笔成交样本"].max_row != 29634:
                    raise ValueError("请选择包含完整逐笔成交的项目 Excel")
            if Path(filename).resolve() != target.resolve():
                with NamedTemporaryFile(dir=target.parent, delete=False) as cache:
                    temp = Path(cache.name)
                try:
                    shutil.copyfile(filename, temp)
                    os.replace(temp, target)
                finally:
                    temp.unlink(missing_ok=True)
            if server:
                import_data.pack_forget()
                status.set("完整底表已保存。重新启动后选择 2020-08-13 新开历史场次，即可回放真实逐笔。")
            else:
                start()
        except Exception as exc:
            status.set(str(exc))

    open_button = ttk.Button(controls, text="打开交易台", command=launch, state="disabled")
    open_button.pack(side="left")
    retry = ttk.Button(controls, text="重试", command=start)
    import_data = ttk.Button(controls, text="导入已有底表", command=import_file)
    ttk.Button(controls, text="退出服务", command=root.destroy).pack(side="right")

    def update():
        nonlocal server
        while not events.empty():
            kind, value = events.get()
            if kind == "ready":
                server = value
                address.set(f"http://127.0.0.1:{server.server_port}/")
                status.set("本地交易服务已就绪。关闭此窗口即退出，账本自动保存。")
                open_button.configure(state="normal")
                if not args.no_browser:
                    launch()
                if run.WORKBOOK == TEMPLATE:
                    status.set("已启用内置日线，历史逐笔由日线模拟。导入完整底表并重启，可使用真实逐笔。")
                    import_data.pack(side="left", padx=5)
            elif kind == "error":
                status.set("启动未完成。可重试或导入工行底表。 " + value)
                retry.pack(side="left", padx=5)
                import_data.pack(side="left")
            else:
                status.set(value)
        root.after(140, update)

    start()
    root.after(0, update)
    root.mainloop()
    if server:
        server.shutdown()


if __name__ == "__main__":
    main()
