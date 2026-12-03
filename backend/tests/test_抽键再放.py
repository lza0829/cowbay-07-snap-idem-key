# -*- coding: utf-8 -*-
"""交付测试二：抽合并键后再放须红（错码 合并键空）。

收口顺序的“红”段：
1. SNAP-K1 正常首打 + 重放，建成并键收条（一快照一根层）；
2. 抽掉合并键行（复现线上事故“合并键栏却空”，快照簿/COW层叠/流水仍在）；
3. 同键再放：硬化服务必须记 ``抽键拦截`` 并抛错码 ``合并键空``（HTTP 400），
   快照数/根层数保持 1，不得补键、不得冒第二快照；
4. 对照红证：同样抽键后走“只查合并键表、无键就新开”的朴素老路，
   必然长出第二张快照/第二根层——证明本测试抓的正是该缺陷；
5. snap_merge_二根.json 事故夹具必须被合并核证判红（同键快照数>1），
   服务对该键拒绝假命中。

运行：
    cd /workspace/backend
    python -m pytest tests/test_抽键再放.py -v
    python tests/test_抽键再放.py   # 直接运行红段自检
"""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
WORKSPACE = BACKEND.parent
sys.path.insert(0, str(BACKEND))

夹具目录 = WORKSPACE / "fixtures"

from app.modules import 影卷栈, 快照幂等键 as 并键  # noqa: E402


def _新库() -> tuple[sqlite3.Connection, Path]:
    d = Path(tempfile.mkdtemp(prefix="并键抽键_"))
    c = sqlite3.connect(d / "影卷.db", timeout=10.0)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA busy_timeout=8000")
    影卷栈.初始化(c)
    并键.初始化(c)
    影卷栈.演示清台(c)
    return c, d


def _抽键(c: sqlite3.Connection, 请求键: str = "SNAP-K1") -> None:
    """抽掉合并键行（模拟合并键栏空 / 索引丢失），不动簿、层、流水。"""
    n = c.execute("DELETE FROM 合并键 WHERE 请求键=?", (请求键,)).rowcount
    c.commit()
    assert n == 1, "抽键前置：应存在一条 SNAP-K1 合并键"


@pytest.fixture()
def client(tmp_path):
    from fastapi.testclient import TestClient

    import app.db as dbmod

    dbmod.数据目录 = tmp_path
    dbmod.库路径 = tmp_path / "影卷.db"
    from app import seed

    seed.初始化库()
    from app.main import app

    return TestClient(app)


# ---------------------------------------------------------------------------
# 红段主断言：抽键再放 → 合并键空，且不冒二根
# ---------------------------------------------------------------------------
def test_抽合并键后再放_服务层判红_错码合并键空_不冒二根():
    c, _ = _新库()
    try:
        首 = 并键.打键快照(c, "卷甲", "SNAP-K1")
        并键.打键快照(c, "卷甲", "SNAP-K1")  # 正常重放
        assert c.execute("SELECT COUNT(*) FROM 快照簿").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM cow层叠").fetchone()[0] == 1

        _抽键(c)
        # 抽键后核证：合并键有无=False，违例含「合并键空」
        证空 = 并键.核同键(c, "SNAP-K1", "卷甲")
        assert 证空["合并键有无"] is False
        assert "合并键空" in 证空["违例"]

        快前 = c.execute("SELECT COUNT(*) FROM 快照簿").fetchone()[0]
        层前 = c.execute("SELECT COUNT(*) FROM cow层叠").fetchone()[0]

        with pytest.raises(并键.幂等异常) as ei:
            并键.打键快照(c, "卷甲", "SNAP-K1")
        assert ei.value.错码 == "合并键空"
        assert "合并键空" in str(ei.value)

        # 红拦截后：一张快照、一根根层都不许增加
        assert c.execute("SELECT COUNT(*) FROM 快照簿").fetchone()[0] == 快前 == 1
        assert c.execute("SELECT COUNT(*) FROM cow层叠").fetchone()[0] == 层前 == 1
        # 拦截不自动补合并键（保持红证现场，交由修复/收敛流程处置）
        assert c.execute(
            "SELECT COUNT(*) FROM 合并键 WHERE 请求键='SNAP-K1'"
        ).fetchone()[0] == 0
        # 只追加一条抽键拦截流水，且没有新增首打
        assert c.execute(
            "SELECT COUNT(*) FROM 合并流水 WHERE 请求键='SNAP-K1' AND 事件='抽键拦截'"
        ).fetchone()[0] == 1
        assert c.execute(
            "SELECT COUNT(*) FROM 合并流水 WHERE 请求键='SNAP-K1' AND 事件='首打落根'"
        ).fetchone()[0] == 1
    finally:
        c.close()


