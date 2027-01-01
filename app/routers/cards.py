"""
app/routers/cards.py - 卡片搜尋與卡號查詢的 API 路由
=====================================================
負責所有與卡片查詢有關的操作：
- GET  /api/cards/status                  : 卡庫能不能用、資料日期、更新是否失敗
- POST /api/cards/update                  : 重新檢查卡庫更新
- GET  /api/cards/search                  : 在本機卡庫中搜尋卡片
- POST /api/cards/deck                    : 讀取 .ydk 牌組檔裡的卡片和張數
- GET  /api/cards/{passcode}/card-numbers : 向 Konami 官網查詢指定卡片的所有版本卡號

透過 FastAPI 的 Request.app.state 取得 card_db（CardDatabaseService 實例），
不直接接觸底層的 SQLite 連線或全域變數，也不反向引用 server 模組。
"""
from fastapi import APIRouter, Body, HTTPException, Request

from app.services.card_db import CardDatabaseService
from app.services.konami_scraper import KonamiError
from app.services.konami_scraper_service import KonamiScraperService
from app.services.ydk import read_deck

router = APIRouter(prefix="/api", tags=["cards"])

# 初始化 Konami 爬蟲服務
_konami = KonamiScraperService()


def _get_ready_db(request: Request) -> CardDatabaseService:
    """取得卡庫；還不能用時回傳 503，不要讓使用者以為是查無此卡。"""
    card_db = request.app.state.card_db
    if not card_db.is_ready():
        raise HTTPException(status_code=503, detail="卡片資料庫還沒下載完成，請稍候再試")
    return card_db


@router.get("/cards/status")
async def get_card_db_status(request: Request):
    """回傳卡庫狀態，欄位見 CardDatabaseService.status。"""
    return request.app.state.card_db.status()


@router.post("/cards/update")
async def update_card_db(request: Request):
    """在背景重新檢查卡庫更新，並回傳目前狀態。"""
    request.app.state.card_db.start_update()
    return request.app.state.card_db.status()


@router.get("/cards/search")
async def search_cards(q: str, request: Request):
    """
    在本機卡庫中搜尋卡片。支援模糊搜尋（LIKE %關鍵字%），回傳最多 50 筆結果。

    Args:
        q: 搜尋關鍵字
    """
    return _get_ready_db(request).search(q) if q else []


@router.post("/cards/deck")
async def read_deck_file(request: Request, content: str = Body(embed=True)):
    """讀取 .ydk 的內容，回傳格式見 read_deck。只讀取，不會加入購物車。"""
    try:
        return read_deck(content, _get_ready_db(request))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# 不用 async：查詢 Konami 要等好幾秒，放到執行緒才不會卡住其他請求
@router.get("/cards/{passcode}/card-numbers")
def get_card_numbers(passcode: int, request: Request):
    """
    查詢指定卡片的所有版本卡號，回傳格式見 KonamiScraperService.get_card_numbers。

    例如：89631139 → {"cid": "4007", "card_numbers": [{"card_number": "...", ...}], ...}
    """
    card_db = _get_ready_db(request)
    card = card_db.get_card(passcode)
    if not card:
        raise HTTPException(status_code=404, detail="卡庫裡沒有這張卡")
    try:
        return _konami.get_card_numbers(card, card_db)
    except KonamiError as e:
        raise HTTPException(status_code=502, detail=str(e))
