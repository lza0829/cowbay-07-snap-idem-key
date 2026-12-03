"""快照幂等键 · 并键汇根（同请求键只许一张快照、一根根层）。

架构抉择（请求索引侧，一条物化故事）：

- ``合并键`` 表是请求键的唯一索引与收条：``请求键`` 带 UNIQUE；
  ``合并键号`` 一律由服务端以 ``并键-`` 前缀生成（``新号("并键")``），
  路由与服务均不接受客户端手填。
- 首打在同一个 SQLite 事务内落：合并键(半写→已成) + 快照簿一行 +
  cow层叠一行 + 合并流水一条 ``首打落根``，要么全成要么全不成。
  索引侧与根层侧引用的是同一对 ``快照号/根层号``，绝不各长一张快照。
- 同键重放命中 ``已成`` 合并键，原样回吐首打的 合并键号/快照号/根层号。
- 同键双线程对撞：进程内每键一把锁串行化临界区，库内 ``UNIQUE(请求键)``
  与 IntegrityError 兜底；败方不物化任何快照/根层（败方空手），只回吐胜方同号。
- 半截首打（层已落、合并键仍 ``半写``）由 :func:`收敛半截合并键` 认领到
  已落的同一对 快照号/根层号并收口为 ``已成``，拉起/重放时绝不另开第二根。
- 抽键（合并键行被删、合并键栏空）后再放：流水留有 ``首打落根`` 痕而无
  已成键，服务记 ``抽键拦截`` 并抛 :class:`幂等异常`（错码 ``合并键空``），
  不冒第二快照、不冒第二根层。

流水 ``合并流水`` 是只追加的核证 spine，可按 ``请求键`` 过滤并导出 CSV 样张。
"""
from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any

from app.modules.影卷栈 import 影卷异常, 现在, 新号

空桩名 = "快照幂等键"

_并键号正则 = re.compile(r"^并键-[0-9a-f]{10}$")
_物化事件 = ("首打落根", "半写收敛")
_拦截事件 = "抽键拦截"


class 幂等异常(影卷异常):
    """幂等汇根业务异常；``错码`` 供路由/测试机读。"""

    def __init__(self, 错码: str, 消息: str):
        self.错码 = 错码
        super().__init__(f"{错码}：{消息}")


# ---------------------------------------------------------------------------
# 每请求键进程内锁（同进程双线程对撞串行化；跨进程由 UNIQUE 兜底）
# ---------------------------------------------------------------------------
_键锁表: dict[str, threading.Lock] = {}
_锁表守护 = threading.Lock()


def _取键锁(请求键: str) -> threading.Lock:
    with _锁表守护:
        锁 = _键锁表.get(请求键)
        if 锁 is None:
            锁 = threading.Lock()
            _键锁表[请求键] = 锁
        return 锁


# ---------------------------------------------------------------------------
# 建表
# ---------------------------------------------------------------------------
def 初始化(c: sqlite3.Connection) -> None:
    c.executescript(
        """
CREATE TABLE IF NOT EXISTS 合并键 (
  合并键号 TEXT PRIMARY KEY,
  请求键 TEXT NOT NULL UNIQUE,
  卷号 TEXT NOT NULL,
  快照号 TEXT NOT NULL DEFAULT '',
  根层号 TEXT NOT NULL DEFAULT '',
  态 TEXT NOT NULL DEFAULT '半写',
  来源 TEXT NOT NULL DEFAULT '在线',
  建时 TEXT NOT NULL,
  成时 TEXT NOT NULL DEFAULT '',
  备注 TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS 合并流水 (
  流水号 TEXT PRIMARY KEY,
  请求键 TEXT NOT NULL,
  合并键号 TEXT NOT NULL DEFAULT '',
  事件 TEXT NOT NULL,
  卷号 TEXT NOT NULL DEFAULT '',
  快照号 TEXT NOT NULL DEFAULT '',
  根层号 TEXT NOT NULL DEFAULT '',
  说明 TEXT NOT NULL DEFAULT '',
  记时 TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_合并流水_键时 ON 合并流水(请求键, 记时);
CREATE INDEX IF NOT EXISTS idx_合并键_卷 ON 合并键(卷号);
"""
    )
    # 空桩台账同步为实装（seed 的空桩循环在本调用之前/之后都能幂等收敛）
    c.execute(
        """
INSERT INTO 空桩(名, 说明, 态) VALUES('快照幂等键', '同请求键汇一快照一根层（并键索引侧）', '实装')
ON CONFLICT(名) DO UPDATE SET 说明=excluded.说明, 态='实装'
"""
    )
    c.commit()


