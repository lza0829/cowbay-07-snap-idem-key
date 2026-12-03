# -*- coding: utf-8 -*-
"""交付测试一：同键汇根恒一（assert_同键根层恒一）。

覆盖：
- SNAP-K1 首打成功即出「并键」收条（请求键/合并键号/快照号/根层号）；
- 同键重放响应的快照号、根层号、合并键号与首打完全相同（同屏对拍）；
- 同键双线程对撞只许一张活快照、一根根层，败方空手；
- 异键 SNAP-K2 新开允许新根层号，邻键合并键禁串；
- snap_merge_hit / snap_merge_torn / snap_merge_半写 / snap_merge_交错 /
  snap_merge_邻键 夹具各自的收敛与核证；
- 合并键号服务端生成（前缀「并键」），路由拒收手填；
- 流水按 SNAP-K1 过滤、CSV 样张可下载；/影卷核 同改。

运行：
    cd /workspace/backend
    python -m pytest tests/test_同键汇根恒一.py -v
    # 也可直接运行本文件做无夹具自检：
    python tests/test_同键汇根恒一.py
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
import tempfile
import threading
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
WORKSPACE = BACKEND.parent
sys.path.insert(0, str(BACKEND))

夹具目录 = WORKSPACE / "fixtures"

from app.modules import 影卷栈, 快照幂等键 as 并键  # noqa: E402

并键号正则 = re.compile(r"^并键-[0-9a-f]{10}$")


# ---------------------------------------------------------------------------
# 夹具与具名断言
# ---------------------------------------------------------------------------
def _开库(目录: Path) -> sqlite3.Connection:
    p = 目录 / "影卷.db"
    c = sqlite3.connect(p, timeout=10.0)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA busy_timeout=8000")
    影卷栈.初始化(c)
    并键.初始化(c)
    影卷栈.演示清台(c)  # 建卷甲/卷乙并清空主链表
    return c


def _新库() -> tuple[sqlite3.Connection, Path]:
    d = Path(tempfile.mkdtemp(prefix="并键恒一_"))
    return _开库(d), d


def assert_同键根层恒一(c: sqlite3.Connection, 请求键: str = "SNAP-K1", 卷号: str = "卷甲") -> dict:
    """具名断言：同一请求键在宿主卷上只许一条已成合并键、一张快照、一根根层。

    核证吐字段：请求键 / 合并键有无 / 合并键号 / 快照号 / 根层号 / 快照数 / 根层数。
    违例即抛 AssertionError（pytest 中为红）。
    """
    证 = 并键.核同键(c, 请求键, 卷号)
    assert 证["合并键有无"] is True, f"{请求键} 合并键栏空：{证['违例']}"
    assert 证["合并键号"], f"{请求键} 缺合并键号"
    assert 并键号正则.match(证["合并键号"]), (
        f"合并键号须为 并键-<10位hex> 且服务端生成：{证['合并键号']}"
    )
    assert 证["快照号"] and 证["根层号"], f"{请求键} 收条缺快照号/根层号：{证}"
    assert 证["快照数"] == 1, f"同键下快照数大于一即红：{证['快照数']}（{证['违例']}）"
    assert 证["根层数"] == 1, f"同键下根层数大于一即红：{证['根层数']}（{证['违例']}）"
    assert 证["恒一"] is True, f"assert_同键根层恒一 失败：{证['违例']}"

    快 = c.execute("SELECT * FROM 快照簿 WHERE 快照号=?", (证["快照号"],)).fetchone()
    层 = c.execute("SELECT * FROM cow层叠 WHERE 层号=?", (证["根层号"],)).fetchone()
    assert 快 is not None, "快照簿查不到收条快照号"
    assert 快["源卷"] == 卷号, "快照源卷与请求卷不一致"
    assert 快["态"] == "活", f"快照态非活：{快['态']}"
    assert 层 is not None, "COW层叠查不到收条根层号"
    assert 层["快照号"] == 证["快照号"], "根层与快照挂载关系不一致"
    return 证


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """HTTP 客户端：独立临时库，逐测隔离。"""
    from fastapi.testclient import TestClient

    import app.db as dbmod

    dbmod.数据目录 = tmp_path
    dbmod.库路径 = tmp_path / "影卷.db"
    from app import seed

    seed.初始化库()
    from app.main import app

    return TestClient(app)


# ---------------------------------------------------------------------------
# 1. 首打 + 重放：同屏对拍同号
# ---------------------------------------------------------------------------
def test_同键首打重放同号_assert恒一():
    c, _ = _新库()
    try:
        首打 = 并键.打键快照(c, "卷甲", "SNAP-K1")
        assert 首打["动作"] == "首打落根"
        assert 首打["新建快照"] is True
        assert 首打["败方空手"] is False

        重放 = 并键.打键快照(c, "卷甲", "SNAP-K1")
        assert 重放["动作"] == "重放命中"
        assert 重放["新建快照"] is False
        assert 重放["败方空手"] is True

        # 同屏对拍：重放三个号必须与首打完全相同
        assert 重放["请求键"] == 首打["请求键"] == "SNAP-K1"
        assert 重放["合并键号"] == 首打["合并键号"]
        assert 重放["快照号"] == 首打["快照号"]
        assert 重放["根层号"] == 首打["根层号"]

        证 = assert_同键根层恒一(c)
        assert 证["请求键"] == "SNAP-K1"
        assert 证["合并键有无"] is True
        assert 证["快照数"] == 1 and 证["根层数"] == 1

        assert c.execute("SELECT COUNT(*) FROM 合并键 WHERE 请求键='SNAP-K1'").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM 快照簿").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM cow层叠").fetchone()[0] == 1
        assert c.execute(
            "SELECT COUNT(*) FROM 合并流水 WHERE 请求键='SNAP-K1' AND 事件='首打落根'"
        ).fetchone()[0] == 1
    finally:
        c.close()


def test_具名断言函数本身可直接核证():
    c, _ = _新库()
    try:
        并键.打键快照(c, "卷甲", "SNAP-K1")
        证 = assert_同键根层恒一(c, "SNAP-K1", "卷甲")
        assert set(["请求键", "合并键有无", "合并键号", "快照数", "根层号", "快照号", "根层号"]).issubset(证.keys())
    finally:
        c.close()


# ---------------------------------------------------------------------------
# 2. 同键双线程对撞：只一快照一根根层，败方空手
# ---------------------------------------------------------------------------
def test_同键双线程对撞只一快照一根层():
    d = Path(tempfile.mkdtemp(prefix="并键对撞_"))
    c = _开库(d)
    dbp = d / "影卷.db"
    c.close()

    结果: list[dict] = []
    异常: list[BaseException] = []
    起跑 = threading.Barrier(2)

    def 对打():
        cc = sqlite3.connect(dbp, timeout=10.0)
        cc.row_factory = sqlite3.Row
        cc.execute("PRAGMA busy_timeout=8000")
        try:
            起跑.wait()  # 两线程同时冲进同键临界区
            结果.append(并键.打键快照(cc, "卷甲", "SNAP-K1"))
        except BaseException as e:  # noqa: BLE001 - 对撞测试要把败因带出来
            异常.append(e)
        finally:
            cc.close()

    线程 = [threading.Thread(target=对打, name=f"同键对撞-{i}") for i in range(2)]
    for t in 线程:
        t.start()
    for t in 线程:
        t.join(20)

    assert not 异常, f"对撞线程异常：{异常}"
    assert len(结果) == 2
    胜 = [r for r in 结果 if r["新建快照"]]
    assert len(胜) == 1, f"必须恰有一个首打胜方，实际新建数={len(胜)}：{结果}"
    胜方 = 胜[0]
    败方 = [r for r in 结果 if not r["新建快照"]][0]
    assert 败方["败方空手"] is True

    # 败方拿到的号与胜方同屏对拍一致（不是另开一张）
    for r in 结果:
        assert r["合并键号"] == 胜方["合并键号"]
        assert r["快照号"] == 胜方["快照号"]
        assert r["根层号"] == 胜方["根层号"]

    v = sqlite3.connect(dbp)
    v.row_factory = sqlite3.Row
    try:
        assert v.execute("SELECT COUNT(*) FROM 合并键 WHERE 请求键='SNAP-K1' AND 态='已成'").fetchone()[0] == 1
        assert v.execute("SELECT COUNT(*) FROM 快照簿").fetchone()[0] == 1
        assert v.execute("SELECT COUNT(*) FROM cow层叠").fetchone()[0] == 1
        assert v.execute(
            "SELECT COUNT(*) FROM 合并流水 WHERE 请求键='SNAP-K1' AND 事件='首打落根'"
        ).fetchone()[0] == 1
        证 = 并键.核同键(v, "SNAP-K1", "卷甲")
        assert 证["恒一"] is True, 证["违例"]
    finally:
        v.close()


# ---------------------------------------------------------------------------
# 3. 异键新开允许新根层；邻键禁串
# ---------------------------------------------------------------------------
def test_异键新开另根层且邻键不串():
    c, _ = _新库()
    try:
        k1 = 并键.打键快照(c, "卷甲", "SNAP-K1")
        k2 = 并键.打键快照(c, "卷甲", "SNAP-K2")
        assert k2["动作"] == "首打落根"
        assert k2["合并键号"] != k1["合并键号"]
        assert k2["快照号"] != k1["快照号"], "异键不得复用快照号"
        assert k2["根层号"] != k1["根层号"], "异键新开必须允许新根层号"

        assert assert_同键根层恒一(c, "SNAP-K1")["根层号"] == k1["根层号"]
        assert assert_同键根层恒一(c, "SNAP-K2")["根层号"] == k2["根层号"]

        核 = 并键.合并汇根核(c)
        assert 核["核对位"] == "通过", 核["违例"]

        # 按键直查不得串
        r1 = c.execute("SELECT * FROM 合并键 WHERE 请求键='SNAP-K1'").fetchone()
        r2 = c.execute("SELECT * FROM 合并键 WHERE 请求键='SNAP-K2'").fetchone()
        assert r1["快照号"] == k1["快照号"] and r2["快照号"] == k2["快照号"]
        assert r1["根层号"] != r2["根层号"]
    finally:
        c.close()


def test_邻键夹具载入后两键各恒一不串():
    c, _ = _新库()
    try:
        info = 并键.加载夹具(c, 夹具目录 / "snap_merge_邻键.json")
        assert info["核"]["核对位"] == "通过", info["核"]["违例"]
        k1 = assert_同键根层恒一(c, "SNAP-K1")
        k2 = assert_同键根层恒一(c, "SNAP-K2")
        assert k1["快照号"] != k2["快照号"] and k1["根层号"] != k2["根层号"]
        # 按 SNAP-K1 过滤的流水不得混入 SNAP-K2 的号
        rows = 并键.列流水(c, "SNAP-K1")
        assert rows and all(r["请求键"] == "SNAP-K1" for r in rows)
        assert not any(r["快照号"] == "快-bb22222203" for r in rows)
    finally:
        c.close()


# ---------------------------------------------------------------------------
# 4. 命中夹具：重放必须吐夹具首打同号
# ---------------------------------------------------------------------------
def test_hit夹具重放吐同号():
    c, _ = _新库()
    try:
        info = 并键.加载夹具(c, 夹具目录 / "snap_merge_hit.json")
        assert info["核"]["核对位"] == "通过", info["核"]["违例"]
        fx = json.loads((夹具目录 / "snap_merge_hit.json").read_text(encoding="utf-8"))
        收 = fx["合并键"][0]

        r = 并键.打键快照(c, "卷甲", "SNAP-K1")
        assert r["动作"] == "重放命中"
        assert r["合并键号"] == 收["合并键号"]
        assert r["快照号"] == 收["快照号"]
        assert r["根层号"] == 收["根层号"]
        assert_同键根层恒一(c)
    finally:
        c.close()


# ---------------------------------------------------------------------------
# 5. 半截合并键收敛函数单独绿：层已落 → 认领，禁第二快照
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("夹具名", ["snap_merge_torn.json", "snap_merge_半写.json"])
def test_半截合并键收敛函数单独绿(夹具名):
    c, _ = _新库()
    try:
        并键.加载夹具(c, 夹具目录 / 夹具名)
        半 = c.execute("SELECT * FROM 合并键 WHERE 请求键='SNAP-K1'").fetchone()
        assert 半["态"] == "半写"
        assert 半["快照号"] and 半["根层号"]

        快前 = c.execute("SELECT COUNT(*) FROM 快照簿").fetchone()[0]
        层前 = c.execute("SELECT COUNT(*) FROM cow层叠").fetchone()[0]

        # 单独调用收敛函数（拉起收口）
        收 = 并键.收敛半截合并键(c, "SNAP-K1")
        assert 收["半写数"] == 1
        assert 收["收敛数"] == 1
        assert 收["明细"][0]["收敛"] == "认领已成"

        成 = c.execute("SELECT * FROM 合并键 WHERE 请求键='SNAP-K1'").fetchone()
        assert 成["态"] == "已成" and 成["成时"]
        # 收敛不得新增任何快照/根层
        assert c.execute("SELECT COUNT(*) FROM 快照簿").fetchone()[0] == 快前
        assert c.execute("SELECT COUNT(*) FROM cow层叠").fetchone()[0] == 层前

        证 = assert_同键根层恒一(c)
        assert 证["快照号"] == 半["快照号"] and 证["根层号"] == 半["根层号"]

        # 收敛后再放：与被认领的半截层同号
        r = 并键.打键快照(c, "卷甲", "SNAP-K1")
        assert r["动作"] == "重放命中"
        assert r["快照号"] == 半["快照号"] and r["根层号"] == 半["根层号"]
        assert c.execute("SELECT COUNT(*) FROM 快照簿").fetchone()[0] == 快前
    finally:
        c.close()


def test_拉起收敛全量收口幂等():
    c, _ = _新库()
    try:
        并键.加载夹具(c, 夹具目录 / "snap_merge_torn.json")
        一 = 并键.拉起收敛(c)
        assert 一["收敛数"] == 1
        二 = 并键.拉起收敛(c)  # 再拉一次无半写
        assert 二["半写数"] == 0 and 二["收敛数"] == 0
    finally:
        c.close()


# ---------------------------------------------------------------------------
# 6. 交错夹具：所有流水同号
# ---------------------------------------------------------------------------
def test_交错夹具首打重放对撞全程同号():
    c, _ = _新库()
    try:
        info = 并键.加载夹具(c, 夹具目录 / "snap_merge_交错.json")
        assert info["核"]["核对位"] == "通过", info["核"]["违例"]
        证 = assert_同键根层恒一(c)
        rows = 并键.列流水(c, "SNAP-K1")
        物化号 = {(r["快照号"], r["根层号"]) for r in rows if r["快照号"]}
        assert 物化号 == {(证["快照号"], 证["根层号"])}, 物化号
        事件 = {r["事件"] for r in rows}
        assert {"首打落根", "对撞败方空手", "重放命中"} <= 事件
    finally:
        c.close()


# ---------------------------------------------------------------------------
# 7. HTTP 路由：并键打快照、合并键表、流水过滤/下载、影卷核同改、禁手填
# ---------------------------------------------------------------------------
def test_路由_合并打快照_重放同号_合并键表(client):
    r1 = client.post("/合并打快照", json={"卷号": "卷甲", "请求键": "SNAP-K1"})
    assert r1.status_code == 200, r1.text
    j1 = r1.json()
    assert j1["请求键"] == "SNAP-K1"
    assert 并键号正则.match(j1["合并键号"])
    assert j1["快照号"] and j1["根层号"]

    r2 = client.post("/合并打快照", json={"卷号": "卷甲", "请求键": "SNAP-K1"})
    assert r2.status_code == 200, r2.text
    j2 = r2.json()
    assert (j2["合并键号"], j2["快照号"], j2["根层号"]) == (
        j1["合并键号"], j1["快照号"], j1["根层号"]
    )

    mk = client.get("/合并键", params={"请求键": "SNAP-K1"}).json()
    assert len(mk) == 1 and mk[0]["态"] == "已成"
    assert mk[0]["合并键号"] == j1["合并键号"]

    簿 = client.get("/快照簿").json()
    层 = client.get("/cow层叠").json()
    assert len(簿) == 1 and len(层) == 1
    assert 簿[0]["快照号"] == j1["快照号"] and 层[0]["层号"] == j1["根层号"]


def test_路由_演示快照兼容请求键且旧无键路径不变(client):
    r = client.post("/演示快照", json={"卷号": "卷甲", "请求键": "SNAP-K1"})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["合并键号"].startswith("并键-")
    r2 = client.post("/演示快照", json={"卷号": "卷甲", "请求键": "SNAP-K1"})
    assert r2.json()["快照号"] == j["快照号"]

    # 不带请求键：主链老路照常返回 快照号/层号，不产生合并键
    old = client.post("/演示快照", json={"卷号": "卷甲"})
    assert old.status_code == 200, old.text
    assert old.json()["快照号"] and old.json()["层号"]
    assert "合并键号" not in old.json()
    assert len(client.get("/合并键").json()) == 1


def test_合并键号禁止手填_客户端塞号被忽略(client):
    r = client.post(
        "/合并打快照",
        json={"卷号": "卷甲", "请求键": "SNAP-K1", "合并键号": "并键-手填0000"},
    )
    assert r.status_code == 200, r.text
    服务号 = r.json()["合并键号"]
    assert 并键号正则.match(服务号), 服务号
    assert 服务号 != "并键-手填0000"


def test_流水按SNAPK1过滤且CSV样张可下载(client):
    client.post("/合并打快照", json={"卷号": "卷甲", "请求键": "SNAP-K1"})
    client.post("/合并打快照", json={"卷号": "卷甲", "请求键": "SNAP-K1"})
    client.post("/合并打快照", json={"卷号": "卷甲", "请求键": "SNAP-K2"})

    rows = client.get("/合并流水", params={"请求键": "SNAP-K1"}).json()
    assert rows, "SNAP-K1 流水为空"
    assert all(r["请求键"] == "SNAP-K1" for r in rows)
    assert any(r["事件"] == "首打落根" for r in rows)
    assert any(r["事件"] == "重放命中" for r in rows)
    assert not any(r["请求键"] == "SNAP-K2" for r in rows)

    d = client.get("/合并流水下载", params={"请求键": "SNAP-K1"})
    assert d.status_code == 200
    assert "text/csv" in d.headers["content-type"]
    assert "attachment" in d.headers["content-disposition"]
    text = d.content.decode("utf-8-sig")
    assert "流水号" in text and "请求键" in text and "事件" in text
    assert "SNAP-K1" in text
    assert "SNAP-K2" not in text, "过滤样张不得夹带邻键"
    assert "首打落根" in text


def test_影卷核同改_合并核对位通过且空桩实装(client):
    r = client.post("/合并打快照", json={"卷号": "卷甲", "请求键": "SNAP-K1"})
    assert r.status_code == 200, r.text
    快 = r.json()["快照号"]
    # 主链影卷核的既有通过条件：至少一个克隆或封印回滚点
    cl = client.post("/自快照克隆", json={"快照号": 快})
    assert cl.status_code == 200, cl.text
    seal = client.post("/封印回滚点", json={"卷号": "卷甲", "目标快照": 快})
    assert seal.status_code == 200, seal.text

    核 = client.get("/影卷核").json()
    assert 核["核对位"] == "通过", 核
    # 并键汇根核证同改：该键仍恒一（封印只改快照态，不动收条/根层）
    assert 核["合并核对位"] == "通过", 核.get("合并违例")
    assert 核["合并键数"] >= 1
    桩 = [r for r in client.get("/空桩").json() if r["名"] == "快照幂等键"]
    assert 桩 and 桩[0]["态"] == "实装"


def test_合并夹具路由载入hit(client):
    r = client.post("/合并夹具", json={"夹具": "snap_merge_hit"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["核"]["核对位"] == "通过", body["核"]["违例"]
    重放 = client.post("/合并打快照", json={"卷号": "卷甲", "请求键": "SNAP-K1"})
    assert 重放.status_code == 200
    assert 重放.json()["动作"] == "重放命中"


# ---------------------------------------------------------------------------
# 直接运行自检（不依赖 pytest）
# ---------------------------------------------------------------------------
def 同键汇根恒一自检() -> int:
    print("=" * 72)
    print("自检：test_同键汇根恒一 · 同键汇根恒一")
    print("=" * 72)
    d = Path(tempfile.mkdtemp(prefix="并键自检_"))
    c = _开库(d)
    try:
        首 = 并键.打键快照(c, "卷甲", "SNAP-K1")
        重 = 并键.打键快照(c, "卷甲", "SNAP-K1")
        证 = assert_同键根层恒一(c)
        print(f"[首打] 合并键={首['合并键号']} 快照={首['快照号']} 根层={首['根层号']}")
        print(f"[重放] 合并键={重['合并键号']} 快照={重['快照号']} 根层={重['根层号']} 动作={重['动作']}")
        assert (首["合并键号"], 首["快照号"], 首["根层号"]) == (重["合并键号"], 重["快照号"], 重["根层号"])
        print(f"[核证] 请求键={证['请求键']} 合并键有无={证['合并键有无']} 快照数={证['快照数']} 根层号={证['根层号']}")

        k2 = 并键.打键快照(c, "卷甲", "SNAP-K2")
        print(f"[异键] SNAP-K2 快照={k2['快照号']} 根层={k2['根层号']}（与 K1 不同：{k2['根层号'] != 证['根层号']}）")
    finally:
        c.close()

    d2 = Path(tempfile.mkdtemp(prefix="并键torn自检_"))
    c2 = _开库(d2)
    try:
        info = 并键.加载夹具(c2, 夹具目录 / "snap_merge_torn.json")
        收 = 并键.收敛半截合并键(c2, "SNAP-K1")
        证2 = assert_同键根层恒一(c2)
        print(f"[半截收敛] {收['明细']}")
        print(f"[torn核证] 恒一={证2['恒一']} 快照数={证2['快照数']} 根层号={证2['根层号']}")
        assert 收["收敛数"] == 1 and 证2["恒一"]
    finally:
        c2.close()
    print("绿：assert_同键根层恒一 全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(同键汇根恒一自检())
