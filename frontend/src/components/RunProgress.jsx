import React from 'react';
import { Loader2 } from 'lucide-react';

const RUN_STEPS = {
    search: '正在搜尋露天（1/4）',
    details: '正在查詢庫存與運費（2/4）',
    filter: '正在確認是不是目標卡片（3/4）',
    solve: '正在計算最便宜的組合（4/4）',
};

/** 執行中的進度和取消按鈕。progress 是 GET /run 的內容，還沒查到時是 null */
const RunProgress = ({ progress, onCancel }) => (
    <div className="flex items-center gap-3 p-3 rounded-xl border bg-surface border-slate-600 text-sm" role="status">
        <Loader2 className="animate-spin text-primary" size={18} />
        <span className="flex-1">
            {RUN_STEPS[progress?.step] ?? '正在開始'}
            {progress?.total > 0 && `：${progress.done} / ${progress.total}`}
            {progress?.throttled && '（露天要求放慢，等待中）'}
        </span>
        <button onClick={onCancel} className="px-3 py-1 rounded border border-slate-600 hover:bg-slate-700">
            取消執行
        </button>
    </div>
);

export default RunProgress;
