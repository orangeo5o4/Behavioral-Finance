# -*- coding: utf-8 -*-
"""FastAPI 入口：回测 + 前瞻四块 + 挂载前端。

启动：cd 竞赛 ; python -m uvicorn forced_flow_system.app.main:app --reload
然后浏览器打开 http://127.0.0.1:8000/
"""
from __future__ import annotations
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import ServiceConfig, INDEX_REGISTRY
from .datastore import DataStore
from .schemas import (BacktestRequest, BacktestResponse,
                      ForecastRebalanceRequest, ForecastRebalanceResponse,
                      ForecastLockupRequest, ForecastLockupResponse,
                      ForecastCalendarRequest, ForecastCalendarResponse,
                      ForecastAvoidRequest, ForecastAvoidResponse)
from .backtest_service import run_backtest
from .forecast_service import (forecast_rebalance, forecast_lockup,
                               forecast_calendar, forecast_avoid)

scfg = ServiceConfig()

app = FastAPI(title="被动交易策略：回测 + 前瞻预测系统", version="1.0")


@app.get("/api/health")
def health():
    return {"status": "ok", "data_root": scfg.data_root,
            "using_fallback": Path(scfg.data_root).resolve().name == "roe_factor"}


@app.get("/api/status")
def status():
    ds = DataStore(scfg.data_root)
    return {"data_root": scfg.data_root,
            "using_fallback": Path(scfg.data_root).resolve().name == "roe_factor",
            "last_trading_date": ds.last_trading_date().strftime("%Y-%m-%d"),
            "indexes": [{"key": k, "label": v["label"], "alias": v["alias"]}
                        for k, v in INDEX_REGISTRY.items()]}


@app.get("/api/indexes")
def list_indexes():
    return [{"key": k, "label": v["label"], "alias": v["alias"]}
            for k, v in INDEX_REGISTRY.items()]


@app.post("/api/backtest", response_model=BacktestResponse)
def api_backtest(req: BacktestRequest):
    try:
        return run_backtest(req, scfg)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"回测失败：{e}")


@app.post("/api/forecast/rebalance", response_model=ForecastRebalanceResponse)
def api_forecast_rebalance(req: ForecastRebalanceRequest):
    try:
        return forecast_rebalance(req, scfg)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"前瞻失败：{e}")


@app.post("/api/forecast/lockup", response_model=ForecastLockupResponse)
def api_forecast_lockup(req: ForecastLockupRequest):
    try:
        return forecast_lockup(req, scfg)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"前瞻失败：{e}")


@app.post("/api/forecast/calendar", response_model=ForecastCalendarResponse)
def api_forecast_calendar(req: ForecastCalendarRequest):
    try:
        return forecast_calendar(req, scfg)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"前瞻失败：{e}")


@app.post("/api/forecast/avoid", response_model=ForecastAvoidResponse)
def api_forecast_avoid(req: ForecastAvoidRequest):
    try:
        return forecast_avoid(req, scfg)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"前瞻失败：{e}")


# 挂载前端（web/ 目录由阶段 4 创建；不存在时跳过挂载，API 仍可用）
_web_dir = Path(__file__).resolve().parent.parent / "web"
if _web_dir.is_dir():
    app.mount("/", StaticFiles(directory=str(_web_dir), html=True), name="web")
