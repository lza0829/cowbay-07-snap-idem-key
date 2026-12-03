from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel

from app.db import 连接, 预置目录
from app.modules import 影卷栈, 快照幂等键

api = APIRouter()


def 行(r):
    return dict(r) if r is not None else None


@api.get("/健康")
def 健康():
    return {"ok": True, "服务": "影卷"}


@api.get("/总览")
def 总览():
    c = 连接()
    try:
        return 影卷栈.总览(c)
    finally:
        c.close()


@api.get("/空桩")
def 空桩列表():
    c = 连接()
    rows = [行(r) for r in c.execute("SELECT * FROM 空桩 ORDER BY 名").fetchall()]
    c.close()
    return rows


@api.get("/卷册")
def 列卷():
    c = 连接()
    rows = [行(r) for r in c.execute("SELECT * FROM 卷册 ORDER BY 入册时, 卷号").fetchall()]
    c.close()
    return rows


@api.get("/快照簿")
def 列快照():
    c = 连接()
    rows = [行(r) for r in c.execute("SELECT * FROM 快照簿 ORDER BY 打时 DESC").fetchall()]
    c.close()
    return rows


@api.get("/cow层叠")
def 列层():
    c = 连接()
    rows = [行(r) for r in c.execute("SELECT * FROM cow层叠 ORDER BY 序").fetchall()]
    c.close()
    return rows


@api.get("/克隆册")
def 列克隆():
    c = 连接()
    rows = [行(r) for r in c.execute("SELECT * FROM 克隆册 ORDER BY 启时 DESC").fetchall()]
    c.close()
    return rows


@api.get("/回滚点")
def 列回滚():
    c = 连接()
    rows = [行(r) for r in c.execute("SELECT * FROM 回滚点 ORDER BY 落时 DESC").fetchall()]
    c.close()
    return rows


@api.get("/删账")
def 列删账():
    c = 连接()
    rows = [行(r) for r in c.execute("SELECT * FROM 删账 ORDER BY 记时 DESC").fetchall()]
    c.close()
    return rows


@api.get("/影卷核")
def 核():
    c = 连接()
    try:
        return 影卷栈.影卷核(c)
    finally:
        c.close()


@api.post("/演示清台")
def 清台():
    c = 连接()
    try:
        return 影卷栈.演示清台(c)
    finally:
        c.close()


class 快照体(BaseModel):
    卷号: str = "卷甲"
    # 带请求键（如 SNAP-K1）即走「并键汇根」幂等路径；不带则保持主链演示打快照
    请求键: str | None = None


@api.post("/演示快照")
def 打快照(body: 快照体):
    c = 连接()
    try:
        if body.请求键 and body.请求键.strip():
            return 快照幂等键.打键快照(c, body.卷号, body.请求键.strip())
        return 影卷栈.演示快照(c, body.卷号)
    except 影卷栈.影卷异常 as e:
        raise HTTPException(400, str(e)) from e
    finally:
        c.close()


class 并键体(BaseModel):
    卷号: str = "卷甲"
    请求键: str


@api.post("/合并打快照")
def 合并打快照(body: 并键体):
    """带请求键的幂等打快照：同键恒一，重放回吐首打同号。"""
    c = 连接()
    try:
        return 快照幂等键.打键快照(c, body.卷号, body.请求键)
    except 影卷栈.影卷异常 as e:
        raise HTTPException(400, str(e)) from e
    finally:
        c.close()


@api.get("/合并键")
def 合并键列表(请求键: str | None = None):
    c = 连接()
    try:
        if 请求键:
            rows = c.execute(
                "SELECT * FROM 合并键 WHERE 请求键=? ORDER BY 建时 ASC, 合并键号 ASC",
                (请求键,),
            ).fetchall()
        else:
            rows = c.execute("SELECT * FROM 合并键 ORDER BY 建时 ASC").fetchall()
        return [行(r) for r in rows]
    finally:
        c.close()


@api.get("/合并流水")
def 合并流水列表(请求键: str = "SNAP-K1", 上限: int = 500):
    """合并流水，默认按种子请求键 SNAP-K1 过滤。"""
    c = 连接()
    try:
        rows = 快照幂等键.列流水(c, 请求键 or None, 上限)
        return [行(r) for r in rows]
    finally:
        c.close()


@api.get("/合并流水下载")
def 合并流水下载(请求键: str = "SNAP-K1"):
    """按请求键过滤的流水 CSV 样张下载（带 BOM，Excel 可直接打开）。"""
    c = 连接()
    try:
        rows = 快照幂等键.列流水(c, 请求键, 10000)
        csv_text = 快照幂等键.流水CSV(rows)
        文件名 = f"合并流水_{请求键}.csv"
        return Response(
            content=csv_text.encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(文件名)}"},
        )
    finally:
        c.close()


@api.get("/合并核")
def 合并核():
    """并键汇根全量核证：每键恒一、邻键不串；违例即红。"""
    c = 连接()
    try:
        return 快照幂等键.合并汇根核(c)
    finally:
        c.close()


class 夹具体(BaseModel):
    夹具: str = "snap_merge_hit"


@api.post("/合并夹具")
def 合并夹具载入(body: 夹具体):
    """载入 snap_merge_*.json 夹具（hit/torn/半写/二根/交错/邻键）。"""
    名 = body.夹具
    p = Path(名)
    if not p.is_absolute() and not p.exists():
        基 = Path(预置目录)
        p = 基 / (名 if 名.endswith(".json") else f"{名}.json")
    c = 连接()
    try:
        return 快照幂等键.加载夹具(c, p)
    except FileNotFoundError as e:
        raise HTTPException(404, f"夹具不存在：{p}") from e
    finally:
        c.close()


class 克隆体(BaseModel):
    快照号: str


@api.post("/自快照克隆")
def 克隆(body: 克隆体):
    c = 连接()
    try:
        return 影卷栈.自快照克隆(c, body.快照号)
    except 影卷栈.影卷异常 as e:
        raise HTTPException(400, str(e)) from e
    finally:
        c.close()


class 删体(BaseModel):
    快照号: str


@api.post("/强删快照")
def 强删(body: 删体):
    c = 连接()
    try:
        return 影卷栈.强删快照(c, body.快照号)
    except 影卷栈.影卷异常 as e:
        raise HTTPException(400, str(e)) from e
    finally:
        c.close()


class 回滚体(BaseModel):
    卷号: str
    目标快照: str


@api.post("/封印回滚点")
def 封印(body: 回滚体):
    c = 连接()
    try:
        return 影卷栈.封印回滚点(c, body.卷号, body.目标快照)
    except 影卷栈.影卷异常 as e:
        raise HTTPException(400, str(e)) from e
    finally:
        c.close()
