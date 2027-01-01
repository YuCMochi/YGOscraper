import React, { useCallback, useEffect, useState } from 'react';
import { useParams, Link } from 'react-router-dom';
import { ArrowLeft, Loader2, ExternalLink, Package, AlertCircle } from 'lucide-react';
import api from '../lib/api';
import ApiErrorBanner from './ApiErrorBanner';
import RunProgress from './RunProgress';
import { DecisionButtons, ListingRow } from './ListingDecision';
import { getDecision, withDecision, withSellerBlocked } from '../lib/decisions';
import { loadCart, updateCart } from '../lib/cart';
import useRun from '../lib/useRun';

/** 說明一張卡為什麼買不齊，可能同時有兩種原因 */
const describeShortage = (card) => {
    const reasons = [];
    if (card.no_card_numbers) return '沒有填卡號，所以沒有搜尋';
    if (card.search_failed) reasons.push('露天查詢失敗，不一定是缺貨');
    else if (!card.has_listing) reasons.push('沒有符合條件或取貨方式的商品');
    else if (card.out_of_stock > 0) reasons.push(`庫存少 ${card.out_of_stock} 張`);
    if (card.below_min_purchase > 0) reasons.push(`${card.below_min_purchase} 張因為賣家未達最低消費`);
    return reasons.join('、');
};