def 记流水(
    c: sqlite3.Connection,
    请求键: str,
    合并键号: str,
    事件: str,
    卷号: str = "",
    快照号: str = "",
    根层号: str = "",
    说明: str = "",
) -> str:
    流水号 = 新号("流")
    c.execute(
        """
INSERT INTO 合并流水(流水号,请求键,合并键号,事件,卷号,快照号,根层号,说明,记时)
VALUES(?,?,?,?,?,?,?,?,?)
""",
        (流水号, 请求键, 合并键号, 事件, 卷号, 快照号, 根层号, 说明, 现在()),
    )
    return 流水号


def 列流水(c: sqlite3.Connection, 请求键: str | None = None, 上限: int = 500) -> list[sqlite3.Row]:
    # 按 rowid（实际追加顺序）排序：同秒并发事件也能保持 首打→命中→拦截 的因果序
    if 请求键:
        return c.execute(
            "SELECT * FROM 合并流水 WHERE 请求键=? ORDER BY rowid ASC LIMIT ?",
            (请求键, 上限),
        ).fetchall()
    return c.execute(
        "SELECT * FROM 合并流水 ORDER BY rowid ASC LIMIT ?", (上限,)
    ).fetchall()


def 流水CSV(rows: list[sqlite3.Row]) -> str:
    """生成带 BOM 的 CSV 样张（Excel 直接打开不乱码）。"""
    列 = ["流水号", "记时", "请求键", "合并键号", "事件", "卷号", "快照号", "根层号", "说明"]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(列)
    for r in rows:
        d = dict(r)
        w.writerow([d.get(k, "") for k in 列])
    return "﻿" + buf.getvalue()


