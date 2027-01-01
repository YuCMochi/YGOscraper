import { useCallback, useEffect, useEffectEvent, useState } from 'react';
import api from './api';

/**
 * 專案在背景執行的狀態：執行爬蟲，或用上次搜尋到的商品重新計算。
 *
 * 打開頁面時如果已經在執行，會接著顯示進度。執行中每秒查一次。
 * onFinish 會收到最後的 { status, error }，或查不到進度時的錯誤物件（放在 error）。
 */
const useRun = (projectId, onFinish) => {
    const [running, setRunning] = useState(false);
    const [progress, setProgress] = useState(null);
    const finish = useEffectEvent(onFinish);

    useEffect(() => {
        api.get(`/projects/${projectId}/run`)
            .then(({ data }) => setRunning(data.status === 'running'))
            .catch(() => { /* 查不到就當作沒有在執行 */ });
    }, [projectId]);

    useEffect(() => {
        if (!running) return;
        let timer;
        let active = true;
        const poll = async () => {
            let result;
            try {
                const { data } = await api.get(`/projects/${projectId}/run`);
                result = data.status === 'idle'
                    ? { status: 'failed', error: '程式重新啟動過，請再執行一次。' }
                    : data;
            } catch (error) {
                result = { status: 'failed', error };
            }
            if (!active) return;
            if (result.status === 'running') {
                setProgress(result);
                timer = setTimeout(poll, 1000);
                return;
            }
            setRunning(false);
            setProgress(null);
            finish(result);
        };
        poll();
        return () => {
            active = false;
            clearTimeout(timer);
        };
    }, [running, projectId]);

    /** action 是 run（執行爬蟲）或 recalculate（重新計算） */
    const start = useCallback(async (action) => {
        await api.post(`/projects/${projectId}/${action}`);
        setRunning(true);
    }, [projectId]);

    const cancel = useCallback(() => api.delete(`/projects/${projectId}/run`), [projectId]);

    return { running, progress, start, cancel };
};

export default useRun;