const ResultsPage = () => {
    const { projectId } = useParams();
    const [results, setResults] = useState(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState('');

    const [listings, setListings] = useState([]); // 無法判斷、確認過或排除掉的商品
    const [cart, setCart] = useState(null);       // 使用者的決定存在 cart_settings
    const [actionError, setActionError] = useState(null);

    const load = useCallback(async () => {
        try {
            const [resultsRes, listingsRes, latestCart] = await Promise.all([
                api.get(`/projects/${projectId}/results`),
                api.get(`/projects/${projectId}/listings`),
                loadCart(projectId),
            ]);
            setResults(resultsRes.data);
            setListings(listingsRes.data);
            setCart(latestCart);
        } catch (err) {
            console.error("Failed to fetch results", err);
            setError(err.response?.status === 404 ? '還沒有計算結果，請回專案按「執行爬蟲」。' : '載入結果失敗');
        } finally {
            setLoading(false);
        }
    }, [projectId]);

    useEffect(() => {
        load();
    }, [load]);

    // 失敗的原因會在重新載入後，由 last_run_error 顯示
    const { running, progress, start, cancel } = useRun(projectId, load);

    const saveSettings = (change) => {
        setActionError(null);
        updateCart(projectId, (latest) => ({ ...latest, cart_settings: change(latest) }))
            .then(setCart)
            .catch(setActionError);
    };
    const decide = (listing, decision) => saveSettings((latest) => withDecision(latest, listing, decision));
    const handleRecalculate = async () => {
        setActionError(null);
        try {
            await loadCart(projectId); // 等還沒存完的決定
            await start('recalculate');
        } catch (err) {
            setActionError(err);
        }
    };

    if (loading) {
        return (
            <div className="flex flex-col items-center justify-center py-20">
                <Loader2 className="animate-spin text-primary mb-4" size={48} />
                <p className="text-text-muted">載入結果中...</p>
            </div>
        );
    }

    if (error || !results) {
        return (
            <div className="max-w-4xl mx-auto py-10">
                <div className="flex items-center gap-4 mb-8">
                    <Link to={`/project/${projectId}`} className="p-2 hover:bg-slate-700 rounded-full transition-colors text-text-muted hover:text-white">
                        <ArrowLeft size={24} />
                    </Link>
                    <h1 className="text-2xl font-bold">爬蟲結果（{projectId}）</h1>
                </div>
                <div className="bg-surface border border-slate-700 rounded-xl p-12 text-center flex flex-col items-center">
                    <AlertCircle size={48} className="text-danger/50 mb-4" />
                    <h2 className="text-xl font-bold text-white mb-2">無法顯示結果</h2>
                    <p className="text-text-muted">{error || '發生未知錯誤'}</p>
                    <Link to={`/project/${projectId}`} className="mt-6 bg-primary/20 text-primary hover:bg-primary hover:text-white px-6 py-2 rounded-lg font-medium transition-colors">
                        返回專案
                    </Link>
                </div>
            </div>
        );
    }

    // 目前的決定和這份結果算的時候不同，要重新計算才會生效
    const blockedSellers = cart.cart_settings.exclude_seller ?? [];
    const hasChanges = listings.some((listing) => getDecision(cart, listing) !== listing.decision)
        || results.plan.some((seller) => (
            blockedSellers.includes(seller.seller)
            || seller.items.some((item) => getDecision(cart, item) === 'excluded')
        ));

    const decided = listings.filter((listing) => listing.decision);
    const unclearByCard = Map.groupBy(
        listings.filter((listing) => !listing.decision), (listing) => listing.card_name_zh,
    );
    const missingNames = results.missing_cards.map((card) => card.card_name_zh);
    const renderListing = (listing) => (
        <ListingRow
            key={`${listing.product_id}/${listing.card_name_zh}`}
            listing={listing}
            decision={getDecision(cart, listing)}
            onDecide={(decision) => decide(listing, decision)}
        />
    );

    return (
        <div className="max-w-6xl mx-auto space-y-6 pb-20">
            {/* 頂部導覽 */}
            <div className="flex items-center gap-4 mb-8">
                <Link to={`/project/${projectId}`} className="p-2 hover:bg-slate-700 rounded-full transition-colors text-text-muted hover:text-white border border-slate-700 bg-surface">
                    <ArrowLeft size={24} />
                </Link>
                <div className="flex-1">
                    <h1 className="text-2xl font-bold flex items-center gap-2">
                        <Package className="text-primary" />
                        最佳購買方案
                    </h1>
                    <p className="text-text-muted text-sm mt-1 mb-0">
                        專案：{projectId}
                        {results.calculated_at && `，計算時間：${new Date(results.calculated_at).toLocaleString('zh-TW')}`}
                        {results.searched_at && `，價格和庫存是 ${new Date(results.searched_at).toLocaleString('zh-TW')} 查到的`}
                    </p>
                </div>
            </div>

            <ApiErrorBanner error={actionError} onDismiss={() => setActionError(null)} />
            {running && <RunProgress progress={progress} onCancel={() => cancel().catch(setActionError)} />}
            {!running && (
                <div className={`flex items-center justify-between gap-4 p-3 rounded-xl border bg-surface ${hasChanges ? 'sticky top-0 z-10 border-amber-500/50' : 'border-slate-700'}`}>
                    <span className="text-sm">
                        {hasChanges
                            ? '你的決定已經存好，重新計算後才會反映在下面的方案。不用重新搜尋露天。'
                            : '在專案頁改了張數、封鎖賣家等設定後，可以用上次搜尋到的商品重新計算，不用重新搜尋露天。'}
                    </span>
                    <button onClick={handleRecalculate} className="flex-shrink-0 bg-primary hover:bg-primary-hover text-white px-4 py-2 rounded-lg font-bold">
                        重新計算
                    </button>
                </div>
            )}

            {results.last_run_error && (
                <ApiErrorBanner error={`最近一次執行失敗：${results.last_run_error} 下面是之前算出的結果，價格和庫存可能已經改變。`} />
            )}
            {results.problems?.map((problem) => <ApiErrorBanner key={problem} error={problem} />)}

            {/* 總結區塊 */}
            <div className="bg-gradient-to-br from-indigo-900/40 to-slate-900 border border-indigo-500/30 rounded-xl p-6 shadow-xl mb-8">
                <div className="flex flex-wrap items-center justify-between gap-6">
                    <div>
                        <h2 className="text-text-muted font-medium mb-1">估計總花費 (含運費)</h2>
                        <div className="text-4xl font-black text-transparent bg-clip-text bg-gradient-to-r from-emerald-400 to-cyan-400">
                            NT$ {results.total_cost}
                        </div>
                    </div>
                    <div className="flex gap-8 text-center bg-slate-900/50 p-4 rounded-xl border border-slate-800">
                        <div>
                            <div className="text-text-muted text-sm mb-1">總卡片花費</div>
                            <div className="text-xl font-bold text-white">NT$ {results.total_item_cost}</div>
                        </div>
                        <div className="w-px bg-slate-800"></div>
                        <div>
                            <div className="text-text-muted text-sm mb-1">總運費</div>
                            <div className="text-xl font-bold text-rose-400">NT$ {results.total_shipping_cost}</div>
                        </div>
                    </div>
                </div>
            </div>

            {results.plan.length > 0 && (
                <p className="text-sm text-amber-400">
                    運費沒有算進賣家自訂的合併運費和滿額免運，實際金額可能不同，請以露天結帳頁為準。
                </p>
            )}

            {/* 缺失卡片提示 */}
            {results.missing_cards && results.missing_cards.length > 0 && (
                <div className="bg-rose-900/20 border border-rose-500/30 rounded-xl p-6 mb-8">
                    <h3 className="text-lg font-bold text-rose-400 mb-3 flex items-center gap-2">
                        <AlertCircle size={20} />
                        買不齊的卡片 ({results.missing_cards.length})
                    </h3>
                    <p className="text-text-muted text-sm mb-3">以上金額不含這些缺少的張數。</p>
                    <div className="flex flex-wrap gap-2">
                        {results.missing_cards.map((card) => (
                            <span key={card.card_name_zh} className="bg-rose-950 text-rose-300 border border-rose-800/50 px-3 py-1 rounded text-sm font-medium">
                                {card.card_name_zh}：需要 {card.required} 張，缺 {card.missing} 張（{describeShortage(card)}）
                                {card.no_card_numbers && <Link to={`/project/${projectId}`} className="underline ml-1">回專案補卡號</Link>}
                                {card.unclear_listings > 0 && `，另有 ${card.unclear_listings} 件商品無法判斷版本，可以在下面確認`}
                                {card.not_choice_listings > 0 && `，另有 ${card.not_choice_listings} 件可能符合的商品不是露天心選賣家，可以取消「只看露天心選賣家」再試`}
                                {card.unknown_choice_listings > 0 && `，另有 ${card.unknown_choice_listings} 件商品查不到是不是露天心選賣家，沒有列入`}
                            </span>
                        ))}
                    </div>
                </div>
            )}

            {/* 賣家列表 (計畫內容) */}
            <div className="space-y-6">
                <h3 className="text-xl font-bold text-white pl-2 border-l-4 border-primary">賣家訂單清單 ({results.plan.length})</h3>

                {results.plan.map((seller, idx) => (
                    <div key={idx} className="bg-surface border border-slate-700 rounded-xl overflow-hidden shadow-lg hover:border-slate-500 transition-colors">
                        <div className="bg-slate-800/80 p-4 border-b border-slate-700 flex flex-wrap justify-between items-center gap-4">
                            <div>
                                <h4 className="text-lg font-bold text-white mb-1"><span className="text-primary mr-2">#{idx + 1}</span> {seller.store_name || `賣家 ${seller.seller}`}</h4>
                                {seller.store_url && (
                                    <a href={seller.store_url} target="_blank" rel="noopener noreferrer" className="text-sm text-primary hover:underline">開啟賣場</a>
                                )}
                                <div className="text-sm text-text-muted">小計: <span className="text-emerald-400 font-bold ml-1">NT$ {seller.subtotal}</span></div>
                                <button
                                    onClick={() => saveSettings((latest) => withSellerBlocked(
                                        latest, seller.seller, seller.store_name, !blockedSellers.includes(seller.seller),
                                    ))}
                                    className="mt-1 text-sm text-text-muted underline hover:text-white"
                                >
                                    {blockedSellers.includes(seller.seller) ? '已封鎖這個賣家，按這裡復原' : '不要跟這個賣家買'}
                                </button>
                            </div>
                            <div className="text-sm bg-slate-900 px-4 py-2 rounded-lg border border-slate-700">
                                <span className="text-text-muted mr-3">商品: <span className="text-white font-medium">{seller.items.length}件</span></span>
                                <span className="text-text-muted">運費: <span className="text-rose-400 font-medium">NT$ {seller.shipping_cost}</span>{seller.shipping_method && `（${seller.shipping_method}）`}</span>
                                {seller.shipping_estimated && (
                                    <p className="text-amber-400 mt-1">運費是估計值，賣家的寄送方式不明，下單前請確認</p>
                                )}
                            </div>
                        </div>

                        <div className="divide-y divide-slate-800/50">
                            {seller.items.map((item, itemIdx) => (
                                <div key={itemIdx} className="p-4 hover:bg-slate-800/30 transition-colors flex flex-wrap items-center gap-4">
                                    <div className="flex-1 min-w-0">
                                        <div className="flex items-center gap-2 mb-1">
                                            <a href={item.url} target="_blank" rel="noopener noreferrer" className="font-bold text-white hover:text-primary transition-colors flex items-center gap-1.5 truncate">
                                                {item.name}
                                                <ExternalLink size={14} className="opacity-50" />
                                            </a>
                                        </div>
                                        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-text-muted">
                                            <span>需求卡片: <span className="text-slate-300 font-medium">{item.card_name_zh}</span></span>
                                            <span>單價: NT$ {item.price}</span>
                                            <span>數量: <span className="text-white font-bold">{item.buy_count}</span></span>
                                        </div>
                                        {item.warnings && (
                                            <div className="mt-1 text-sm text-amber-400">請先確認：{item.warnings}</div>
                                        )}
                                    </div>
                                    <div className="text-right flex-shrink-0">
                                        <div className="font-bold text-emerald-400">NT$ {item.price * item.buy_count}</div>
                                    </div>
                                    <DecisionButtons decision={getDecision(cart, item)} onDecide={(decision) => decide(item, decision)} />
                                </div>
                            ))}
                        </div>
                    </div>
                ))}
            </div>

            {unclearByCard.size > 0 && (
                <div className="space-y-3">
                    <h3 className="text-xl font-bold text-white pl-2 border-l-4 border-primary">無法判斷的商品</h3>
                    <p className="text-sm text-text-muted">這些商品沒有列入計算。看過商品後按「就是這張卡」，重新計算時就會一起比價。便宜的排前面。</p>
                    {[...unclearByCard].map(([name, cardListings]) => (
                        <details key={name} open={missingNames.includes(name)} className="bg-surface border border-slate-700 rounded-xl px-4 py-3">
                            <summary className="cursor-pointer font-bold">
                                {name}：{cardListings.length} 件{missingNames.includes(name) && <span className="text-rose-400">（買不齊）</span>}
                            </summary>
                            <div className="divide-y divide-slate-800">{cardListings.map(renderListing)}</div>
                        </details>
                    ))}
                </div>
            )}

            {decided.length > 0 && (
                <details className="bg-surface border border-slate-700 rounded-xl px-4 py-3">
                    <summary className="cursor-pointer font-bold">你確認或排除過的商品：{decided.length} 件</summary>
                    <div className="divide-y divide-slate-800">{decided.map(renderListing)}</div>
                </details>
            )}

            <div className="mt-8 text-center">
                <Link to={`/project/${projectId}`} className="inline-flex items-center gap-2 text-text-muted hover:text-white hover:underline transition-all">
                    <ArrowLeft size={16} /> 返回專案購物車
                </Link>
            </div>
        </div>
    );
};

export default ResultsPage;