# ---------------------------------------------------------------------------
# 核证：assert_同键根层恒一 的底层判定
# ---------------------------------------------------------------------------
def 核同键(c: sqlite3.Connection, 请求键: str, 卷号: str | None = None) -> dict[str, Any]:
    """核一个请求键是否恒一。

    返回核证 dict：请求键 / 合并键有无 / 合并键号 / 快照号 / 根层号 /
    快照数 / 根层数 / 恒一 / 违例。快照数按该键收条与物化流水里出现的
    不同 快照号 去重计数——任何 >1 都是“同键冒第二快照”。
    """
    违例: list[str] = []
    键行 = c.execute(
        "SELECT * FROM 合并键 WHERE 请求键=? ORDER BY 建时 ASC, 合并键号 ASC", (请求键,)
    ).fetchall()
    已成 = [r for r in 键行 if r["态"] == "已成"]
    半写 = [r for r in 键行 if r["态"] == "半写"]
    if len(已成) > 1:
        违例.append("同键存在多条已成合并键")
    正 = 已成[-1] if 已成 else (半写[-1] if 半写 else None)

    合并键有无 = len(已成) >= 1
    合并键号 = 正["合并键号"] if 正 is not None else ""
    快照号 = 正["快照号"] if 正 is not None and 正["快照号"] else ""
    根层号 = 正["根层号"] if 正 is not None and 正["根层号"] else ""
    实卷号 = 卷号 or (正["卷号"] if 正 is not None else "")

    if 合并键号 and not _并键号正则.match(合并键号):
        违例.append("合并键号格式非法（须 并键-<10位hex>，且只能服务端生成）")

    # 该键所有“真实物化”凭据：已成收条 + 首打/收敛流水
    对集: set[tuple[str, str]] = set()
    for r in 已成:
        if r["快照号"] and r["根层号"]:
            对集.add((r["快照号"], r["根层号"]))
    事件行 = c.execute(
        f"SELECT 快照号,根层号 FROM 合并流水 WHERE 请求键=? AND 事件 IN ({','.join('?' * len(_物化事件))})",
        (请求键, *_物化事件),
    ).fetchall()
    for e in 事件行:
        if e["快照号"] and e["根层号"]:
            对集.add((e["快照号"], e["根层号"]))

    快照数 = len({s for s, _ in 对集})
    根层数 = len({l for _, l in 对集})
    if not 对集 and 快照号:
        快照数, 根层数 = 1, 1
    if 快照数 > 1:
        违例.append(f"同键多快照(快照数={快照数}>1)")
    if 根层数 > 1:
        违例.append(f"同键多根层(根层数={根层数}>1)")

    if 快照号:
        快 = c.execute("SELECT * FROM 快照簿 WHERE 快照号=?", (快照号,)).fetchone()
        if 快 is None:
            违例.append("快照簿缺该快照号")
        elif 实卷号 and 快["源卷"] != 实卷号:
            违例.append(f"快照源卷 {快['源卷']} 与请求卷 {实卷号} 不符")
    if 根层号:
        层 = c.execute("SELECT * FROM cow层叠 WHERE 层号=?", (根层号,)).fetchone()
        if 层 is None:
            违例.append("COW层叠缺该根层号")
        elif 快照号 and 层["快照号"] != 快照号:
            违例.append("根层挂到别的快照号（串根）")

    有首打痕 = c.execute(
        f"SELECT 1 FROM 合并流水 WHERE 请求键=? AND 事件 IN ({','.join('?' * len(_物化事件))}) LIMIT 1",
        (请求键, *_物化事件),
    ).fetchone()
    if not 合并键有无 and (有首打痕 or 半写):
        # 合并键栏空：要么被抽键，要么半写未收口（半写由收敛函数处理）
        违例.append("合并键空")

    return {
        "请求键": 请求键,
        "卷号": 实卷号,
        "合并键有无": 合并键有无,
        "合并键号": 合并键号,
        "快照号": 快照号,
        "根层号": 根层号,
        "快照数": 快照数,
        "根层数": 根层数,
        "合并键态": 正["态"] if 正 is not None else "无",
        "恒一": not 违例,
        "违例": 违例,
    }


def 合并汇根核(c: sqlite3.Connection) -> dict[str, Any]:
    """全量核证：每个请求键恒一 + 邻键收条不得串号。"""
    键证: list[dict[str, Any]] = []
    违例: list[str] = []

    for r in c.execute("SELECT DISTINCT 请求键 FROM 合并键 ORDER BY 请求键").fetchall():
        证 = 核同键(c, r["请求键"])
        键证.append(证)
        for v in 证["违例"]:
            if v not in 违例:
                违例.append(f"[{r['请求键']}] {v}")

    # 只有流水首打痕、没有已成键的键（抽键/空栏事故态）也要判红
    for r in c.execute(
        f"SELECT DISTINCT 请求键 FROM 合并流水 WHERE 事件 IN ({','.join('?' * len(_物化事件))})",
        _物化事件,
    ).fetchall():
        k = r["请求键"]
        if not c.execute(
            "SELECT 1 FROM 合并键 WHERE 请求键=? AND 态='已成' LIMIT 1", (k,)
        ).fetchone():
            证 = 核同键(c, k)
            if 证 not in 键证:
                键证.append(证)
            for v in 证["违例"]:
                条 = f"[{k}] {v}"
                if 条 not in 违例:
                    违例.append(条)

    # 邻键串号：同一 快照号/根层号 被两个请求键的已成收条引用
    for col, 名 in (("快照号", "快照号"), ("根层号", "根层号")):
        for row in c.execute(
            f"""
            SELECT {col} AS 号, COUNT(DISTINCT 请求键) AS k,
                   GROUP_CONCAT(DISTINCT 请求键) AS 键们
            FROM 合并键
            WHERE 态='已成' AND {col} <> ''
            GROUP BY {col} HAVING k > 1
            """
        ).fetchall():
            违例.append(f"[邻键串] {名} {row['号']} 被 {row['键们']} 共用")

    return {
        "键数": len(键证),
        "已成键": sum(1 for z in 键证 if z["合并键有无"]),
        "违例": 违例,
        "核对位": "通过" if not 违例 else "未齐",
        "键证": 键证,
    }