def test_抽键再放_路由层400_错码合并键空_两路由一致(client):
    r = client.post("/合并打快照", json={"卷号": "卷甲", "请求键": "SNAP-K1"})
    assert r.status_code == 200, r.text
    client.post("/合并打快照", json={"卷号": "卷甲", "请求键": "SNAP-K1"})

    import app.db as dbmod

    cc = dbmod.连接()
    try:
        cc.execute("DELETE FROM 合并键 WHERE 请求键='SNAP-K1'")
        cc.commit()
    finally:
        cc.close()

    # 专用并键路由
    r1 = client.post("/合并打快照", json={"卷号": "卷甲", "请求键": "SNAP-K1"})
    assert r1.status_code == 400
    assert "合并键空" in r1.text

    # 扩展后的演示快照路由（带请求键）同样判红
    r2 = client.post("/演示快照", json={"卷号": "卷甲", "请求键": "SNAP-K1"})
    assert r2.status_code == 400
    assert "合并键空" in r2.text

    # 簿与层始终各一
    assert len(client.get("/快照簿").json()) == 1
    assert len(client.get("/cow层叠").json()) == 1
    核 = client.get("/合并核").json()
    assert 核["核对位"] == "未齐"
    assert any("合并键空" in v for v in 核["违例"])


# ---------------------------------------------------------------------------
# 对照红证：朴素“查无键就新开”的老路在抽键后必然冒第二根（测试有牙）
# ---------------------------------------------------------------------------
def test_对照_朴素老路抽键再放必冒第二快照第二根():
    c, _ = _新库()
    try:
        首 = 并键.打键快照(c, "卷甲", "SNAP-K1")
        _抽键(c)

        def 朴素再放(cc, 卷号, 请求键):
            # 缺陷模式：只信合并键表的当前行；键被抽走就当新请求，直接主链打快照
            有 = cc.execute("SELECT 1 FROM 合并键 WHERE 请求键=?", (请求键,)).fetchone()
            if 有:
                return {"命中": True}
            return 影卷栈.演示快照(cc, 卷号)  # 无请求键语义，直接长新快照+新根层

        老二 = 朴素再放(c, "卷甲", "SNAP-K1")
        assert "快照号" in 老二 and "层号" in 老二
        assert 老二["快照号"] != 首["快照号"]
        assert c.execute("SELECT COUNT(*) FROM 快照簿").fetchone()[0] == 2
        assert c.execute("SELECT COUNT(*) FROM cow层叠").fetchone()[0] == 2
        # 这正是工单描述的事故：两张活快照、两根 COW 根层、合并键栏空
        assert c.execute("SELECT COUNT(*) FROM 合并键").fetchone()[0] == 0
    finally:
        c.close()


def test_硬化服务抽键再放与朴素老路形成红绿对照():
    # 同一事故起点，硬化路径必须红拦截、计数不增
    c, _ = _新库()
    try:
        并键.打键快照(c, "卷甲", "SNAP-K1")
        _抽键(c)
        with pytest.raises(并键.幂等异常) as ei:
            并键.打键快照(c, "卷甲", "SNAP-K1")
        assert ei.value.错码 == "合并键空"
        assert c.execute("SELECT COUNT(*) FROM 快照簿").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM cow层叠").fetchone()[0] == 1
    finally:
        c.close()


