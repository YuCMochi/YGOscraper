import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useParams, Link, useNavigate } from 'react-router-dom';
import api from '../lib/api';
import { loadCart, onCartUpdate, saveCart as writeCart } from '../lib/cart';
import { ArrowLeft, Save, Play, Trash2, Plus, Search, Loader2, ShoppingCart, BarChart3 } from 'lucide-react';
import ApiErrorBanner from './ApiErrorBanner';
import SellerBlockList from './SellerBlockList';
import ShippingMethodPicker from './ShippingMethodPicker';
import { attrNames, raceNames } from '../constants/cardTypes';
import { getRarityInfo, getRarityStyle } from '../constants/rarityTypes';

const RUN_STEPS = {
    search: '正在搜尋露天（1/4）',
    details: '正在查詢庫存與運費（2/4）',
    filter: '正在確認是不是目標卡片（3/4）',
    solve: '正在計算最便宜的組合（4/4）',
};

// 超過這麼多個卡號就提醒。20 種卡、每種 3 個卡號約需要 1 到 5 分鐘，露天沒有要求放慢
const MANY_NUMBERS = 60;

/**
 * 把目標卡號整理成畫面上的標籤。同卡號同罕貴度列了兩次，代表它有原圖和異圖兩種圖案，
 * 合成一個標籤並讓使用者選圖案。indexes 是在 target_card_numbers 裡的位置。
 */
const groupTargets = (targets) => {
    const groups = new Map();
    targets.forEach((target, index) => {
        // 舊資料的卡號是純字串，沒有罕貴度
        const info = typeof target === 'string' ? { card_number: target } : target;
        const key = `${info.card_number}/${info.rarity_id ?? ''}`;
        if (groups.has(key)) groups.get(key).indexes.push(index);
        else groups.set(key, { ...info, isManual: typeof target === 'string', indexes: [index] });
    });
    return [...groups.values()];
};