# ---------------------------------------------------------------------------
# 半截合并键收敛（单独可绿的函数）
# ---------------------------------------------------------------------------
def 收敛半截合并键(c: sqlite3.Connection, 请求键: str | None = None) -> dict[str, Any]:
    """收口 ``半写`` 合并键。

    层已落（快照簿 + cow层叠 都在且对得上）→ 把同一对号认领为已成，
    记 ``半写收敛`` 流水；绝不新建快照/根层。无落层可认的纯半写 → 作废，
    之后该键允许重新首打（真回滚态，没有物化物可重复）。
    """
    q = "SELECT * FROM 合并键 WHERE 态='半写'"
    args: list[Any] = []
    if 请求键:
        q += " AND 请求键=?"
        args.append(请求键)
    rows = c.execute(q, args).fetchall()
    明细: list[dict[str, Any]] = []
    for r in rows:
        层对得上 = bool(
            r["快照号"]
            and r["根层号"]
            and c.execute("SELECT 1 FROM 快照簿 WHERE 快照号=?", (r["快照号"],)).fetchone()
            and c.execute(
                "SELECT 1 FROM cow层叠 WHERE 层号=? AND 快照号=?",
                (r["根层号"], r["快照号"]),
            ).fetchone()
        )
        if 层对得上:
            c.execute(
                "UPDATE 合并键 SET 态='已成', 成时=? WHERE 合并键号=?",
                (现在(), r["合并键号"]),
            )
            记流水(
                c, r["请求键"], r["合并键号"], "半写收敛", r["卷号"],
                r["快照号"], r["根层号"],
                "半截首打层已落而键未收口；拉起认领导同一快照/根层，禁第二快照",
            )
            明细.append({
                "请求键": r["请求键"], "合并键号": r["合并键号"],
                "快照号": r["快照号"], "根层号": r["根层号"], "收敛": "认领已成",
            })
        else:
            c.execute(
                "UPDATE 合并键 SET 态='作废', 备注=? WHERE 合并键号=?",
                ((r["备注"] or "") + " 无落层可认，半写作废待重打", r["合并键号"]),
            )
            记流水(
                c, r["请求键"], r["合并键号"], "半写作废", r["卷号"],
                "", "", "半写无落层（真回滚态），作废后允许该键重新首打",
            )
            明细.append({
                "请求键": r["请求键"], "合并键号": r["合并键号"], "收敛": "作废待重打",
            })
    c.commit()
    return {"半写数": len(rows), "收敛数": len(明细), "明细": 明细}


def 拉起收敛(c: sqlite3.Connection) -> dict[str, Any]:
    """服务启动时调用：把库里所有半截合并键收口，杜绝拉起后冒第二根。"""
    return 收敛半截合并键(c, None)


# ---------------------------------------------------------------------------
# 夹具加载（snap_merge_hit / snap_merge_torn / 各再备场景）
# ---------------------------------------------------------------------------
_子表列 = {
    "合并键": ["合并键号", "请求键", "卷号", "快照号", "根层号", "态", "来源", "建时", "成时", "备注"],
    "快照簿": ["快照号", "源卷", "层代", "态", "引用数", "摘要", "打时"],
    "cow层叠": ["层号", "快照号", "父层", "序", "摘要", "落时"],
    "合并流水": ["流水号", "请求键", "合并键号", "事件", "卷号", "快照号", "根层号", "说明", "记时"],
}


