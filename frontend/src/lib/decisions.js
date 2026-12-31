/**
 * 使用者對商品的決定，存在購物車的 cart_settings。
 * decision 是 'confirmed'（確認就是這張卡）、'excluded'（不要這件），或空字串。
 */

/** 目標卡號的內容，順序不同或重複也算一樣。舊資料的卡號是純字串 */
const targetKey = (targets) => [...new Set(targets.map(
    (t) => (typeof t === 'string' ? `${t}//` : `${t.card_number}/${t.rarity_id ?? ''}/${t.art ?? ''}`)
))].sort().join();

/** 同名的卡可能在購物車裡有好幾筆，後端會合併成一張卡 */
const getTargets = (cart, cardName) => cart.shopping_cart
    .filter((item) => item.card_name_zh === cardName)
    .flatMap((item) => item.target_card_numbers);

const isSameListing = (confirmed, listing) => (
    confirmed.product_id === listing.product_id && confirmed.card_name_zh === listing.card_name_zh
);

/** 購物車裡記的決定。標題或目標卡號改過、或商品不能確認時，之前的確認不算數（後端也是這樣判斷） */
export const getDecision = (cart, listing) => {
    const { exclude_products = [], confirmed_listings = [] } = cart.cart_settings;
    if (exclude_products.includes(listing.product_id)) return 'excluded';
    const confirmed = listing.can_confirm !== false && confirmed_listings.some((c) => (
        isSameListing(c, listing)
        && c.product_name === listing.name
        && targetKey(c.target_card_numbers) === targetKey(getTargets(cart, listing.card_name_zh))
    ));
    return confirmed ? 'confirmed' : '';
};

/** 回傳記下新決定的 cart_settings */
export const withDecision = (cart, listing, decision) => {
    const settings = cart.cart_settings;
    const exclude_products = (settings.exclude_products ?? []).filter((id) => id !== listing.product_id);
    const confirmed_listings = (settings.confirmed_listings ?? []).filter((c) => !isSameListing(c, listing));
    if (decision === 'excluded') exclude_products.push(listing.product_id);
    if (decision === 'confirmed') {
        confirmed_listings.push({
            product_id: listing.product_id,
            card_name_zh: listing.card_name_zh,
            product_name: listing.name,
            target_card_numbers: getTargets(cart, listing.card_name_zh),
        });
    }
    return { ...settings, exclude_products, confirmed_listings };
};

/** 回傳封鎖或解除封鎖賣家後的 cart_settings */
export const withSellerBlocked = (cart, sellerId, storeName, blocked) => {
    const settings = cart.cart_settings;
    const exclude_seller = (settings.exclude_seller ?? []).filter((id) => id !== sellerId);
    const seller_names = { ...settings.seller_names };
    if (blocked) {
        exclude_seller.push(sellerId);
        if (storeName) seller_names[sellerId] = storeName;
    } else {
        delete seller_names[sellerId];
    }
    return { ...settings, exclude_seller, seller_names };
};
