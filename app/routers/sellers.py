"""
app/routers/sellers.py - 查詢露天賣家
======================================
- GET /api/sellers/lookup?q= : 用賣場連結、商品連結或賣家帳號查賣家 ID 和店名
"""
from fastapi import APIRouter, HTTPException

from app.services import ruten_seller

router = APIRouter(prefix="/api", tags=["sellers"])


# 不用 async：查詢露天要等，放到執行緒才不會卡住其他請求
@router.get("/sellers/lookup")
def lookup_seller(q: str):
    """回傳 {"seller_id", "store_name"}。只輸入數字時當作賣家 ID，查不到店名。"""
    try:
        return ruten_seller.lookup(q)
    except ruten_seller.SellerNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ruten_seller.RutenUnavailableError as e:
        raise HTTPException(status_code=502, detail=str(e))