def 加载夹具(c: sqlite3.Connection, 路径: str | Path) -> dict[str, Any]:
    """把声明式夹具 JSON 载入当前库（只做参数化 INSERT，不执行夹具内任何代码）。"""
    p = Path(路径)
    data = json.loads(p.read_text(encoding="utf-8"))
    初始化(c)
    载入: dict[str, int] = {}
    for row in data.get("卷册", []):
        c.execute(
            "INSERT OR IGNORE INTO 卷册(卷号,名,态,父快照,入册时) VALUES(?,?,?,?,?)",
            (row["卷号"], row.get("名", ""), row.get("态", "源"),
             row.get("父快照", ""), row.get("入册时", 现在())),
        )
    for 表, 列 in _子表列.items():
        行集 = data.get(表, [])
        for row in 行集:
            用列 = [k for k in 列 if k in row]
            ph = ",".join("?" for _ in 用列)
            c.execute(
                f"INSERT OR IGNORE INTO {表}({','.join(用列)}) VALUES({ph})",
                [row[k] for k in 用列],
            )
        载入[表] = len(行集)
    c.commit()
    return {
        "夹具": data.get("夹具", p.stem),
        "文件": str(p),
        "说明": data.get("说明", ""),
        "种子请求键": data.get("请求键", ""),
        "载入": 载入,
        "核": 合并汇根核(c),
    }


# ---------------------------------------------------------------------------
# 主入口：带请求键的幂等打快照
# ---------------------------------------------------------------------------
def _键响应(
    请求键: str,
    卷号: str,
    row: sqlite3.Row | None,
    动作: str,
    新建: bool,
    空手: bool,
    证: dict[str, Any],
    收敛: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "ok": True,
        "请求键": 请求键,
        "卷号": 卷号,
        "合并键号": row["合并键号"] if row is not None else "",
        "快照号": row["快照号"] if row is not None else "",
        "根层号": row["根层号"] if row is not None else "",
        "动作": 动作,
        "新建快照": 新建,
        "败方空手": 空手,
        "核证": 证,
        "半截收敛": 收敛 or {},
    }


