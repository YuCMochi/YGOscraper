import React from 'react';
import { ExternalLink } from 'lucide-react';

const LABELS = { confirmed: '已確認是這張卡', excluded: '已排除' };
const BUTTON = 'px-3 py-1 rounded border border-slate-600 text-sm hover:bg-slate-700 whitespace-nowrap';

/**
 * 對一件商品做決定的按鈕。已經決定的顯示結果和「復原」。
 *
 * decision 是購物車裡記的決定，onDecide 會收到新的決定（'confirmed'、'excluded' 或空字串）。
 * canConfirm 是 false 時只能排除。
 */
export const DecisionButtons = ({ decision, onDecide, canConfirm = false }) => (
    <div className="flex items-center gap-2 flex-shrink-0">
        {decision ? (
            <>
                <span className="text-sm text-amber-400 whitespace-nowrap">{LABELS[decision]}</span>
                <button onClick={() => onDecide('')} className={BUTTON}>復原</button>
            </>
        ) : (
            <>
                {canConfirm && <button onClick={() => onDecide('confirmed')} className={BUTTON}>就是這張卡</button>}
                <button onClick={() => onDecide('excluded')} className={BUTTON}>不要這件</button>
            </>
        )}
    </div>
);

/** 一件無法判斷、確認過或排除掉的商品。listing 是 GET /listings 的一筆 */
export const ListingRow = ({ listing, decision, onDecide }) => (
    <div className="py-3 flex flex-wrap items-center gap-4">
        <a href={listing.url} target="_blank" rel="noopener noreferrer" className="w-20 h-20 flex-shrink-0 rounded bg-slate-900 overflow-hidden">
            {listing.image_url && (
                <img src={listing.image_url} alt="商品圖" loading="lazy" className="w-full h-full object-contain" />
            )}
        </a>
        <div className="flex-1 min-w-48 text-sm text-text-muted">
            <a href={listing.url} target="_blank" rel="noopener noreferrer" className="text-white hover:text-primary break-words">
                {listing.name} <ExternalLink size={14} className="inline opacity-50" />
            </a>
            <div>單價：NT$ {listing.price}，庫存 {listing.stock_qty}</div>
            {listing.reason && <div>{listing.reason}</div>}
            {listing.warnings && <div className="text-amber-400">請先確認：{listing.warnings}</div>}
            {!listing.can_confirm && <div className="text-amber-400">不知道實際價格，不能加入計算，想買請自己開賣場確認</div>}
        </div>
        <DecisionButtons decision={decision} onDecide={onDecide} canConfirm={listing.can_confirm} />
    </div>
);
