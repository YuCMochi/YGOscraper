"""
app/routers/listings.py - 待確認的商品與重新計算
==================================================
- GET  /api/projects/{project_name}/listings    : 無法判斷、確認過和排除掉的商品
- POST /api/projects/{project_name}/recalculate : 用上次爬到的商品重新計算

使用者的決定存在購物車的 cart_settings，重新計算前要先存購物車。
"""
import os

from fastapi import APIRouter, HTTPException

from app.config import ruten_item_url
from app.services import run_service, storage
from app.services.cleaner_service import can_confirm
from app.services.version_matcher import UNCLEAR

router = APIRouter(prefix="/api", tags=["listings"])


@router.get("/projects/{project_name}/listings")
def get_listings(project_name: str):
    """
    列出需要使用者決定的商品，便宜的排前面。

    decision 是 "confirmed"、"excluded"，或空字串（無法判斷，還沒決定）。
    can_confirm 是 False 代表看過商品也不能加入計算，原因在 reason。
    """
    listings = [
        {
            "product_id": row["product_id"],
            "name": row["product_name"],
            "url": ruten_item_url(row["product_id"]),
            "image_url": row["image_url"],
            "card_name_zh": row["search_card_name"],
            "seller": row["seller_id"],
            "price": int(float(row["price"])),
            "stock_qty": int(row["stock_qty"]),
            "reason": row["reason"],
            "warnings": row["warnings"],
            "decision": row.get("decision", ""),  # 舊的檔案沒有這個欄位
            "can_confirm": can_confirm(row),
        }
        for row in storage.get_judged_listings(project_name)
        if row.get("decision") or (row["verdict"] == UNCLEAR and int(row["stock_qty"]) > 0)
    ]
    return sorted(listings, key=lambda listing: listing["price"])


@router.post("/projects/{project_name}/recalculate", status_code=202)
async def recalculate(project_name: str):
    """
    用上次爬到的商品，依照目前的購物車重新計算。進度和取消與執行爬蟲相同（/run）。
    """
    if not os.path.exists(storage.get_project_dir(project_name)):
        raise HTTPException(status_code=404, detail="找不到此專案")
    try:
        return run_service.start(project_name, recalculate=True).to_dict()
    except run_service.AnotherRunningError as e:
        raise HTTPException(status_code=409, detail=str(e))