# ---------------------------------------------------------------------------
# 事故夹具：同键冒第二根层 → 核证必红；服务拒绝假命中
# ---------------------------------------------------------------------------
def test_二根夹具_同键快照数大于一_核证判红且服务拒假命中():
    c, _ = _新库()
    try:
        info = 并键.加载夹具(c, 夹具目录 / "snap_merge_二根.json")
        核 = info["核"]
        assert 核["核对位"] == "未齐"
        joined = " | ".join(核["违例"])
        assert "同键多快照" in joined or "同键多根层" in joined

        证 = 并键.核同键(c, "SNAP-K1", "卷甲")
        assert 证["恒一"] is False
        assert 证["快照数"] >= 2 and 证["根层数"] >= 2

        # 已成收条虽在，但核证不过 → 服务不得把第二根瞒过去当命中
        with pytest.raises(并键.幂等异常) as ei:
            并键.打键快照(c, "卷甲", "SNAP-K1")
        assert ei.value.错码 == "合并键异常"
    finally:
        c.close()


# ---------------------------------------------------------------------------
# 交付夹具齐备
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("文件名", [
    "snap_merge_hit.json",
    "snap_merge_torn.json",
    "snap_merge_半写.json",
    "snap_merge_二根.json",
    "snap_merge_交错.json",
    "snap_merge_邻键.json",
])
def test_交付夹具存在且为合法JSON(文件名):
    p = 夹具目录 / 文件名
    assert p.exists(), f"缺夹具 {p}"
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["夹具"]
    assert "SNAP-K1" in json.dumps(data, ensure_ascii=False)


def test_错码字面量_合并键空():
    e = 并键.幂等异常("合并键空", "x")
    assert e.错码 == "合并键空"
    assert "合并键空" in str(e)


# ---------------------------------------------------------------------------
# 直接运行：红段自检（红是预期被拦住的业务红，脚本退出码仍为 0）
# ---------------------------------------------------------------------------
def 抽键再放红段自检() -> int:
    print("=" * 72)
    print("自检：test_抽键再放 · 先抽键再放（须红：错码 合并键空）")
    print("=" * 72)
    c, _ = _新库()
    try:
        首 = 并键.打键快照(c, "卷甲", "SNAP-K1")
        print(f"[首打成功] 请求键=SNAP-K1 合并键={首['合并键号']} "
              f"快照数=1 根层号={首['根层号']}（可核到合并键收条）")
        _抽键(c)
        print("[抽键] 已 DELETE 合并键表 SNAP-K1 行（合并键栏空；簿/层/流水保留）")
        try:
            并键.打键快照(c, "卷甲", "SNAP-K1")
        except 并键.幂等异常 as e:
            print(f"[红·已拦截] 错码={e.错码}；{e}")
        else:
            print("[红·失控] 抽键再放竟然成功，疑似又冒快照！")
            return 1
        n快 = c.execute("SELECT COUNT(*) FROM 快照簿").fetchone()[0]
        n层 = c.execute("SELECT COUNT(*) FROM cow层叠").fetchone()[0]
        n拦 = c.execute(
            "SELECT COUNT(*) FROM 合并流水 WHERE 事件='抽键拦截'"
        ).fetchone()[0]
        print(f"[核证现场] 快照数={n快}（须=1） 根层数={n层}（须=1） 抽键拦截流水={n拦}（须=1）")
        assert n快 == 1 and n层 == 1 and n拦 == 1
    finally:
        c.close()

    c2, _ = _新库()
    try:
        info = 并键.加载夹具(c2, 夹具目录 / "snap_merge_二根.json")
        print(f"[二根夹具核证] 核对位={info['核']['核对位']} 违例={info['核']['违例']}")
        assert info["核"]["核对位"] == "未齐"
    finally:
        c2.close()
    print("收口：抽键再放红证成立（合并键空拦截、零二根）；二根脏夹具判红")
    return 0


if __name__ == "__main__":
    raise SystemExit(抽键再放红段自检())