def 打键快照(c: sqlite3.Connection, 卷号: str, 请求键: str, *, 来源: str = "在线") -> dict[str, Any]:
    """同请求键汇一根：首打落根出并键收条；重放/对撞回吐同号；抽键再放判红。"""
    请求键 = str(请求键 or "").strip()
    if not 请求键:
        raise 幂等异常("请求键空", "请求键不能为空；同键汇根必须带客户端请求键（如 SNAP-K1）")
    卷 = c.execute("SELECT * FROM 卷册 WHERE 卷号=?", (卷号,)).fetchone()
    if 卷 is None:
        raise 影卷异常("源卷不存在")
    if 卷["态"] not in ("源", "克隆"):
        raise 影卷异常("卷态不可打快照")

    with _取键锁(请求键):
        # 1) 拉起/重放前先收口半截（层已落 → 认领，不另开）
        收敛 = 收敛半截合并键(c, 请求键)

        row = c.execute("SELECT * FROM 合并键 WHERE 请求键=?", (请求键,)).fetchone()
        if row is not None and row["态"] == "已成":
            证 = 核同键(c, 请求键, 卷号)
            if not 证["恒一"]:
                # 已成收条却核证出多快照/串根等事故态：绝不假命中
                raise 幂等异常("合并键异常", "同键核证未过：" + "；".join(证["违例"]))
            记流水(
                c, 请求键, row["合并键号"], "重放命中", 卷号,
                row["快照号"], row["根层号"],
                "同键重放：回吐首打同号（请求键/快照号/根层号/合并键号不变）",
            )
            c.commit()
            return _键响应(请求键, 卷号, row, "重放命中", False, True, 证, 收敛)

        if row is not None and row["态"] == "半写":
            # 收敛后仍为半写意味着无落层 → 收敛函数已将其作废，重新读
            row = c.execute("SELECT * FROM 合并键 WHERE 请求键=?", (请求键,)).fetchone()

        # 2) 抽键/合并键空守卫：流水有首打物化痕而无已成键 → 红，不冒第二快照
        有首打痕 = c.execute(
            f"SELECT 1 FROM 合并流水 WHERE 请求键=? AND 事件 IN ({','.join('?' * len(_物化事件))}) LIMIT 1",
            (请求键, *_物化事件),
        ).fetchone()
        if 有首打痕 is not None and (row is None or row["态"] != "已成"):
            键号 = row["合并键号"] if row is not None else ""
            快号 = row["快照号"] if row is not None else ""
            层号 = row["根层号"] if row is not None else ""
            记流水(
                c, 请求键, 键号, _拦截事件, 卷号, 快号, 层号,
                "合并键栏空：首打已落根而无已成合并键（抽键/空栏）；拦截再放，禁冒第二快照",
            )
            c.commit()
            raise 幂等异常(
                "合并键空",
                f"请求键 {请求键} 首打已落根但合并键缺失/未收口；再放已拦截，"
                "未生成第二张快照、第二根 COW 层",
            )

        # 3) 首打：单事务落 合并键 + 快照簿 + cow层叠 + 流水
        ts = 现在()
        合并键号 = 新号("并键")  # 服务端生成，前缀「并键」；路由不接受手填
        快照号 = 新号("快")
        根层号 = 新号("层")
        代 = c.execute(
            "SELECT COALESCE(MAX(层代),0)+1 FROM 快照簿 WHERE 源卷=?", (卷号,)
        ).fetchone()[0]
        父层 = ""
        上行 = c.execute(
            """
            SELECT 层号 FROM cow层叠
            WHERE 快照号 IN (SELECT 快照号 FROM 快照簿 WHERE 源卷=? AND 态!='作废')
            ORDER BY 序 DESC LIMIT 1
            """,
            (卷号,),
        ).fetchone()
        if 上行:
            父层 = 上行["层号"]
        序 = c.execute("SELECT COALESCE(MAX(序),0)+1 FROM cow层叠").fetchone()[0]
        摘要 = f"并键汇根:{请求键}:{ts[-8:]}"

        try:
            c.execute(
                """
INSERT INTO 合并键(合并键号,请求键,卷号,快照号,根层号,态,来源,建时,成时,备注)
VALUES(?,?,?,?,?,'半写',?,?,?,'')
""",
                (合并键号, 请求键, 卷号, 快照号, 根层号, 来源, ts, ts),
            )
            c.execute(
                "INSERT INTO 快照簿(快照号,源卷,层代,态,引用数,摘要,打时) VALUES(?,?,?,?,?,?,?)",
                (快照号, 卷号, 代, "活", 0, 摘要, ts),
            )
            c.execute(
                "INSERT INTO cow层叠(层号,快照号,父层,序,摘要,落时) VALUES(?,?,?,?,?,?)",
                (根层号, 快照号, 父层, 序, 摘要, ts),
            )
            c.execute("UPDATE 合并键 SET 态='已成', 成时=? WHERE 合并键号=?", (ts, 合并键号))
            记流水(
                c, 请求键, 合并键号, "首打落根", 卷号, 快照号, 根层号,
                f"首打请求键 {请求键} 汇成一张快照一根层；合并键号服务端生成",
            )
            c.commit()
        except sqlite3.IntegrityError as e:
            # 跨进程/漏锁并发撞 UNIQUE(请求键)：败方回滚自己的半截，认胜方收条，空手
            c.rollback()
            w = c.execute("SELECT * FROM 合并键 WHERE 请求键=?", (请求键,)).fetchone()
            if w is not None and w["态"] == "已成":
                证 = 核同键(c, 请求键, 卷号)
                记流水(
                    c, 请求键, w["合并键号"], "对撞败方空手", 卷号,
                    w["快照号"], w["根层号"],
                    "同键并发撞请求键唯一约束；败方不物化快照/根层，回吐胜方同号",
                )
                c.commit()
                return _键响应(请求键, 卷号, w, "对撞败方空手", False, True, 证, 收敛)
            raise 幂等异常("合并键撞键", f"同键并发落键冲突且无已成胜方收条：{e}") from e

        成行 = c.execute("SELECT * FROM 合并键 WHERE 合并键号=?", (合并键号,)).fetchone()
        证 = 核同键(c, 请求键, 卷号)
        return _键响应(请求键, 卷号, 成行, "首打落根", True, False, 证, 收敛)
