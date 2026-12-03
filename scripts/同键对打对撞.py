#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/同键对打对撞.py — SNAP-K1 同键双线程对撞联调脚本（交付三）。

一条命令完成工单要求的同屏对拍与收口：

  1. 双线程带 Barrier 同冲请求键 SNAP-K1：只许一张快照、一根根层、一条并键；
     胜方首打落根，败方空手（不物化），两者回吐同号；
  2. 主线程再放 SNAP-K1：响应快照号/根层号/合并键号必须与首打同屏一致；
  3. 异键 SNAP-K2 新开：允许另号新根层，邻键合并键禁串；
  4. 吐核证：请求键、合并键有无、快照数、根层号；快照簿 / COW层叠 / 合并键 计数同改；
  5. 流水按 SNAP-K1 过滤，导出 CSV 样张到 scripts/输出/合并流水_SNAP-K1.csv；
  6. 红段：抽掉 SNAP-K1 合并键后再放，必须被错码「合并键空」拦截且零二根；
  7. 绿段：载入 fixtures/snap_merge_torn.json，半截合并键收敛函数认领已落层，
     再放与被认领层同号（半截幂等禁二根层）。

默认走服务层直连临时库（仅依赖标准库 + 本仓 app 模块，无需启动服务/装 fastapi）。
可选 `--服务 http://127.0.0.1:12600` 对正在运行的影卷服务做 HTTP 对撞与下载点验。

退出码 0 = 全部断言成立（含预期内的红拦截）；非 0 = 出现同键二根/串键等失控。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import tempfile
import threading
import urllib.request
from urllib.parse import quote, urlsplit, urlunsplit
from pathlib import Path

脚本目录 = Path(__file__).resolve().parent
工作区 = 脚本目录.parent
后端目录 = 工作区 / "backend"
夹具目录 = 工作区 / "fixtures"
输出目录 = 脚本目录 / "输出"
sys.path.insert(0, str(后端目录))

from app.modules import 影卷栈, 快照幂等键 as 并键  # noqa: E402

种子键 = "SNAP-K1"
邻键 = "SNAP-K2"


def 线(msg: str = "") -> None:
    print(msg, flush=True)


def 标题(t: str) -> None:
    线()
    线("=" * 76)
    线(t)
    线("=" * 76)


def 开库(目录: Path) -> sqlite3.Connection:
    c = sqlite3.connect(目录 / "影卷.db", timeout=10.0)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA busy_timeout=8000")
    影卷栈.初始化(c)
    并键.初始化(c)
    影卷栈.演示清台(c)
    return c


def 对拍表(各行: list[dict]) -> None:
    线("-" * 76)
    线(f"{'调用方':<14}{'动作':<16}{'新建':<6}{'空手':<6}{'合并键号':<22}{'快照号':<20}{'根层号'}")
    for 名, r in 各行:
        线(
            f"{名:<14}{str(r.get('动作','')):<16}"
            f"{('是' if r.get('新建快照') else '否'):<6}"
            f"{('是' if r.get('败方空手') else '否'):<6}"
            f"{r.get('合并键号',''):<22}{r.get('快照号',''):<20}{r.get('根层号','')}"
        )
    线("-" * 76)


