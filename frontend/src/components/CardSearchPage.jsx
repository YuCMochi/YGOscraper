import React, { useEffect, useState, useRef, useCallback } from 'react';
import { useParams, Link } from 'react-router-dom';
import { ArrowLeft, Search, Loader2, ShoppingCart, Check, Database, FileUp } from 'lucide-react';
import api from '../lib/api';
import ApiErrorBanner from './ApiErrorBanner';

// 從共用的 cardTypes.js 引入所有卡片常數與 helper 函數
import {
    TYPE_MONSTER, TYPE_SPELL, TYPE_TRAP,
    ID_TYLER, ID_DECOY, ARTWORK_OFFSET, MAX_CARD_ID,
    getTypeString, getStatString,
} from '../constants/cardTypes';


/** 將後端回傳的卡片轉換為這一頁使用的格式。只有匯入的牌組有 amount（張數） */
const toResult = (card) => ({
    id: card.passcode,
    cid: card.cid,
    is_alt_art: card.is_alt_art,
    tw_name: card.name,
    jp_name: null,
    type: card.type,
    atk: card.atk,
    def: card.def,
    level: card.level,
    race: card.race,
    attribute: card.attribute,
    desc: card.desc,
    image_url: card.image_url,
    amount: card.amount,
});

// 匯入牌組時，每張卡預設只帶入最新的幾個卡號。有些卡有幾十個卡號，全部搜尋露天會要求放慢
const DECK_NUMBER_LIMIT = 3;

/** 只留前面幾個不同的卡號（Konami 把新的排前面），同卡號的各種罕貴度都保留 */
const keepNewest = (cardNumbers) => {
    const kept = [...new Set(cardNumbers.map((n) => n.card_number))].slice(0, DECK_NUMBER_LIMIT);
    return cardNumbers.filter((n) => kept.includes(n.card_number));
};

