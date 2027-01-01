/**
 * fake_sites.mjs - 假的露天和 Konami，讓安裝測試不用連到真的網站
 * ==============================================================
 * 回傳的格式和真實網站相同，只留程式會用到的欄位。
 */
import http from 'node:http';

export const FAKE_CARD = '幻銃士';
const NUMBER = 'SD33-JP017';
// 單價便宜的運費比較貴，所以要真的算過才知道 b 賣家比較划算
export const FAKE_TOTAL = 50;
const LISTINGS = {
    1: { seller: 'a', price: 10, shipping: 60 },
    2: { seller: 'b', price: 30, shipping: 20 },
};

const KONAMI_PAGE = `<!-- ///CardDetail_packlist  --><div class="t_row"> <div class="card_number">${NUMBER}</div>
<div class="pack_name flex_1">p</div> <div class="icon rid_1"><p>N</p><span>ノーマル</span>
</div></div><!-- .icon --><!-- ///`;

function respond({ pathname, searchParams }) {
    if (pathname.startsWith('/search/')) {
        const Rows = searchParams.get('q') === NUMBER ? Object.keys(LISTINGS).map((Id) => ({ Id })) : [];
        return { TotalRows: Rows.length, Rows };
    }
    if (pathname.startsWith('/prod/')) {
        return searchParams.get('id').split(',').map((id) => ({
            ProdId: id, ProdName: `${NUMBER} 普卡`, SellerId: LISTINGS[id].seller,
            PriceRange: [LISTINGS[id].price, LISTINGS[id].price], StockQty: 5, SoldQty: 0, SpecActive: 'N',
        }));
    }
    return {
        data: searchParams.get('gno').split(',').map((id) => (
            { id, num: 5, available: true, deliver_way: { SEVEN: LISTINGS[id].shipping } })),
    };
}

/** 開始服務並回傳網址 */
export async function startFakeSites() {
    const server = http.createServer((request, response) => {
        const url = new URL(request.url, 'http://localhost');
        if (url.pathname.startsWith('/konami')) {
            response.setHeader('Content-Type', 'text/html; charset=utf-8');
            response.end(KONAMI_PAGE);
        } else {
            response.setHeader('Content-Type', 'application/json');
            response.end(JSON.stringify(respond(url)));
        }
    });
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
    return `http://127.0.0.1:${server.address().port}`;
}