const ProjectDetail = () => {
    const { projectId } = useParams();
    const navigate = useNavigate();
    const [cart, setCart] = useState({ shopping_cart: [], global_settings: {}, cart_settings: {} });
    const [loading, setLoading] = useState(true);
    const [saving, setSaving] = useState(false);
    const [running, setRunning] = useState(false);
    const [progress, setProgress] = useState(null);
    const [error, setError] = useState(null);
    const [saveSuccess, setSaveSuccess] = useState(false);
    const [hasResults, setHasResults] = useState(false);
    const [shippingStr, setShippingStr] = useState('');
    const [minPurchaseStr, setMinPurchaseStr] = useState('');
    const [loadError, setLoadError] = useState(null);
    const [saveError, setSaveError] = useState(null);

    // 改了就自動儲存。savedCart 是已經存好的那一份，和 cart 不同就代表還有沒存的修改
    const savedCart = useRef(null);
    const latestCart = useRef(null);

    // 正在輸入卡號的是第幾張卡（和卡名編輯分開，兩個輸入框才不會互相搶走焦點而關閉）
    const [numberInputIndex, setNumberInputIndex] = useState(null);

    // 專案設定 tag 輸入暫存
    const [kwInput, setKwInput] = useState('');

    // 取得購物車資料
    useEffect(() => {
        const fetchCart = async () => {
            try {
                const data = await loadCart(projectId);
                savedCart.current = data;
                latestCart.current = data;
                setCart(data);

                // 專案設定的數值欄位：null = 繼承全域（顯示空值 + placeholder）
                const cs = data.cart_settings || {};
                setShippingStr(cs.shipping_cost != null ? String(cs.shipping_cost) : '');
                setMinPurchaseStr(cs.min_purchase != null ? String(cs.min_purchase) : '');
            } catch (error) {
                setLoadError(error);
            } finally {
                setLoading(false);
            }
        };
        fetchCart();
        api.get(`/projects/${projectId}/results`)
            .then(() => setHasResults(true))
            .catch(() => setHasResults(false));
        // 離開頁面後再回來，執行中的專案要接著顯示進度
        api.get(`/projects/${projectId}/run`)
            .then(({ data }) => setRunning(data.status === 'running'))
            .catch(() => { /* 查不到就當作沒有在執行 */ });
    }, [projectId]);

    // 執行中每秒查一次進度，完成後跳到結果頁
    useEffect(() => {
        if (!running) return;
        let timer;
        let active = true;
        const poll = async () => {
            try {
                const { data } = await api.get(`/projects/${projectId}/run`);
                if (!active) return;
                if (data.status === 'running') {
                    setProgress(data);
                    timer = setTimeout(poll, 1000);
                    return;
                }
                if (data.status === 'completed') navigate(`/project/${projectId}/results`);
                if (data.status === 'failed') setError(data.error || '執行失敗');
                if (data.status === 'idle') setError('程式重新啟動過，請再執行一次。');
            } catch (err) {
                if (!active) return;
                setError(err);
            }
            setRunning(false);
            setProgress(null);
        };
        poll();
        return () => {
            active = false;
            clearTimeout(timer);
        };
    }, [running, projectId, navigate]);

    // 存下目前的購物車。失敗的說明會留到下次存成功
    const saveCart = useCallback(async () => {
        try {
            savedCart.current = await writeCart(projectId, () => latestCart.current);
            setSaveError(null);
        } catch (err) {
            console.error('儲存失敗:', err);
            setSaveError(err);
            throw err;
        }
    }, [projectId]);

    // 停止修改半秒後自動儲存
    useEffect(() => {
        if (!savedCart.current || cart === savedCart.current) return;
        latestCart.current = cart;
        const timer = setTimeout(() => saveCart().catch(() => {}), 500);
        return () => clearTimeout(timer);
    }, [cart, saveCart]);

    // 從搜尋頁加入的卡片可能在回到這一頁之後才寫入，要加進正在編輯的購物車。
    // 離開頁面時，還沒存的修改馬上存，存完才停止接收
    useEffect(() => {
        const stop = onCartUpdate((id, change) => {
            if (id !== projectId || !latestCart.current) return;
            latestCart.current = change(latestCart.current);
            setCart(change);
        });
        return () => {
            const isSaved = latestCart.current === savedCart.current;
            (isSaved ? Promise.resolve() : saveCart()).catch(() => {}).finally(stop);
        };
    }, [projectId, saveCart]);

    // 儲存購物車
    const handleSave = async () => {
        setSaving(true);
        try {
            await saveCart();
            setSaveSuccess(true);
            setTimeout(() => setSaveSuccess(false), 2000);
        } catch {
            // 說明由 saveError 顯示
        } finally {
            setSaving(false);
        }
    };

    // 執行爬蟲流程
    const handleRun = async () => {
        setSaving(true);
        setError(null);
        try {
            // 先儲存。失敗的說明由 saveError 顯示
            if (!await saveCart().then(() => true, () => false)) return;
            // 在背景執行，進度由上面的 effect 查詢
            await api.post(`/projects/${projectId}/run`);
            setRunning(true);
        } catch (err) {
            console.error('執行失敗:', err);
            setError(err);
        } finally {
            setSaving(false);
        }
    };

    // 取消執行。畫面由查詢進度的 effect 更新
    const handleCancel = () => {
        api.delete(`/projects/${projectId}/run`).catch(setError);
    };

    // 更新購物車項目
    const updateItem = (index, field, value) => {
        const newCart = [...cart.shopping_cart];
        newCart[index][field] = value;
        setCart({ ...cart, shopping_cart: newCart });
    };

    // 移除購物車項目
    const removeItem = (index) => {
        const newCart = cart.shopping_cart.filter((_, i) => i !== index);
        setCart({ ...cart, shopping_cart: newCart });
    };

    // 手動新增項目
    const addItem = () => {
        setCart({
            ...cart,
            shopping_cart: [
                ...cart.shopping_cart,
                { card_name_zh: "新卡片", target_card_numbers: [], required_amount: 1 }
            ]
        });
    };

    // 新增卡號
    const addCardId = (index, id) => {
        if (!id) return;
        const number = id.toUpperCase();
        const newCart = [...cart.shopping_cart];
        if (!newCart[index].target_card_numbers.includes(number)) {
            newCart[index].target_card_numbers.push(number);
        }
        setCart({ ...cart, shopping_cart: newCart });
    };

    // 移除卡號
    const removeCardId = (itemIndex, group) => updateItem(
        itemIndex,
        'target_card_numbers',
        cart.shopping_cart[itemIndex].target_card_numbers.filter((_, i) => !group.indexes.includes(i)),
    );

    // 指定原圖或異圖，空字串代表都可以
    const setArt = (itemIndex, group, art) => updateItem(
        itemIndex,
        'target_card_numbers',
        cart.shopping_cart[itemIndex].target_card_numbers.map(
            (target, i) => (group.indexes.includes(i) ? { ...target, art } : target)
        ),
    );

    // Konami 編號配到別張卡：清掉編號和查到的卡號，讓使用者自己輸入
    const clearWrongCid = (itemIndex) => {
        const newCart = [...cart.shopping_cart];
        newCart[itemIndex] = {
            ...newCart[itemIndex], cid: null, cid_guessed: false, target_card_numbers: [],
        };
        setCart({ ...cart, shopping_cart: newCart });
        setNumberInputIndex(itemIndex);
    };

    if (loading) return <div className="p-8 text-center text-text-muted">正在載入專案...</div>;
    // 讀不到時不能顯示成空的購物車，否則一儲存就會蓋掉原本的內容
    if (loadError) return <ApiErrorBanner error={loadError} />;

    // 同卡號的不同罕貴度只搜尋一次
    const numberCount = new Set(cart.shopping_cart.flatMap(
        (item) => item.target_card_numbers.map((n) => (typeof n === 'string' ? n : n.card_number))
    )).size;

    return (
        <div className="space-y-6 max-w-5xl mx-auto">
            {/* API 錯誤提示 */}
            <ApiErrorBanner error={error} onDismiss={() => setError(null)} />
            <ApiErrorBanner error={saveError} onDismiss={() => setSaveError(null)} />

            {/* 儲存成功提示 */}
            {saveSuccess && (
                <div className="flex items-center gap-2 p-3 rounded-xl border bg-emerald-900/30 border-emerald-500/40 text-emerald-200 text-sm">
                    ✓ 購物車已儲存
                </div>
            )}

            {running && (
                <div className="flex items-center gap-3 p-3 rounded-xl border bg-surface border-slate-600 text-sm" role="status">
                    <Loader2 className="animate-spin text-primary" size={18} />
                    <span className="flex-1">
                        {RUN_STEPS[progress?.step] ?? '正在開始'}
                        {progress?.total > 0 && `：${progress.done} / ${progress.total}`}
                        {progress?.throttled && '（露天要求放慢，等待中）'}
                    </span>
                    <button onClick={handleCancel} className="px-3 py-1 rounded border border-slate-600 hover:bg-slate-700">
                        取消執行
                    </button>
                </div>
            )}

            {/* 頂部導覽列 */}
            <div className="flex items-center justify-between">
                <div className="flex items-center gap-4">
                    <Link to="/" className="p-2 hover:bg-slate-700 rounded-full transition-colors text-text-muted hover:text-white">
                        <ArrowLeft size={24} />
                    </Link>
                    <div>
                        <h1 className="text-2xl font-bold">{projectId}</h1>
                        <p className="text-text-muted text-sm">共 {cart.shopping_cart.length} 種目標卡片，要搜尋 {numberCount} 個卡號</p>
                        {numberCount > MANY_NUMBERS && (
                            <p className="text-amber-400 text-sm">卡號很多，會搜尋很久，露天也可能要求等幾分鐘。可以先刪掉不需要的卡號</p>
                        )}
                    </div>
                </div>
                <div className="flex gap-3">
                    <button
                        onClick={handleSave}
                        disabled={saving || running}
                        className="flex items-center gap-2 px-4 py-2 bg-surface border border-slate-600 rounded hover:bg-slate-700 transition-colors"
                    >
                        {saving ? <Loader2 className="animate-spin" size={18} /> : <Save size={18} />}
                        儲存
                    </button>
                    <button
                        onClick={handleRun}
                        disabled={saving || running}
                        className="flex items-center gap-2 px-4 py-2 bg-primary hover:bg-primary-hover text-white rounded font-bold shadow-lg shadow-blue-500/20 transition-all"
                    >
                        {running ? <Loader2 className="animate-spin" size={18} /> : <Play size={18} />}
                        執行爬蟲
                    </button>
                    <button
                        onClick={() => navigate(`/project/${projectId}/results`)}
                        disabled={!hasResults}
                        className={`flex items-center gap-2 px-4 py-2 rounded font-medium transition-all ${
                            hasResults
                                ? 'bg-emerald-600 hover:bg-emerald-500 text-white shadow-lg shadow-emerald-500/20'
                                : 'bg-slate-700 text-slate-500 cursor-not-allowed'
                        }`}
                        title={hasResults ? '查看計算結果' : '尚未執行過爬蟲'}
                    >
                        <BarChart3 size={18} />
                        查看結果
                    </button>
                </div>
            </div>

            {/* 主要內容 */}
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
                {/* 左欄：購物車 */}
                <div className="lg:col-span-2 space-y-4">
                    <div className="flex justify-between items-center mb-2">
                        <h2 className="text-xl font-semibold">購物車</h2>
                        <div className="flex gap-2">
                            <button
                                onClick={() => navigate(`/project/${projectId}/search`)}
                                className="text-sm flex items-center gap-1 text-accent hover:underline bg-accent/10 px-3 py-1 rounded"
                            >
                                <Search size={16} /> 搜尋卡片／匯入牌組
                            </button>
                            <button onClick={addItem} className="text-sm flex items-center gap-1 text-primary hover:underline bg-primary/10 px-3 py-1 rounded">
                                <Plus size={16} /> 手動新增
                            </button>
                        </div>
                    </div>

                    {cart.shopping_cart.map((item, idx) => {
                        const imgUrl = item.image_url || (item.passcode ? `https://raw.githubusercontent.com/salix5/query-data/gh-pages/pics/${item.passcode}.jpg` : null);

                        // 計算屬性字串
                        let statStr = '';
                        if (item.type && (item.type & 0x1)) { // MONSTER
                            const level = item.level ? item.level & 0xff : '?';
                            statStr = `★${level}`;
                            if (item.attribute) statStr += ` / ${attrNames[item.attribute] || '？'}`;
                            if (item.race) statStr += ` / ${raceNames[item.race] || '？族'}`;
                            // 舊資料可能沒有 atk/def，先不強制顯示
                        }

                        // 判斷是否為編輯模式
                        const isEditing = item.ui_inputVisible;

                        return (
                            <div key={idx} className="bg-surface border border-slate-700 rounded-xl p-4 hover:border-slate-500 transition-all group flex gap-4">
                                {/* 卡圖 */}
                                <div className="w-20 h-28 flex-shrink-0 rounded-lg overflow-hidden bg-slate-800">
                                    {imgUrl ? (
                                        <img
                                            src={imgUrl}
                                            alt={item.card_name_zh}
                                            className="w-full h-full object-cover"
                                            onError={(e) => { e.target.style.display = 'none'; }}
                                        />
                                    ) : (
                                        <div className="w-full h-full flex flex-col items-center justify-center text-slate-500 text-xs text-center p-1">
                                            <div className="text-[10px] break-all">{item.passcode || '無圖'}</div>
                                        </div>
                                    )}
                                </div>

                                {/* 卡片資訊 */}
                                <div className="flex-1 min-w-0 flex flex-col justify-between">
                                    {/* 上半部：標題與操作列 */}
                                    <div className="flex justify-between items-start mb-2">
                                        <div className="flex-1 min-w-0 pr-4">
                                            {isEditing ? (
                                                <input
                                                    type="text"
                                                    value={item.card_name_zh}
                                                    onChange={(e) => updateItem(idx, 'card_name_zh', e.target.value)}
                                                    className="w-full max-w-xs bg-slate-900 border border-primary/50 text-white px-2 py-1 rounded focus:outline-none focus:border-primary font-bold text-lg mb-1"
                                                    onBlur={() => updateItem(idx, 'ui_inputVisible', false)}
                                                    autoFocus
                                                />
                                            ) : (
                                                <h3
                                                    className="font-bold text-lg text-white truncate cursor-pointer hover:text-primary transition-colors inline-block"
                                                    onClick={() => updateItem(idx, 'ui_inputVisible', true)}
                                                    title="點擊編輯卡名"
                                                >
                                                    {item.card_name_zh}
                                                </h3>
                                            )}

                                            <div className="flex items-center gap-2 mt-1 flex-wrap">
                                                {item.type && (
                                                    <span className={`text-xs px-2 py-0.5 rounded font-medium ${item.type & 0x1 ? 'bg-amber-500/20 text-amber-400' :
                                                        item.type & 0x2 ? 'bg-emerald-500/20 text-emerald-400' :
                                                            item.type & 0x4 ? 'bg-pink-500/20 text-pink-400' :
                                                                'bg-slate-500/20 text-slate-400'
                                                        }`}>
                                                        {item.type & 0x1 ? '怪獸' : item.type & 0x2 ? '魔法' : item.type & 0x4 ? '陷阱' : '卡片'}
                                                    </span>
                                                )}
                                                {statStr && <span className="text-xs text-text-muted">{statStr}</span>}
                                                {item.cid && <span className="text-xs text-text-muted font-mono bg-slate-800 px-1.5 py-0.5 rounded">CID:{item.cid}</span>}
                                            </div>
                                        </div>

                                        <div className="flex items-center gap-3 flex-shrink-0">
                                            <div className="flex items-center bg-slate-900 border border-slate-700 rounded-lg overflow-hidden h-9">
                                                <button
                                                    className="px-3 text-text-muted hover:text-white hover:bg-slate-800 transition-colors h-full"
                                                    onClick={() => updateItem(idx, 'required_amount', Math.max(1, item.required_amount - 1))}
                                                >-</button>
                                                <span className="w-8 text-center font-bold text-sm text-white">{item.required_amount}</span>
                                                <button
                                                    className="px-3 text-text-muted hover:text-white hover:bg-slate-800 transition-colors h-full"
                                                    onClick={() => updateItem(idx, 'required_amount', item.required_amount + 1)}
                                                >+</button>
                                            </div>
                                            <button onClick={() => removeItem(idx)} className="text-slate-500 hover:text-danger p-2 transition-colors rounded hover:bg-danger/10">
                                                <Trash2 size={18} />
                                            </button>
                                        </div>
                                    </div>

                                    {/* 下半部：目標卡號與稀有度標籤 */}
                                    <div className="mt-auto pt-2">
                                        {item.cid_guessed && (
                                            <p className="text-sm text-amber-400 mb-2">
                                                這張新卡的卡號是用效果文字比對出來的，可能配到別張卡。請
                                                <a
                                                    href={`https://www.db.yugioh-card.com/yugiohdb/card_search.action?ope=2&cid=${item.cid}&request_locale=ja`}
                                                    target="_blank" rel="noopener noreferrer" className="underline mx-1"
                                                >看 Konami 官網的這張卡</a>
                                                確認。
                                                <button onClick={() => updateItem(idx, 'cid_guessed', false)} className="underline mx-1">沒有錯</button>
                                                <button onClick={() => clearWrongCid(idx)} className="underline mx-1">不對，我自己輸入卡號</button>
                                            </p>
                                        )}
                                        <div className="flex flex-wrap gap-1.5 items-center">
                                            <span className="text-xs text-text-muted font-medium mr-1">目標版本:</span>
                                            {item.target_card_numbers.length === 0 ? (
                                                <span className="text-xs text-danger/80 bg-danger/10 px-2 py-0.5 rounded italic">未指定卡號，爬蟲將跳過此卡</span>
                                            ) : (
                                                groupTargets(item.target_card_numbers).map((group) => {
                                                    const rarityId = group.rarity_id;

                                                    // 用 rid 查表取得稀有度樣式
                                                    const rarityStyle = getRarityStyle(rarityId);
                                                    const rarityInfo = getRarityInfo(rarityId);
                                                    // tooltip 三行內容
                                                    const tooltipLines = group.isManual
                                                        ? ['手動指定卡號']
                                                        : [
                                                            rarityInfo.zh,
                                                            rarityInfo.full,
                                                            group.pack_name,
                                                          ];

                                                    return (
                                                        <div
                                                            key={group.indexes[0]}
                                                            className="relative group/tag flex items-center text-xs px-2 py-1 rounded border transition-colors cursor-default"
                                                            style={rarityStyle}
                                                        >
                                                            <span className="font-mono">{group.card_number}</span>
                                                            {rarityId && (
                                                                <span className="ml-1.5 opacity-75 font-medium">{rarityInfo.short}</span>
                                                            )}
                                                            {!group.isManual && group.indexes.length > 1 && (
                                                                <select
                                                                    value={group.art ?? ''}
                                                                    onChange={(e) => setArt(idx, group, e.target.value)}
                                                                    className="ml-1.5 bg-slate-900 text-white rounded px-1"
                                                                    title="這個版本有兩種圖案"
                                                                >
                                                                    <option value="">原圖異圖都可</option>
                                                                    <option value="原圖">只要原圖</option>
                                                                    <option value="異圖">只要異圖</option>
                                                                </select>
                                                            )}
                                                            <button
                                                                onClick={(e) => { e.stopPropagation(); removeCardId(idx, group); }}
                                                                className="ml-1.5 -mr-0.5 opacity-50 hover:opacity-100 hover:text-danger focus:outline-none transition-opacity"
                                                            >×</button>
                                                            {/* 自訂 tooltip */}
                                                            <div className="pointer-events-none absolute bottom-full left-1/2 -translate-x-1/2 mb-2
                                                                opacity-0 group-hover/tag:opacity-100 transition-opacity duration-150 z-50
                                                                bg-slate-900 border border-slate-600 rounded-lg px-3 py-2 shadow-xl
                                                                text-white whitespace-nowrap text-left min-w-max">
                                                                {tooltipLines.map((line, i) => (
                                                                    <div key={i} className={`leading-5 ${
                                                                        i === 0 ? 'font-bold text-sm' :
                                                                        i === 1 ? 'text-xs text-slate-400' :
                                                                                  'text-xs text-slate-500 mt-0.5'
                                                                    }`}>{line}</div>
                                                                ))}
                                                                {/* 小箭頭 */}
                                                                <div className="absolute top-full left-1/2 -translate-x-1/2
                                                                    border-4 border-transparent border-t-slate-600" />
                                                            </div>
                                                        </div>
                                                    );
                                                })
                                            )}

                                            {/* 手動新增卡號 輸入框 */}
                                            <div className="relative flex items-center">
                                                {numberInputIndex === idx ? (
                                                    <input
                                                        type="text"
                                                        placeholder="輸入卡號..."
                                                        className="bg-slate-900 border border-primary/50 text-white text-xs px-2 py-1 rounded w-24 focus:outline-none focus:border-primary"
                                                        onBlur={() => setNumberInputIndex(null)}
                                                        onKeyDown={(e) => {
                                                            if (e.key === 'Enter' && e.target.value.trim()) {
                                                                addCardId(idx, e.target.value.trim());
                                                                e.target.value = '';
                                                            } else if (e.key === 'Escape') {
                                                                setNumberInputIndex(null);
                                                            }
                                                        }}
                                                        autoFocus
                                                    />
                                                ) : (
                                                    <button
                                                        onClick={() => setNumberInputIndex(idx)}
                                                        className="text-xs text-primary/70 hover:text-primary hover:bg-primary/10 px-2 py-1 rounded transition-colors flex items-center gap-1 border border-dashed border-primary/30"
                                                    >
                                                        <Plus size={12} /> 手動增刪
                                                    </button>
                                                )}
                                            </div>
                                        </div>
                                    </div>
                                </div>
                            </div>
                        );
                    })}

                    {cart.shopping_cart.length === 0 && (
                        <div className="p-12 text-center border border-dashed border-slate-700 bg-surface/50 rounded-xl text-text-muted flex flex-col items-center">
                            <ShoppingCart size={48} className="opacity-20 mb-4 text-primary" />
                            <h3 className="text-lg font-medium text-white mb-2">購物車是空的</h3>
                            <p className="text-sm max-w-sm mb-6">點擊上方「搜尋卡片」來尋找想要的卡片，系統會自動帶入卡號與稀有度。</p>
                            <button
                                onClick={() => navigate(`/project/${projectId}/search`)}
                                className="bg-primary hover:bg-primary-hover text-white px-6 py-2 rounded-lg font-medium transition-colors"
                            >
                                前往搜尋卡片
                            </button>
                        </div>
                    )}
                </div>

                {/* 右欄：設定 */}
                <div className="space-y-6">

                    {/* 專案設定面板 */}
                    <div className="bg-surface border border-slate-700 rounded-lg p-5">
                        <h3 className="text-sm font-bold text-text-muted uppercase tracking-wider mb-4">專案設定</h3>
                        <div className="space-y-4">
                            {/* 🚚 運費 */}
                            <div>
                                <label className="text-sm block mb-1">🚚 運費覆寫</label>
                                <p className="text-xs text-slate-500 mb-2">
                                    空白 = 用賣家實際運費；填寫後每家都用這個金額
                                </p>
                                <div className="flex items-center bg-slate-900 border border-slate-700 rounded-lg overflow-hidden h-9">
                                    <button
                                        className="px-3 text-text-muted hover:text-white hover:bg-slate-800 transition-colors h-full font-bold"
                                        onClick={() => {
                                            const v = Math.max(0, (parseInt(shippingStr) || 0) - 10);
                                            setShippingStr(String(v));
                                            setCart(prev => ({ ...prev, cart_settings: { ...prev.cart_settings, shipping_cost: v } }));
                                        }}
                                    >−</button>
                                    <input
                                        type="text"
                                        inputMode="numeric"
                                        value={shippingStr}
                                        placeholder="實際運費"
                                        onChange={(e) => {
                                            if (e.target.value === '' || /^\d+$/.test(e.target.value)) {
                                                setShippingStr(e.target.value);
                                                // 空值 = null（繼承全域），有值 = 覆蓋
                                                const val = e.target.value === '' ? null : parseInt(e.target.value);
                                                setCart(prev => ({ ...prev, cart_settings: { ...prev.cart_settings, shipping_cost: val } }));
                                            }
                                        }}
                                        onBlur={() => {
                                            if (shippingStr === '') {
                                                setCart(prev => ({ ...prev, cart_settings: { ...prev.cart_settings, shipping_cost: null } }));
                                            } else {
                                                const n = parseInt(shippingStr) || 0;
                                                setShippingStr(String(n));
                                                setCart(prev => ({ ...prev, cart_settings: { ...prev.cart_settings, shipping_cost: n } }));
                                            }
                                        }}
                                        className="flex-1 min-w-0 text-center font-bold text-sm text-white bg-transparent outline-none placeholder:text-slate-600"
                                    />
                                    <button
                                        className="px-3 text-text-muted hover:text-white hover:bg-slate-800 transition-colors h-full font-bold"
                                        onClick={() => {
                                            const v = (parseInt(shippingStr) || 0) + 10;
                                            setShippingStr(String(v));
                                            setCart(prev => ({ ...prev, cart_settings: { ...prev.cart_settings, shipping_cost: v } }));
                                        }}
                                    >+</button>
                                </div>
                            </div>

                            {/* 📦 取貨方式 */}
                            <div>
                                <label className="text-sm block mb-1">📦 可接受的取貨方式</label>
                                <p className="text-xs text-slate-500 mb-2">
                                    賣家都不支援的商品不會列入。有超商時優先用超商，不一定最便宜；想用較便宜的郵寄可取消超商
                                </p>
                                <ShippingMethodPicker
                                    value={cart.cart_settings?.accepted_shipping ?? cart.global_settings?.accepted_shipping ?? ['store', 'post', 'home']}
                                    onChange={(v) => setCart(prev => ({ ...prev, cart_settings: { ...prev.cart_settings, accepted_shipping: v } }))}
                                />
                            </div>

                            {/* ⭐ 露天心選 */}
                            <label className="flex items-center gap-2 text-sm">
                                <input
                                    type="checkbox"
                                    checked={cart.cart_settings?.choice_sellers_only ?? cart.global_settings?.choice_sellers_only ?? false}
                                    onChange={(e) => {
                                        const checked = e.target.checked;
                                        setCart(prev => ({ ...prev, cart_settings: { ...prev.cart_settings, choice_sellers_only: checked } }));
                                    }}
                                />
                                ⭐ 只看露天心選賣家
                            </label>

                            {/* 💰 最低消費 */}
                            <div>
                                <label className="text-sm block mb-1">💰 最低消費覆寫</label>
                                <p className="text-xs text-slate-500 mb-2">
                                    空白 = 用建立專案時的全域設定（{cart.global_settings?.min_purchase_limit ?? 0} 元）
                                </p>
                                <div className="flex items-center bg-slate-900 border border-slate-700 rounded-lg overflow-hidden h-9">
                                    <button
                                        className="px-3 text-text-muted hover:text-white hover:bg-slate-800 transition-colors h-full font-bold"
                                        onClick={() => {
                                            const v = Math.max(0, (parseInt(minPurchaseStr) || 0) - 10);
                                            setMinPurchaseStr(String(v));
                                            setCart(prev => ({ ...prev, cart_settings: { ...prev.cart_settings, min_purchase: v } }));
                                        }}
                                    >−</button>
                                    <input
                                        type="text"
                                        inputMode="numeric"
                                        value={minPurchaseStr}
                                        placeholder={String(cart.global_settings?.min_purchase_limit ?? 0)}
                                        onChange={(e) => {
                                            if (e.target.value === '' || /^\d+$/.test(e.target.value)) {
                                                setMinPurchaseStr(e.target.value);
                                                const val = e.target.value === '' ? null : parseInt(e.target.value);
                                                setCart(prev => ({ ...prev, cart_settings: { ...prev.cart_settings, min_purchase: val } }));
                                            }
                                        }}
                                        onBlur={() => {
                                            if (minPurchaseStr === '') {
                                                setCart(prev => ({ ...prev, cart_settings: { ...prev.cart_settings, min_purchase: null } }));
                                            } else {
                                                const n = parseInt(minPurchaseStr) || 0;
                                                setMinPurchaseStr(String(n));
                                                setCart(prev => ({ ...prev, cart_settings: { ...prev.cart_settings, min_purchase: n } }));
                                            }
                                        }}
                                        className="flex-1 min-w-0 text-center font-bold text-sm text-white bg-transparent outline-none placeholder:text-slate-600"
                                    />
                                    <button
                                        className="px-3 text-text-muted hover:text-white hover:bg-slate-800 transition-colors h-full font-bold"
                                        onClick={() => {
                                            const v = (parseInt(minPurchaseStr) || 0) + 10;
                                            setMinPurchaseStr(String(v));
                                            setCart(prev => ({ ...prev, cart_settings: { ...prev.cart_settings, min_purchase: v } }));
                                        }}
                                    >+</button>
                                </div>
                            </div>

                            {/* 🚫 排除關鍵字 */}
                            <div>
                                <label className="text-sm block mb-1">🚫 專案排除關鍵字</label>
                                <p className="text-xs text-slate-500 mb-2">
                                    建立專案時的全域設定也會一起套用
                                </p>
                                <div className="flex gap-2">
                                    <input
                                        type="text"
                                        value={kwInput}
                                        onChange={(e) => setKwInput(e.target.value)}
                                        onKeyDown={(e) => {
                                            if (e.key === 'Enter') {
                                                e.preventDefault();
                                                const val = kwInput.trim();
                                                if (!val) return;
                                                const existing = cart.cart_settings?.exclude_keywords || [];
                                                if (existing.includes(val)) { setKwInput(''); return; }
                                                setCart(prev => ({
                                                    ...prev,
                                                    cart_settings: {
                                                        ...prev.cart_settings,
                                                        exclude_keywords: [...(prev.cart_settings?.exclude_keywords || []), val],
                                                    },
                                                }));
                                                setKwInput('');
                                            }
                                        }}
                                        placeholder="例如：卡套"
                                        className="flex-1 min-w-0 px-3 py-2 bg-slate-900 border border-slate-700 rounded-lg text-sm text-text
                                                placeholder:text-slate-500 focus:outline-none focus:border-primary
                                                focus:ring-1 focus:ring-primary/50 transition-colors"
                                    />
                                    <button
                                        onClick={() => {
                                            const val = kwInput.trim();
                                            if (!val) return;
                                            const existing = cart.cart_settings?.exclude_keywords || [];
                                            if (existing.includes(val)) { setKwInput(''); return; }
                                            setCart(prev => ({
                                                ...prev,
                                                cart_settings: {
                                                    ...prev.cart_settings,
                                                    exclude_keywords: [...(prev.cart_settings?.exclude_keywords || []), val],
                                                },
                                            }));
                                            setKwInput('');
                                        }}
                                        className="px-3 py-2 bg-primary/20 text-primary rounded-lg hover:bg-primary/30 transition-colors text-sm"
                                    >+</button>
                                </div>
                                <div className="flex flex-wrap gap-1.5 mt-2">
                                    {(cart.cart_settings?.exclude_keywords || []).map((kw, i) => (
                                        <span key={i} className="inline-flex items-center gap-1 px-2 py-0.5 bg-danger/20 text-danger text-xs rounded-full border border-danger/30 font-medium">
                                            {kw}
                                            <button
                                                onClick={() => setCart(prev => ({
                                                    ...prev,
                                                    cart_settings: {
                                                        ...prev.cart_settings,
                                                        exclude_keywords: (prev.cart_settings?.exclude_keywords || []).filter((_, idx) => idx !== i),
                                                    },
                                                }))}
                                                className="hover:text-white transition-colors"
                                            >×</button>
                                        </span>
                                    ))}
                                </div>
                            </div>

                            {/* 🛑 封鎖賣家 */}
                            <div>
                                <label className="text-sm block mb-1">🛑 專案封鎖賣家</label>
                                <p className="text-xs text-slate-500 mb-2">
                                    建立專案時的全域設定也會一起套用
                                </p>
                                <SellerBlockList
                                    sellers={cart.cart_settings?.exclude_seller || []}
                                    names={cart.cart_settings?.seller_names || {}}
                                    onAdd={({ seller_id, store_name }) => setCart(prev => ({
                                        ...prev,
                                        cart_settings: {
                                            ...prev.cart_settings,
                                            exclude_seller: [...(prev.cart_settings?.exclude_seller || []), seller_id],
                                            seller_names: { ...prev.cart_settings?.seller_names, [seller_id]: store_name },
                                        },
                                    }))}
                                    onRemove={(id) => setCart(prev => ({
                                        ...prev,
                                        cart_settings: {
                                            ...prev.cart_settings,
                                            exclude_seller: prev.cart_settings.exclude_seller.filter((s) => s !== id),
                                        },
                                    }))}
                                />
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        </div>
    );
};

export default ProjectDetail;
