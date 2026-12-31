/**
 * 購物車的讀寫。會寫入購物車的頁面都要用這裡的函式，不能自己呼叫 API。
 *
 * 搜尋頁在背景加入卡片時，使用者可能已經在專案頁編輯同一個購物車。
 * 所以讀寫一次只做一件，而且背景的修改會通知開著的頁面，才不會被舊的內容蓋掉。
 */
import api from './api';

let queue = Promise.resolve();
const listeners = new Set();

const enqueue = (task) => {
    const result = queue.then(task);
    queue = result.catch(() => { /* 失敗由呼叫的人處理，後面的寫入照常進行 */ });
    return result;
};

/** 讀取購物車。會等前面的寫入完成，不會讀到寫入一半之前的內容 */
export const loadCart = (projectId) => enqueue(async () => (
    (await api.get(`/projects/${projectId}/cart`)).data
));

/** 存下整個購物車。輪到這次寫入時才呼叫 getCart，拿到的才是最新的內容。回傳存下的購物車 */
export const saveCart = (projectId, getCart) => enqueue(async () => {
    const cart = getCart();
    await api.post(`/projects/${projectId}/cart`, cart);
    return cart;
});

/** 修改已經存下的購物車。change 收到購物車，要回傳新的物件，不能改原本的。回傳存下的購物車 */
export const updateCart = (projectId, change) => enqueue(async () => {
    const { data } = await api.get(`/projects/${projectId}/cart`);
    const cart = change(data);
    await api.post(`/projects/${projectId}/cart`, cart);
    listeners.forEach((listener) => listener(projectId, change));
    return cart;
});

/** 訂閱 updateCart 的修改，listener 會收到 (projectId, change)。回傳取消訂閱的函式 */
export const onCartUpdate = (listener) => {
    listeners.add(listener);
    return () => listeners.delete(listener);
};