// ============================================================
// 主元件
// ============================================================
const CardSearchPage = () => {
    const { projectId } = useParams();

    // 資料庫狀態
    const [dbStatus, setDbStatus] = useState(null); // GET /api/cards/status 的回傳內容
    const [dbStatusError, setDbStatusError] = useState(null);

    // 搜尋狀態
    const [searchQuery, setSearchQuery] = useState('');
    const [searchResults, setSearchResults] = useState([]);
    const [searching, setSearching] = useState(false);
    const [searchError, setSearchError] = useState(null);

    // 匯入的牌組：{ name, unknown, unreadable }，卡片放在 searchResults
    const [deck, setDeck] = useState(null);
    const [allNumbers, setAllNumbers] = useState(false);
    const [addingAll, setAddingAll] = useState(false);
    const [deckStopped, setDeckStopped] = useState(false); // 查不到卡號而中途停下
    const isMounted = useRef(true);
    useEffect(() => {
        isMounted.current = true;
        return () => { isMounted.current = false; };
    }, []);

    // 加入購物車狀態（追蹤哪些卡正在處理 / 已加入）
    const [addingCards, setAddingCards] = useState({}); // { passcode: 'loading' | 'done' | 'error' }
    const [cardNotices, setCardNotices] = useState({}); // { passcode: 查不到卡號時的說明 }

    // ============================================================
    // 卡庫狀態：更新期間每秒查一次，完成後停止
    // ============================================================
    const dbReady = dbStatus?.ready ?? false;
    const dbUpdating = dbStatus?.updating ?? false;

    const refreshDbStatus = useCallback(async (request) => {
        try {
            const response = await request;
            setDbStatus(response.data);
            setDbStatusError(null);
        } catch (err) {
            setDbStatusError(err);
        }
    }, []);

    useEffect(() => {
        refreshDbStatus(api.get('/cards/status'));
    }, [refreshDbStatus]);

    useEffect(() => {
        if (!dbUpdating) return;
        const timer = setInterval(() => refreshDbStatus(api.get('/cards/status')), 1000);
        return () => clearInterval(timer);
    }, [dbUpdating, refreshDbStatus]);

    const dbDate = dbStatus?.data_date
        ? new Date(dbStatus.data_date).toLocaleDateString('zh-TW')
        : null;

    // ============================================================
    // 搜尋邏輯
    // ============================================================
    const handleSearch = useCallback(async () => {
        if (!searchQuery.trim() || !dbReady) return;
        setSearching(true);
        setSearchError(null);
        setDeck(null);

        try {
            const query = searchQuery.trim();
            // 後端將返回 [{passcode, name, cid, type, atk, def, level, race, attribute, desc, image_url}]
            const response = await api.get(`/cards/search?q=${encodeURIComponent(query)}`);

            const mappedResults = (response.data || []).map(toResult);

            // 精確匹配排在前面
            mappedResults.sort((a, b) => {
                const aExact = a.tw_name === query;
                const bExact = b.tw_name === query;
                if (aExact && !bExact) return -1;
                if (!aExact && bExact) return 1;
                return 0;
            });

            setSearchResults(mappedResults);
        } catch (err) {
            console.error('搜尋失敗:', err);
            setSearchError(err);
            setSearchResults([]);
        } finally {
            setSearching(false);
        }
    }, [searchQuery, dbReady]);

    // ============================================================
    // 加入購物車：兩階段設計（並行爬取 + 序列寫入）
    // ============================================================
    // Stage 1: 按下按鈕 → 開始爬 CID 卡號（可並行）
    // Stage 2: 爬完後排入 queue → 依序 GET cart → push → POST（互斥鎖）
    //
    // 這樣避免 race condition：多張卡同時 GET → 各自 push → POST 時互相覆蓋

    const writeQueue = useRef([]);       // 等待寫入的卡片資料佇列
    const isWriting = useRef(false);     // 互斥鎖：是否有人正在寫入購物車

    /**
     * 建構卡片的 cart item 物件
     */
    const buildCartItem = (card, cardNumbers) => ({
        card_name_zh: card.tw_name,
        passcode: card.id,
        cid: card.cid,
        cid_guessed: card.cid_guessed,
        type: card.type,
        atk: card.atk,
        def: card.def,
        level: card.level,
        race: card.race,
        attribute: card.attribute,
        image_url: card.image_url,
        target_card_numbers: cardNumbers,
        required_amount: card.amount ?? 1,
    });

    /**
     * 判斷兩筆購物車項目是不是同一張卡。
     * 優先比對 passcode；手動新增或舊資料沒有 passcode 時改比對卡名。
     */
    const isSameCard = (a, b) => (
        a.passcode && b.passcode
            ? String(a.passcode) === String(b.passcode)
            : a.card_name_zh === b.card_name_zh
    );

    /**
     * Stage 2: 從 queue 取出卡片，依序寫入購物車
     * 使用互斥鎖確保同一時間只有一個寫入操作
     */
    const processWriteQueue = async () => {
        if (isWriting.current) return;  // 已經有人在處理了
        isWriting.current = true;

        while (writeQueue.current.length > 0) {
            const { card, cartItem } = writeQueue.current.shift();
            try {
                // 每次都重新 GET 最新的購物車（序列化，不會衝突）
                const cartRes = await api.get(`/projects/${projectId}/cart`);
                const cartData = cartRes.data;

                if (!cartData.global_settings) {
                    cartData.global_settings = {
                        default_shipping_cost: 60,
                        min_purchase_limit: 0,
                        global_exclude_keywords: [],
                        global_exclude_seller: [],
                    };
                }

                // 購物車已有同一張卡時只增加數量，保留使用者調整過的目標卡號
                const existing = cartData.shopping_cart.find(item => isSameCard(item, cartItem));
                if (existing) {
                    existing.required_amount = (existing.required_amount || 0) + cartItem.required_amount;
                    // 上次爬卡號失敗時會留下空清單，這次有拿到就補上
                    if (!existing.target_card_numbers?.length) {
                        const { cid, cid_guessed, target_card_numbers } = cartItem;
                        Object.assign(existing, { cid, cid_guessed, target_card_numbers });
                    }
                } else {
                    cartData.shopping_cart.push(cartItem);
                }
                await api.post(`/projects/${projectId}/cart`, cartData);

                setAddingCards(prev => ({ ...prev, [card.id]: 'done' }));
            } catch (err) {
                console.error(`寫入購物車失敗（${card.tw_name}）:`, err);
                setAddingCards(prev => ({ ...prev, [card.id]: 'error' }));
            }
        }

        isWriting.current = false;
    };

    /**
     * Stage 1: 按下按鈕 → 爬取 CID 卡號 → 排入寫入佇列
     *
     * 查不到卡號時仍會加入，讓使用者手動輸入；requireNumbers 則不加入並回傳 false。
     */
    const handleAddToCart = async (card, requireNumbers = false) => {
        setAddingCards(prev => ({ ...prev, [card.id]: 'loading' }));

        // Stage 1: 爬取卡號（並行，不阻塞其他卡片的爬取）
        let cardNumbers = [];
        let cid = card.cid;
        let cidGuessed = false;
        let notice = null;
        try {
            const { data } = await api.get(`/cards/${card.id}/card-numbers`);
            cardNumbers = card.amount && !allNumbers ? keepNewest(data.card_numbers) : data.card_numbers;
            cid = data.cid;
            cidGuessed = data.cid_guessed;
            if (!cid) {
                notice = 'Konami 官網查不到這張卡，請到購物車手動輸入卡號。';
            } else if (cardNumbers.length === 0) {
                notice = 'Konami 官網還沒有這張卡的卡號，請到購物車手動輸入。';
            } else if (data.cached_at) {
                const date = new Date(data.cached_at).toLocaleDateString('zh-TW');
                notice = `Konami 官網目前無法查詢，使用 ${date} 存下的卡號。`;
            }
            if (cidGuessed && cardNumbers.length > 0) {
                notice = `${notice ?? ''}這張新卡的卡號是用效果文字比對出來的，可能配到別張卡，請到購物車確認。`;
            }
        } catch (err) {
            console.error(`查詢卡號失敗（${card.tw_name}）:`, err);
            const reason = err.response?.data?.detail || '連不上本機伺服器';
            if (requireNumbers) {
                setAddingCards(prev => ({ ...prev, [card.id]: 'error' }));
                setCardNotices(prev => ({
                    ...prev,
                    [card.id]: `查不到卡號（${reason}），還沒加入購物車。要自己輸入卡號的話，請按這張卡的「加入購物車」。`,
                }));
                return false;
            }
            notice = `查不到卡號（${reason}），請到購物車手動輸入。`;
        }
        setCardNotices(prev => ({ ...prev, [card.id]: notice }));

        // 匯入牌組途中離開這一頁，使用者可能正在編輯購物車，就不寫入
        if (card.amount && !isMounted.current) return false;

        // Stage 2: 排入寫入佇列
        const cartItem = buildCartItem({ ...card, cid, cid_guessed: cidGuessed }, cardNumbers);
        writeQueue.current.push({ card, cartItem });
        processWriteQueue();  // 嘗試啟動佇列處理（若已在處理中則由互斥鎖跳過）
        return true;
    };

    // ============================================================
    // 匯入 .ydk 牌組
    // ============================================================
    const handleDeckFile = async (e) => {
        const file = e.target.files[0];
        e.target.value = ''; // 同一個檔案才能再選一次
        if (!file) return;
        setSearchError(null);
        try {
            const { data } = await api.post('/cards/deck', { content: await file.text() });
            setSearchQuery('');
            setSearchResults(data.cards.map(toResult));
            setAddingCards({});
            setCardNotices({});
            setDeckStopped(false);
            setDeck({ name: file.name, unknown: data.unknown, unreadable: data.unreadable });
        } catch (err) {
            setSearchError(err);
        }
    };

    // 一張一張加入，離開這一頁就停止，才不會改到使用者正在編輯的購物車。
    // 查不到卡號多半是 Konami 連不上，後面的也會失敗，所以停下來讓使用者稍後再繼續
    const handleAddDeck = async () => {
        setAddingAll(true);
        setDeckStopped(false);
        for (const card of searchResults) {
            if (!isMounted.current) return;
            const state = addingCards[card.id];
            if (state === 'done' || state === 'loading') continue;
            if (!await handleAddToCart(card, true)) {
                setDeckStopped(true);
                break;
            }
        }
        setAddingAll(false);
    };
    // 還有卡片在加入時不能換牌組，否則新牌組裡的同一張卡會被當成已加入
    const canImport = dbReady && !addingAll && !Object.values(addingCards).includes('loading');
    const addedCount = searchResults.filter((card) => addingCards[card.id] === 'done').length;

    // ============================================================
    // 卡圖 URL
    // ============================================================
    const getImageUrl = (card) => {
        return card.image_url || null;
    };

    // ============================================================
    // 渲染
    // ============================================================
    return (
        <div className="max-w-6xl mx-auto space-y-6">
            {/* 頂部導覽列 */}
            <div className="flex items-center gap-4">
                <Link
                    to={`/project/${projectId}`}
                    className="p-2 hover:bg-slate-700 rounded-full transition-colors text-text-muted hover:text-white"
                >
                    <ArrowLeft size={24} />
                </Link>
                <div className="flex-1">
                    <h1 className="text-2xl font-bold">卡片搜尋</h1>
                    <p className="text-text-muted text-sm">專案：{projectId}</p>
                </div>
                <div className="flex items-center gap-2 text-sm">
                    <Database size={16} className={dbReady ? 'text-success' : 'text-text-muted'} />
                    <span className={dbReady ? 'text-success' : 'text-text-muted'}>
                        {dbDate ? `卡庫日期 ${dbDate}` : '卡庫尚未下載'}
                        {dbUpdating && '（檢查更新中）'}
                    </span>
                </div>
            </div>

            {/* 卡庫更新失敗提示 */}
            {dbStatus?.error && !dbUpdating && (
                <div className="bg-danger/10 border border-danger/30 rounded-lg p-4 text-danger flex items-center justify-between gap-4">
                    <span>
                        {dbStatus.error}。
                        {dbReady ? `目前使用 ${dbDate} 的卡庫，可能查不到最新的卡。` : '卡庫還不能使用，請確認網路後重試。'}
                    </span>
                    <button
                        onClick={() => refreshDbStatus(api.post('/cards/update'))}
                        className="flex-shrink-0 underline hover:text-white"
                    >
                        重試
                    </button>
                </div>
            )}
            <ApiErrorBanner error={dbStatusError} onDismiss={() => setDbStatusError(null)} />

            {/* 搜尋 API 錯誤提示 */}
            <ApiErrorBanner error={searchError} onDismiss={() => setSearchError(null)} />

            {/* 搜尋列 */}
            <div className="flex gap-3">
                <div className="flex-1 relative">
                    <Search size={18} className="absolute left-4 top-1/2 -translate-y-1/2 text-text-muted" />
                    <input
                        type="text"
                        value={searchQuery}
                        onChange={(e) => setSearchQuery(e.target.value)}
                        onKeyDown={(e) => e.key === 'Enter' && handleSearch()}
                        placeholder="輸入中文卡名搜尋（例如：青眼白龍）"
                        disabled={!dbReady || addingAll}
                        className="w-full bg-surface border border-slate-700 rounded-xl pl-12 pr-4 py-3 focus:outline-none focus:border-primary text-white placeholder-text-muted transition-colors disabled:opacity-50 text-lg"
                        autoFocus
                    />
                </div>
                <button
                    onClick={handleSearch}
                    disabled={!dbReady || addingAll || searching || !searchQuery.trim()}
                    className="bg-primary hover:bg-primary-hover text-white px-8 py-3 rounded-xl font-bold transition-all disabled:opacity-50 flex items-center gap-2 shadow-lg shadow-blue-500/20"
                >
                    {searching ? <Loader2 className="animate-spin" size={20} /> : <Search size={20} />}
                    搜尋
                </button>
                <label className={`px-4 py-3 rounded-xl border border-slate-600 flex items-center gap-2 whitespace-nowrap ${canImport ? 'cursor-pointer hover:bg-slate-700' : 'opacity-50'}`}>
                    <FileUp size={20} />
                    匯入牌組（.ydk）
                    <input type="file" accept=".ydk" className="hidden" disabled={!canImport} onChange={handleDeckFile} />
                </label>
            </div>

            {/* 匯入的牌組 */}
            {deck && (
                <div className="bg-surface border border-slate-600 rounded-xl p-4 space-y-2">
                    <div className="flex items-center justify-between gap-4">
                        <span className="min-w-0 break-words">
                            {deck.name}：{searchResults.length} 種卡，共 {searchResults.reduce((sum, card) => sum + card.amount, 0)} 張（含額外和副牌組）
                        </span>
                        <button
                            onClick={handleAddDeck}
                            disabled={addingAll || addedCount === searchResults.length}
                            className="flex-shrink-0 bg-primary hover:bg-primary-hover text-white px-4 py-2 rounded-lg font-bold disabled:opacity-50 flex items-center gap-2"
                        >
                            {addingAll && <Loader2 className="animate-spin" size={16} />}
                            {addingAll || addedCount === searchResults.length
                                ? `已加入 ${addedCount} / ${searchResults.length}`
                                : addedCount > 0 ? `加入其餘 ${searchResults.length - addedCount} 種` : '全部加入購物車'}
                        </button>
                    </div>
                    <label className="flex items-center gap-2 text-sm text-text-muted">
                        <input type="checkbox" checked={allNumbers} disabled={addingAll} onChange={(e) => setAllNumbers(e.target.checked)} />
                        帶入每張卡的全部卡號（搜尋會久很多）。不勾選時只帶入最新的 {DECK_NUMBER_LIMIT} 個，可能錯過更便宜的舊版本
                    </label>
                    {addingAll && (
                        <p className="text-sm text-text-muted">正在逐張查詢卡號，每張要幾秒。完成前請留在這一頁，離開就會停止。</p>
                    )}
                    {deckStopped && (
                        <p className="text-sm text-amber-400">有一張卡查不到卡號，先停在這裡。已加入的不受影響，請稍後再按一次上面的按鈕繼續。</p>
                    )}
                    {deck.unreadable.length > 0 && (
                        <p className="text-sm text-amber-400 break-words">
                            檔案裡有 {deck.unreadable.length} 行看不懂，沒有匯入：{deck.unreadable.slice(0, 5).join('、')}{deck.unreadable.length > 5 && '……'}
                        </p>
                    )}
                    {deck.unknown.length > 0 && (
                        <p className="text-sm text-amber-400">
                            卡庫裡沒有這些卡，沒有匯入，需要的話請自己加入：{deck.unknown.join('、')}
                        </p>
                    )}
                </div>
            )}

            {/* 搜尋結果計數 */}
            {!deck && searchResults.length > 0 && (
                <div className="text-text-muted text-sm">
                    共找到 <span className="text-white font-bold">{searchResults.length}</span> 張卡片
                </div>
            )}

            {/* 載入中骨架畫面 */}
            {!dbReady && dbUpdating && (
                <div className="flex flex-col items-center justify-center py-20 gap-4">
                    <Loader2 className="animate-spin text-primary" size={48} />
                    <p className="text-text-muted text-lg">正在下載卡庫...</p>
                    <p className="text-text-muted text-sm">只有第一次需要等待，之後會存在這台電腦</p>
                </div>
            )}

            {/* 搜尋結果列表 */}
            {dbReady && searchResults.length === 0 && !searching && searchQuery && (
                <div className="text-center py-16 text-text-muted">
                    <Search size={48} className="mx-auto mb-4 opacity-30" />
                    <p className="text-lg">找不到符合「{searchQuery}」的卡片</p>
                    <p className="text-sm mt-2">請嘗試其他關鍵字</p>
                </div>
            )}

            {dbReady && searchResults.length === 0 && !searchQuery && !deck && (
                <div className="text-center py-16 text-text-muted">
                    <Search size={48} className="mx-auto mb-4 opacity-30" />
                    <p className="text-lg">輸入卡片名稱開始搜尋</p>
                    <p className="text-sm mt-2">支援模糊搜尋，例如輸入「青眼」可以找到所有青眼系列卡片</p>
                </div>
            )}

            <div className="space-y-3">
                {searchResults.map((card, idx) => {
                    const imgUrl = getImageUrl(card);
                    const addState = addingCards[card.id];
                    const typeStr = getTypeString(card.type);
                    const statStr = getStatString(card);

                    return (
                        <div
                            key={`${card.id}-${idx}`}
                            className="bg-surface border border-slate-700 rounded-xl p-4 hover:border-slate-500 transition-all group flex gap-4"
                        >
                            {/* 卡圖 */}
                            <div className="w-20 h-28 flex-shrink-0 rounded-lg overflow-hidden bg-slate-800">
                                {imgUrl ? (
                                    <img
                                        src={imgUrl}
                                        alt={card.tw_name}
                                        className="w-full h-full object-cover"
                                        onError={(e) => { e.target.style.display = 'none'; }}
                                        loading="lazy"
                                    />
                                ) : (
                                    <div className="w-full h-full flex items-center justify-center text-text-muted text-xs">
                                        無圖
                                    </div>
                                )}
                            </div>

                            {/* 卡片資訊 */}
                            <div className="flex-1 min-w-0">
                                <div className="flex items-start justify-between gap-2">
                                    <div className="min-w-0">
                                        <h3 className="font-bold text-lg text-white truncate">{card.tw_name}{card.amount && ` × ${card.amount}`}</h3>
                                        {card.jp_name && (
                                            <p className="text-text-muted text-sm truncate">{card.jp_name}</p>
                                        )}
                                    </div>
                                    {/* 加入購物車按鈕 */}
                                    <button
                                        onClick={() => handleAddToCart(card)}
                                        disabled={addingAll || addState === 'loading' || addState === 'done'}
                                        className={`flex-shrink-0 flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-bold transition-all disabled:cursor-not-allowed ${addState === 'done'
                                            ? 'bg-success/20 text-success border border-success/30'
                                            : addState === 'loading'
                                                ? 'bg-slate-700 text-text-muted'
                                                : 'bg-primary/10 text-primary hover:bg-primary hover:text-white border border-primary/30 hover:border-primary'
                                            }`}
                                    >
                                        {addState === 'loading' ? (
                                            <><Loader2 className="animate-spin" size={16} /> 爬取卡號中...</>
                                        ) : addState === 'done' ? (
                                            <><Check size={16} /> 已加入</>
                                        ) : (
                                            <><ShoppingCart size={16} /> 加入購物車</>
                                        )}
                                    </button>
                                </div>

                                {/* 類型標籤 */}
                                <div className="flex items-center gap-2 mt-2 flex-wrap">
                                    <span className={`text-xs px-2 py-0.5 rounded font-medium ${card.type & TYPE_MONSTER ? 'bg-amber-500/20 text-amber-400' :
                                        card.type & TYPE_SPELL ? 'bg-emerald-500/20 text-emerald-400' :
                                            card.type & TYPE_TRAP ? 'bg-pink-500/20 text-pink-400' :
                                                'bg-slate-500/20 text-slate-400'
                                        }`}>
                                        {typeStr}
                                    </span>
                                    {statStr && (
                                        <span className="text-xs text-text-muted">{statStr}</span>
                                    )}
                                    {card.is_alt_art && (
                                        <span className="text-xs px-2 py-0.5 rounded font-medium bg-primary/20 text-primary">異圖版</span>
                                    )}
                                    {card.cid && (
                                        <span className="text-xs text-text-muted font-mono">CID: {card.cid}</span>
                                    )}
                                </div>
                                {cardNotices[card.id] && (
                                    <p className="text-sm text-amber-400 mt-2">{cardNotices[card.id]}</p>
                                )}
                            </div>
                        </div>
                    );
                })}
            </div>
        </div>
    );
};

export default CardSearchPage;
