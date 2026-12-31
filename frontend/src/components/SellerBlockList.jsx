import React, { useState } from 'react';
import { Loader2, Plus, X } from 'lucide-react';
import api from '../lib/api';
import ApiErrorBanner from './ApiErrorBanner';

/**
 * 封鎖賣家的輸入框和清單，可以貼賣場連結、商品連結或輸入賣家 ID。
 *
 * sellers 是賣家 ID 列表，names 是 {賣家 ID: 店名}。
 * onAdd 會收到查到的 { seller_id, store_name }，onRemove 會收到賣家 ID。
 */
const SellerBlockList = ({ sellers, names, onAdd, onRemove }) => {
    const [input, setInput] = useState('');
    const [looking, setLooking] = useState(false);
    const [error, setError] = useState(null);

    const add = async () => {
        if (!input.trim() || looking) return;
        setLooking(true);
        setError(null);
        try {
            const { data } = await api.get('/sellers/lookup', { params: { q: input } });
            if (!sellers.includes(data.seller_id)) onAdd(data);
            setInput('');
        } catch (err) {
            setError(err);
        } finally {
            setLooking(false);
        }
    };

    return (
        <>
            <div className="flex gap-2">
                <input
                    type="text"
                    value={input}
                    onChange={(e) => setInput(e.target.value)}
                    onKeyDown={(e) => e.key === 'Enter' && add()}
                    placeholder="貼上賣場或商品網址"
                    className="flex-1 min-w-0 px-3 py-2 bg-slate-900 border border-slate-700 rounded-lg text-sm text-text
                            placeholder:text-slate-500 focus:outline-none focus:border-primary
                            focus:ring-1 focus:ring-primary/50 transition-colors"
                />
                <button
                    onClick={add}
                    disabled={looking}
                    className="px-3 py-2 bg-primary/20 text-primary rounded-lg hover:bg-primary/30 transition-colors"
                    title="封鎖這個賣家"
                >
                    {looking ? <Loader2 className="animate-spin" size={16} /> : <Plus size={16} />}
                </button>
            </div>
            <ApiErrorBanner error={error} onDismiss={() => setError(null)} className="mt-2" />
            <div className="flex flex-wrap gap-2 mt-2">
                {sellers.map((id) => (
                    <span
                        key={id}
                        className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-amber-500/20 text-amber-400
                                text-xs rounded-full border border-amber-500/30 font-medium"
                    >
                        {names[id] || `賣家 ${id}`}
                        <button onClick={() => onRemove(id)} className="hover:text-white" title="解除封鎖">
                            <X size={12} />
                        </button>
                    </span>
                ))}
            </div>
        </>
    );
};

export default SellerBlockList;
