"""
app/routers/tasks.py - 爬蟲執行與結果讀取的 API 路由
======================================================
負責啟動完整的採購流程（爬蟲→清洗→計算），以及讀取計算結果：
- POST /api/projects/{project_name}/run     : 在背景依序執行三個步驟
- GET  /api/projects/{project_name}/run     : 查詢進度
- DELETE /api/projects/{project_name}/run   : 取消執行
- GET  /api/projects/{project_name}/results : 讀取 plan.json 計算結果

已改為直接 import Service 類別，不再使用 subprocess。
"""
import logging
import os

from fastapi import APIRouter, HTTPException

from app.config import RUTEN_BASE_URL, ruten_store_url
from app.services import run_service, storage

# 設定日誌
logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["tasks"])


@router.post("/projects/{project_name}/run", status_code=202)
async def start_run(project_name: str):
    """
    在背景依序執行爬蟲、清洗和計算，馬上回傳目前進度。

    專案已經在執行時不會重複執行；別的專案正在執行時回傳 409。
    """
    if not os.path.exists(storage.get_project_dir(project_name)):
        raise HTTPException(status_code=404, detail="找不到此專案")
    try:
        return run_service.start(project_name).to_dict()
    except run_service.AnotherRunningError as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.get("/projects/{project_name}/run")
async def get_run(project_name: str):
    """
    查詢執行進度：{ "status", "step", "done", "total", "error", "throttled" }

    throttled 是露天要求放慢，正在等待。
    status 是 running、completed、failed、cancelled，或 idle（這次開啟程式後沒有執行過）。
    """
    run = run_service.get(project_name)
    return run.to_dict() if run else {"status": "idle"}


@router.delete("/projects/{project_name}/run")
async def cancel_run(project_name: str):
    """取消執行，上一次的結果會保留。沒有在執行就只回傳目前狀態。"""
    run = await run_service.cancel(project_name)
    return run.to_dict() if run else {"status": "idle"}


@router.get("/projects/{project_name}/results")
async def get_results(project_name: str):
    """
    讀取計算完成的最佳採購方案（plan.json），並將資料格式轉換為前端期望的結構。

    plan.json 原始格式（calculator_service 輸出）：
        { "sellers": { "賣家ID": { "items": [...], "items_subtotal": N } },
          "missing_cards": [{ "card_name_zh", "required", "missing", "out_of_stock", "below_min_purchase", "has_listing", "unclear_listings", "not_choice_listings", "unknown_choice_listings" }],
          "summary": { "total_items_cost", "total_shipping_cost", "grand_total", "sellers_count" } }

    轉換後回傳給前端的格式：
        { "total_cost": N, "total_item_cost": N, "total_shipping_cost": N,
          "plan": [{ "seller": "ID", "store_name", "store_url", "subtotal": N, "shipping_cost": N,
                     "items": [{ "name", "url", "card_name_zh", "price", "buy_count", "card_number" }] }],
          "missing_cards": 同 plan.json（missing = out_of_stock 庫存不足 + below_min_purchase 未達最低消費的張數）。
              search_failed 代表是露天查詢失敗，不一定真的缺貨,
          "problems": 這次計算時沒查到的資料，逐項說明,
          "calculated_at": 算出這份結果的時間（ISO 8601）,
          "last_run_error": 之後又執行過但失敗時的原因，代表這是上一次的結果 }

    若結果檔案不存在（尚未執行爬蟲/計算），回傳 404。
    """
    try:
        raw = storage.get_plan(project_name)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))

    # --- 格式轉換：將後端結構轉為前端 ResultsPage.jsx 期望的格式 ---
    summary = raw.get("summary", {})
    sellers = raw.get("sellers", {})

    # 讀取購物車，取得有效運費（cart_settings 覆蓋 > global_settings > 60）
    try:
        cart_data = storage.get_cart(project_name)
        cart_s = cart_data.get("cart_settings", {})
        global_s = cart_data.get("global_settings", {})
        default_shipping = (
            cart_s.get("shipping_cost")
            if cart_s.get("shipping_cost") is not None
            else global_s.get("default_shipping_cost", 60)
        )
    except Exception:
        default_shipping = 60

    # 組裝賣家陣列（前端的 plan[]）
    plan = []
    for seller_id, seller_data in sellers.items():
        # 轉換每個商品的欄位名稱
        items = []
        for item in seller_data.get("items", []):
            # 選項商品的 ID 是 "{商品 ID}_{選項 ID}"，網址只需要商品 ID
            product_id = str(item.get("product_id") or "").split("_")[0]
            items.append({
                "name": item.get("product_name", ""),
                # 用 product_id 組合露天商品頁面網址
                "url": (
                    f"{RUTEN_BASE_URL}/item/show?{product_id}"
                    if product_id
                    else ""
                ),
                "card_name_zh": item.get("search_card_name", ""),
                "price": item.get("price", 0),
                "buy_count": item.get("buy_qty", 0),
                "card_number": "",  # plan.json 目前不含卡號資訊
                "image_url": item.get("image_url", ""),
                "warnings": item.get("warnings", ""),
            })

        # 舊版 plan.json 沒有賣家運費，退回取第一個商品的 shipping_cost
        seller_shipping = seller_data["shipping_cost"] if "shipping_cost" in seller_data else (
            seller_data["items"][0].get("shipping_cost", default_shipping)
            if seller_data.get("items")
            else default_shipping
        )

        plan.append({
            "seller": seller_id,
            "store_name": seller_data.get("store_name", ""),
            "store_url": ruten_store_url(seller_data.get("seller_account", "")),
            "subtotal": seller_data.get("items_subtotal", 0),
            "shipping_cost": seller_shipping,
            "shipping_method": seller_data.get("shipping_method", ""),
            "shipping_estimated": seller_data.get("shipping_estimated", False),
            "items": items,
        })

    run = run_service.get(project_name)
    return {
        "total_cost": summary.get("grand_total", 0),
        "total_item_cost": summary.get("total_items_cost", 0),
        "total_shipping_cost": summary.get("total_shipping_cost", 0),
        "plan": plan,
        "missing_cards": raw.get("missing_cards", []),
        "problems": raw.get("problems", []),
        "calculated_at": storage.get_plan_time(project_name),
        "last_run_error": run.error if run and run.status == run_service.FAILED else None,
    }