# ---------------------------------------------------------------------------
# 本地服务层模式
# ---------------------------------------------------------------------------
def 本地对撞() -> int:
    标题("场景一 · SNAP-K1 双线程同键对撞 + 重放同屏对拍")
    d1 = Path(tempfile.mkdtemp(prefix="同键对撞_"))
    c = 开库(d1)
    dbp = d1 / "影卷.db"
    c.close()

    结果: list[dict] = []
    错误: list[BaseException] = []
    起跑 = threading.Barrier(2)

    def 对打(线程名: str) -> None:
        cc = sqlite3.connect(dbp, timeout=10.0)
        cc.row_factory = sqlite3.Row
        cc.execute("PRAGMA busy_timeout=8000")
        try:
            起跑.wait()
            r = 并键.打键快照(cc, "卷甲", 种子键)
            r["_线程"] = 线程名
            结果.append(r)
        except BaseException as e:  # noqa: BLE001
            错误.append(e)
        finally:
            cc.close()

    t1 = threading.Thread(target=对打, args=("线程A",), name="同键-A")
    t2 = threading.Thread(target=对打, args=("线程B",), name="同键-B")
    t1.start(); t2.start(); t1.join(20); t2.join(20)
    if 错误:
        raise RuntimeError(f"对撞线程异常：{错误}")
    if len(结果) != 2:
        raise RuntimeError(f"对撞应返回 2 份响应，实际 {len(结果)}")

    对拍表([(r.pop("_线程", "?"), r) for r in 结果])
    胜 = [r for r in 结果 if r["新建快照"]]
    if len(胜) != 1:
        raise AssertionError(f"双线程同键必须恰有一个首打胜方，实际新建={len(胜)}")
    胜方 = 胜[0]
    败方 = [r for r in 结果 if not r["新建快照"]][0]
    线(f"[对撞结论] 胜方={胜方['动作']}；败方动作={败方['动作']}、败方空手=是（未物化任何快照/根层）")

    # 主线程顺序重放，与胜方同屏对拍
    c = sqlite3.connect(dbp, timeout=10.0); c.row_factory = sqlite3.Row
    c.execute("PRAGMA busy_timeout=8000")
    try:
        重放 = 并键.打键快照(c, "卷甲", 种子键)
        对拍表([("首打胜方", 胜方), ("对撞败方", 败方), ("主线重放", 重放)])
        三同 = (
            胜方["合并键号"] == 败方["合并键号"] == 重放["合并键号"]
            and 胜方["快照号"] == 败方["快照号"] == 重放["快照号"]
            and 胜方["根层号"] == 败方["根层号"] == 重放["根层号"]
        )
        线(f"[同屏对拍] 请求键={种子键} 三方 合并键号/快照号/根层号 完全相同：{三同}")
        if not 三同:
            raise AssertionError("同键重放/对撞回吐号与首打不一致")

        证 = 并键.核同键(c, 种子键, "卷甲")
        线(
            f"[核证吐字] 请求键={证['请求键']} 合并键有无={证['合并键有无']} "
            f"合并键号={证['合并键号']} 快照数={证['快照数']} 根层数={证['根层数']} "
            f"根层号={证['根层号']} 恒一={证['恒一']}"
        )
        if not 证["恒一"] or 证["快照数"] != 1 or 证["根层数"] != 1:
            raise AssertionError(f"assert_同键根层恒一 失败：{证['违例']}")

        n键 = c.execute("SELECT COUNT(*) FROM 合并键 WHERE 请求键=?", (种子键,)).fetchone()[0]
        n快 = c.execute("SELECT COUNT(*) FROM 快照簿").fetchone()[0]
        n层 = c.execute("SELECT COUNT(*) FROM cow层叠").fetchone()[0]
        线(f"[簿层同改] 合并键行={n键}（须1） 快照簿行数={n快}（须1） COW层叠行数={n层}（须1）")
        if (n键, n快, n层) != (1, 1, 1):
            raise AssertionError(f"同键计数失控：合并键={n键} 快照={n快} 层={n层}")

        # 异键新开：允许新根层号
        异 = 并键.打键快照(c, "卷甲", 邻键)
        线(f"[异键新开] 请求键={邻键} 合并键号={异['合并键号']} 快照号={异['快照号']} 根层号={异['根层号']}")
        线(f"[异键另号点验] K2 根层 != K1 根层：{异['根层号'] != 证['根层号']}；K2 快照 != K1 快照：{异['快照号'] != 证['快照号']}")
        if 异["根层号"] == 证["根层号"] or 异["快照号"] == 证["快照号"]:
            raise AssertionError("异键新开必须获得新快照号/根层号")

        核 = 并键.合并汇根核(c)
        线(f"[合并核] 核对位={核['核对位']} 键数={核['键数']} 违例={核['违例']}")
        if 核["核对位"] != "通过":
            raise AssertionError(f"邻键串键或恒一核证未过：{核['违例']}")

        # 流水按 SNAP-K1 过滤并导出 CSV 样张
        rows = 并键.列流水(c, 种子键, 10000)
        线(f"[流水过滤] WHERE 请求键={种子键} 命中 {len(rows)} 条；事件序列="
           + " → ".join(r["事件"] for r in rows))
        if not rows or any(r["请求键"] != 种子键 for r in rows):
            raise AssertionError("SNAP-K1 流水过滤结果异常")
        输出目录.mkdir(parents=True, exist_ok=True)
        csv_path = 输出目录 / f"合并流水_{种子键}.csv"
        csv_path.write_text(并键.流水CSV(rows), encoding="utf-8")
        线(f"[样张下载] 已导出 CSV：{csv_path}（{csv_path.stat().st_size} 字节，带 BOM）")
        线(f"[服务下载点验] 启动服务后：curl -L \"http://127.0.0.1:12600/合并流水下载?请求键={种子键}\" -o 合并流水_{种子键}.csv")

        # 红段：抽键再放 → 合并键空
        标题("场景二 · 抽合并键后再放（须红：错码 合并键空，零二根）")
        c.execute("DELETE FROM 合并键 WHERE 请求键=?", (种子键,))
        c.commit()
        线("[抽键] 已删除 SNAP-K1 合并键行（合并键栏空；快照簿/COW层叠/流水保留）")
        try:
            并键.打键快照(c, "卷甲", 种子键)
        except 并键.幂等异常 as e:
            线(f"[红·已拦截] 错码={e.错码}｜{e}")
            if e.错码 != "合并键空":
                raise AssertionError(f"抽键再放错码应为 合并键空，实为 {e.错码}")
        else:
            raise AssertionError("抽键再放未被拦截——同键可能冒第二快照（红证失控）")
        n快2 = c.execute("SELECT COUNT(*) FROM 快照簿").fetchone()[0]
        n层2 = c.execute("SELECT COUNT(*) FROM cow层叠").fetchone()[0]
        n拦 = c.execute("SELECT COUNT(*) FROM 合并流水 WHERE 请求键=? AND 事件='抽键拦截'", (种子键,)).fetchone()[0]
        线(f"[红段核证] 快照簿={n快2}（K1+K2 共2，K1 仍只1） COW层叠={n层2}（共2） 抽键拦截流水={n拦}")
        k1快 = c.execute(
            "SELECT COUNT(DISTINCT 快照号) FROM 合并流水 WHERE 请求键=? AND 事件 IN ('首打落根','半写收敛')",
            (种子键,),
        ).fetchone()[0]
        if k1快 != 1 or n拦 != 1:
            raise AssertionError(f"抽键红段计数异常：K1物化号={k1快} 拦截={n拦}")
        c.close()
    finally:
        pass

    # 绿段：torn 半截收敛（独立库，避免与抽键现场互扰）
    标题("场景三 · snap_merge_torn 半截合并键拉起收敛（单独绿）")
    d2 = Path(tempfile.mkdtemp(prefix="同键torn_"))
    c2 = 开库(d2)
    try:
        info = 并键.加载夹具(c2, 夹具目录 / "snap_merge_torn.json")
        线(f"[夹具] {info['夹具']} 载入 {info['载入']}；载入后核证={info['核']['核对位']}（收敛前允许报 合并键空/半写）")
        半 = c2.execute("SELECT * FROM 合并键 WHERE 请求键=?", (种子键,)).fetchone()
        快前 = c2.execute("SELECT COUNT(*) FROM 快照簿").fetchone()[0]
        层前 = c2.execute("SELECT COUNT(*) FROM cow层叠").fetchone()[0]
        收 = 并键.收敛半截合并键(c2, 种子键)
        线(f"[收敛函数] {收}")
        if 收["收敛数"] != 1 or 收["明细"][0]["收敛"] != "认领已成":
            raise AssertionError(f"半截收敛未认领：{收}")
        if c2.execute("SELECT COUNT(*) FROM 快照簿").fetchone()[0] != 快前:
            raise AssertionError("半截收敛新增了快照——禁第二快照失败")
        if c2.execute("SELECT COUNT(*) FROM cow层叠").fetchone()[0] != 层前:
            raise AssertionError("半截收敛新增了根层——禁第二根失败")
        证2 = 并键.核同键(c2, 种子键, "卷甲")
        线(f"[收敛核证] 恒一={证2['恒一']} 快照数={证2['快照数']} 合并键号={证2['合并键号']} 根层号={证2['根层号']}")
        if not 证2["恒一"] or 证2["根层号"] != 半["根层号"]:
            raise AssertionError("收敛后未与已落层同号")
        再放 = 并键.打键快照(c2, "卷甲", 种子键)
        线(f"[收敛后重放] 动作={再放['动作']} 快照号={再放['快照号']} 根层号={再放['根层号']}（与半截层同号："
           f"{再放['根层号'] == 半['根层号']}）")
        if 再放["快照号"] != 半["快照号"] or 再放["根层号"] != 半["根层号"]:
            raise AssertionError("半截收敛后重放号不一致")
    finally:
        c2.close()

    标题("收口结论")
    线("绿：同键 SNAP-K1 双线程对撞恒一（一快照一根根层一并键，败方空手）；")
    线("绿：重放与首打 快照号/根层号/合并键号 同屏对拍一致；异键 SNAP-K2 另号新开；邻键不串；")
    线("红证：抽键再放被错码「合并键空」拦截且零二根；")
    线("绿：snap_merge_torn 半截合并键收敛认领已落层、禁第二根，收敛后重放同号；")
    线(f"样张：{输出目录 / f'合并流水_{种子键}.csv'}")
    return 0


# ---------------------------------------------------------------------------
# HTTP 服务模式（对正在运行的影卷服务）
# ---------------------------------------------------------------------------
def _编码URL(url: str) -> str:
    # 路由名/查询键含中文：urllib 不会自动百分号编码，先编码再发请求
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, quote(p.path, safe="/"),
                       quote(p.query, safe="=&%"), p.fragment))


def _无代理打开(url: str, data: bytes | None = None, headers: dict | None = None, method: str | None = None):
    # 联调目标是本机影卷服务：显式绕过环境代理，避免 localhost 被代理劫持
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(_编码URL(url), data=data, headers=headers or {}, method=method)
    return opener.open(req, timeout=15)


def _http_json(url: str, payload: dict | None = None, method: str | None = None) -> dict:
    headers = {"Content-Type": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        method = method or "POST"
    with _无代理打开(url, data=data, headers=headers, method=method) as r:
        return json.loads(r.read().decode("utf-8"))


def _http_bytes(url: str) -> bytes:
    with _无代理打开(url) as r:
        return r.read()


def 服务对撞(基址: str) -> int:
    基址 = 基址.rstrip("/")
    标题(f"HTTP 模式 · 对撞运行中的影卷服务 {基址}")
    健康 = _http_json(f"{基址}/健康", method="GET")
    线(f"[健康] {健康}")

    结果: list[dict] = []
    起跑 = threading.Barrier(2)

    def 打():
        起跑.wait()
        结果.append(_http_json(f"{基址}/合并打快照", {"卷号": "卷甲", "请求键": 种子键}))

    ts = [threading.Thread(target=打) for _ in range(2)]
    for t in ts: t.start()
    for t in ts: t.join(20)
    对拍表([(f"线程{i+1}", r) for i, r in enumerate(结果)])
    if len([r for r in 结果 if r.get("新建快照")]) != 1:
        raise AssertionError("HTTP 双线程对撞未出现恰好一个首打胜方")
    首号 = 结果[0]
    重放 = _http_json(f"{基址}/合并打快照", {"卷号": "卷甲", "请求键": 种子键})
    线(f"[HTTP重放] {重放['动作']} 合并键={重放['合并键号']} 快照={重放['快照号']} 根层={重放['根层号']}")
    if not all(r["快照号"] == 重放["快照号"] and r["根层号"] == 重放["根层号"] for r in 结果 + [重放]):
        raise AssertionError("HTTP 同键回吐号不一致")

    异 = _http_json(f"{基址}/合并打快照", {"卷号": "卷甲", "请求键": 邻键})
    线(f"[异键] {邻键} 根层={异['根层号']}（与 K1 不同：{异['根层号'] != 重放['根层号']}）")
    if 异["根层号"] == 重放["根层号"]:
        raise AssertionError("HTTP 异键未另开根层")

    流水 = _http_json(f"{基址}/合并流水?请求键={种子键}")
    线(f"[流水过滤] SNAP-K1 共 {len(流水)} 条；事件=" + " → ".join(r["事件"] for r in 流水))
    if not all(r["请求键"] == 种子键 for r in 流水):
        raise AssertionError("HTTP 流水过滤串键")
    输出目录.mkdir(parents=True, exist_ok=True)
    csv字节 = _http_bytes(f"{基址}/合并流水下载?请求键={种子键}")
    csv路径 = 输出目录 / f"合并流水_{种子键}_服务端.csv"
    csv路径.write_bytes(csv字节)
    线(f"[样张下载] {csv路径}（{len(csv字节)} 字节）")

    核 = _http_json(f"{基址}/合并核")
    线(f"[合并核] 核对位={核['核对位']} 违例={核['违例']}")
    if 核["核对位"] != "通过":
        raise AssertionError(f"服务端合并核未过：{核['违例']}")
    簿 = _http_json(f"{基址}/快照簿")
    层 = _http_json(f"{基址}/cow层叠")
    线(f"[簿层] 快照簿 {len(簿)} 行；COW层叠 {len(层)} 行（含历史/异键，K1 收条唯一以合并核为准）")
    标题("收口结论（HTTP）")
    线("绿：服务端 SNAP-K1 双线程对撞恒一、重放同号、异键另号、流水过滤与 CSV 下载可用、合并核通过。")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="SNAP-K1 同键对打对撞联调脚本")
    ap.add_argument("--服务", dest="服务", default=os.environ.get("COWBAY_URL", ""),
                    help="影卷服务基址，如 http://127.0.0.1:12600；缺省走本地服务层临时库模式")
    args = ap.parse_args()
    try:
        if args.服务:
            return 服务对撞(args.服务)
        return 本地对撞()
    except Exception as e:  # noqa: BLE001
        线()
        线(f"[失败] {type(e).__name__}: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
