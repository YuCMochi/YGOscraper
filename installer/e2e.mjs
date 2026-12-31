/**
 * e2e.mjs - 在沒有 Python 的 Windows 上測安裝檔
 * ==============================================
 * 用法：node installer/e2e.mjs <舊版安裝檔> <新版安裝檔> <新版版本號> [--live]
 *
 * 露天和 Konami 預設用 fake_sites.mjs 的假資料，加上 --live 才連到真的網站。
 * 卡庫一律從 GitHub 下載。
 *
 * 流程：安裝舊版 → 搬移 v0.4.3 的資料 → 在視窗裡搜尋、計算 → 更新 → 移除 → 裝到中文路徑再跑一次。
 * 會用到真正的使用者資料夾，只能在用完就丟的電腦上執行。
 * 視窗用 Playwright 接上 WebView2 操作，所以測到的是使用者看到的畫面。
 */
import assert from 'node:assert/strict';
import { execFileSync, spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import net from 'node:net';
import path from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { chromium } from 'playwright-core';
import { FAKE_CARD, FAKE_TOTAL, startFakeSites } from './fake_sites.mjs';

const [oldSetup, newSetup, newVersion, mode] = process.argv.slice(2);
const LIVE = mode === '--live';
const DEBUG_PORT = 9222;
const LOCAL = process.env.LOCALAPPDATA;
const INSTALL_DIR = path.join(LOCAL, 'Programs', 'YGOscraper');
const DATA_HOME = path.join(LOCAL, 'YGOscraper');
const SHORTCUT = path.join(process.env.APPDATA, 'Microsoft/Windows/Start Menu/Programs/YGOscraper.lnk');
const UNINSTALL_KEY =
    'HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\{6C5C0C0E-6C0B-4B57-9C39-5B1D1B0E8A47}_is1';
const SHOTS = path.resolve('e2e-screenshots');

// 真實網站選卡號少的卡，查詢次數最少
const CARD = LIVE ? '海晶少女 藍水晶之心' : FAKE_CARD;
const WEBVIEW2_KEY = 'Microsoft\\EdgeUpdate\\Clients\\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

// v0.4.3 實際產生的檔案內容
const LEGACY_PROJECT = '20260101_120000';
const LEGACY_SETTINGS = {
    default_shipping_cost: 75,
    min_purchase_limit: 0,
    global_exclude_keywords: ['卡套'],
    global_exclude_seller: [],
};
const LEGACY_CART = {
    shopping_cart: [{
        card_name_zh: '青眼白龍', required_amount: 2, passcode: '89631139', cid: 4007,
        type: null, atk: null, def: null, level: null, race: null, attribute: null, image_url: null,
        target_card_numbers: [{ card_number: 'SD25-JP001', rarity_id: '1', pack_name: 'x' }],
        ui_inputVisible: false, ui_inputValue: '',
    }],
    global_settings: LEGACY_SETTINGS,
    cart_settings: { shipping_cost: null, min_purchase: null, exclude_keywords: [], exclude_seller: [] },
};

function step(name) {
    console.log(`\n=== ${name}`);
}

function runSetup(file, ...args) {
    const log = path.join(SHOTS, `${path.basename(file)}-${Date.now()}.log`);
    const { status, error } = spawnSync(
        file, ['/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', `/LOG=${log}`, ...args], { timeout: 180000 },
    );
    if (error) {
        // 記錄的最後幾行會寫停在哪一步
        console.error(fs.readFileSync(log, 'utf8').split('\n').slice(-15).join('\n'));
        throw error;
    }
    return status;
}

function registryHas(key) {
    return spawnSync('reg', ['query', key]).status === 0;
}

/** 資料夾裡每個檔案的雜湊，用來確認內容一個位元都沒變 */
function snapshot(dir) {
    return Object.fromEntries(
        fs.readdirSync(dir, { recursive: true, withFileTypes: true })
            .filter((f) => f.isFile())
            .map((f) => path.join(f.parentPath, f.name))
            .sort()
            .map((f) => [f, createHash('sha256').update(fs.readFileSync(f)).digest('hex')]),
    );
}

/** 某個程式所有視窗上的文字 */
function windowText(processName) {
    const script = `
        [Console]::OutputEncoding = [Text.Encoding]::UTF8
        Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
        $ids = (Get-Process | Where-Object Name -match '${processName}').Id
        $all = [Windows.Automation.Condition]::TrueCondition
        [Windows.Automation.AutomationElement]::RootElement.FindAll('Children', $all) |
            Where-Object { $ids -contains $_.Current.ProcessId } |
            ForEach-Object { $_.FindAll('Descendants', $all) } | ForEach-Object { $_.Current.Name }`;
    const text = spawnSync('powershell', ['-NoProfile', '-Command', script], { timeout: 30000 }).stdout.toString();
    console.log(text);
    return text;
}

/** 每半秒檢查一次，直到 check 回傳有內容的值；check 出錯時當作還沒完成 */
async function waitUntil(description, check, seconds = 60) {
    let cause;
    for (let i = 0; i < seconds * 2; i++) {
        try {
            const result = await check();
            if (result) return result;
        } catch (error) {
            cause = error;
        }
        await sleep(500);
    }
    throw new Error(`等了 ${seconds} 秒仍未完成：${description}`, { cause });
}

async function launch(dir, env = {}) {
    const app = spawn(path.join(dir, 'YGOscraper.exe'), {
        env: { ...process.env, YGOSCRAPER_DEBUG_PORT: DEBUG_PORT, YGOSCRAPER_FAKE_SITES: fakeSites, ...env },
    });
    app.exited = new Promise((resolve) => app.on('exit', resolve));
    app.browser = await waitUntil('開啟視窗', () => {
        assert.equal(app.exitCode, null, '程式一開啟就結束了');
        return chromium.connectOverCDP(`http://127.0.0.1:${DEBUG_PORT}`, { timeout: 10000 });
    });
    app.page = await waitUntil('載入畫面', () =>
        app.browser.contexts()[0].pages().find((p) => p.url().startsWith('http://127.0.0.1')));
    await app.page.getByRole('button', { name: '新建專案' }).waitFor();
    app.get = (url) => app.page.evaluate((u) => fetch(u).then((r) => r.json()), url);
    return app;
}

/** 和使用者按右上角的 X 一樣（不加 /F），並確認程式真的結束 */
async function close(app) {
    execFileSync('taskkill', ['/PID', String(app.pid)]);
    const code = await Promise.race([app.exited, sleep(20000, '逾時', { ref: false })]);
    assert.equal(code, 0, `關閉視窗後的結束代碼是 ${code}`);
}

/** 真的露天或 Konami 沒有正常回應，不是安裝檔的問題：在 Actions 上顯示警告，跳過剩下的檢查 */
function warnExternal(reason) {
    assert.ok(LIVE, reason);
    console.log(`::warning title=外部網站沒有正常回應，沒有測到完整的計算::${reason}`);
}

/** 在畫面上建立專案、搜尋、加入購物車、計算。回傳專案 ID，以及有沒有算出結果 */
async function buyOneCard(app, shot) {
    const { page } = app;
    const before = (await app.get('/api/projects')).map((p) => p.id);
    await page.getByRole('button', { name: '新建專案' }).click();
    const project = await waitUntil('建立專案', async () =>
        (await app.get('/api/projects')).map((p) => p.id).find((id) => !before.includes(id)));
    await page.locator(`a[href="/project/${project}"]`).click();
    await page.getByRole('button', { name: /搜尋/ }).first().click();
    // 第一次開啟要先下載卡庫，下載完才能輸入
    const box = page.getByPlaceholder('輸入中文卡名搜尋');
    await box.fill(CARD, { timeout: 120000 });
    await box.press('Enter');
    await page.getByRole('heading', { name: CARD }).waitFor();
    await page.screenshot({ path: path.join(SHOTS, `${shot}-search.png`) });
    await page.getByRole('button', { name: '加入購物車' }).click();
    await page.getByRole('button', { name: '已加入' }).waitFor({ timeout: 90000 });

    // 重新整理也要停在同一頁
    await page.goto(new URL(`/project/${project}`, page.url()).href);
    await page.reload();
    const [item] = (await app.get(`/api/projects/${project}/cart`)).shopping_cart;
    assert.equal(item.card_name_zh, CARD);
    if (item.target_card_numbers.length === 0) {
        warnExternal('Konami 沒有回傳卡號');
        return { project, calculated: false };
    }

    await page.getByRole('button', { name: '執行爬蟲' }).click();
    const run = await waitUntil('計算完成', async () => {
        const status = await app.get(`/api/projects/${project}/run`);
        return ['completed', 'failed'].includes(status.status) && status;
    }, 240);
    if (run.status === 'failed') {
        warnExternal(run.error);
        return { project, calculated: false };
    }
    await page.getByText('估計總花費').waitFor();
    await page.screenshot({ path: path.join(SHOTS, `${shot}-results.png`) });
    const result = await app.get(`/api/projects/${project}/results`);
    const items = result.plan.flatMap((s) => s.items);
    console.log(`總價 ${result.total_cost}：`, items.map((i) => `${i.name} ${i.price}x${i.buy_count}`));
    assert.equal(result.total_cost, result.plan.reduce((n, s) => n + s.subtotal + s.shipping_cost, 0));
    if (result.problems.length > 0 || result.missing_cards.length > 0) {
        warnExternal(JSON.stringify([result.problems, result.missing_cards]));
    } else {
        assert.equal(items.reduce((n, i) => n + i.buy_count, 0), 1);
        assert.equal(items[0].card_name_zh, CARD);
        if (!LIVE) assert.equal(result.total_cost, FAKE_TOTAL);
    }
    return { project, calculated: true };
}

async function assertLegacyData(app) {
    assert.deepEqual(await app.get('/api/migration'), { error: null });
    // 舊的內容要全部都在；新版可以多出帶有預設值的新欄位
    assert.partialDeepStrictEqual(await app.get('/api/settings'), LEGACY_SETTINGS);
    assert.partialDeepStrictEqual(await app.get(`/api/projects/${LEGACY_PROJECT}/cart`), LEGACY_CART);
    await app.page.locator(`a[href="/project/${LEGACY_PROJECT}"]`).getByText('青眼白龍').waitFor();
}

fs.mkdirSync(SHOTS, { recursive: true });
const fakeSites = LIVE ? '' : await startFakeSites();
let app;
process.on('uncaughtException', async (error) => {
    console.error(error);
    await app?.page?.screenshot({ path: path.join(SHOTS, 'failure.png') }).catch(() => {});
    process.exit(1);
});
for (const command of ['python', 'python3', 'py']) {
    assert.notEqual(spawnSync('where', [command]).status, 0, `這台電腦還有 ${command}`);
}
assert.ok(!fs.existsSync(DATA_HOME), '使用者資料夾一開始要是空的');
// 占用開發時用的連接埠，確認程式會自己換一個
net.createServer().listen(8000, '127.0.0.1').unref();

step('安裝舊版');
assert.equal(runSetup(oldSetup), 0);
assert.ok(fs.existsSync(SHORTCUT), '開始功能表沒有捷徑');
assert.ok(registryHas(UNINSTALL_KEY), '「已安裝的應用程式」裡沒有這個程式');
const licenses = fs.readFileSync(path.join(INSTALL_DIR, 'THIRD_PARTY_LICENSES.txt'), 'utf8');
for (const name of ['Python', 'WebView2 SDK', 'pandas', 'highspy', 'pywebview', 'proxy_tools', 'react-dom']) {
    assert.ok(licenses.includes(name), `授權檔裡沒有 ${name}`);
}

step('把 v0.4.3 的 data 資料夾（含唯讀檔）放在程式資料夾，第一次開啟時搬移');
const legacyDir = path.join(INSTALL_DIR, '_internal', 'data');
fs.mkdirSync(path.join(legacyDir, LEGACY_PROJECT), { recursive: true });
fs.writeFileSync(path.join(legacyDir, 'global_settings.json'), JSON.stringify(LEGACY_SETTINGS));
const legacyCart = path.join(legacyDir, LEGACY_PROJECT, 'cart.json');
fs.writeFileSync(legacyCart, JSON.stringify(LEGACY_CART));
fs.chmodSync(legacyCart, 0o444);
app = await launch(INSTALL_DIR);
await assertLegacyData(app);
fs.accessSync(path.join(DATA_HOME, 'data', LEGACY_PROJECT, 'cart.json'), fs.constants.W_OK);

step('只在本機開連接埠');
const ports = execFileSync('netstat', ['-ano', '-p', 'TCP']).toString().split('\n')
    .map((line) => line.trim().split(/\s+/))
    .filter((cols) => cols.at(-1) === String(app.pid) && cols[2]?.endsWith(':0'))
    .map((cols) => cols[1]);
assert.ok(ports.length > 0 && ports.every((p) => p.startsWith('127.0.0.1:')), `開啟的連接埠：${ports}`);

step('搜尋和計算');
const { project, calculated } = await buyOneCard(app, 'old');

step('程式開著時，再開一次不會多一個視窗，也不能更新或移除');
assert.equal(spawnSync(path.join(INSTALL_DIR, 'YGOscraper.exe')).status, 0);
assert.equal(app.exitCode, null);
assert.notEqual(runSetup(newSetup), 0, '程式還開著時不該更新');
runSetup(path.join(INSTALL_DIR, 'unins000.exe'));
await sleep(5000); // 移除程式會換到暫存資料夾繼續執行，要多等一下才看得出有沒有真的移除
assert.ok(registryHas(UNINSTALL_KEY) && fs.existsSync(path.join(INSTALL_DIR, 'YGOscraper.exe')), '程式還開著時不該移除');
assert.equal(app.exitCode, null);
const { version: oldVersion } = await app.get('/api/version');
assert.notEqual(oldVersion, newVersion);
await close(app);

step('更新');
let before = snapshot(DATA_HOME);
fs.chmodSync(legacyCart, 0o666);
fs.writeFileSync(path.join(INSTALL_DIR, '_internal', 'removed_in_new_version.dll'), 'x');
assert.equal(runSetup(newSetup), 0);
assert.deepEqual(snapshot(DATA_HOME), before, '更新動到了使用者資料');
assert.ok(!fs.existsSync(path.join(INSTALL_DIR, '_internal', 'removed_in_new_version.dll')), '舊版的檔案沒清掉');
app = await launch(INSTALL_DIR);
assert.equal((await app.get('/api/version')).version, newVersion);
await assertLegacyData(app);
await app.page.locator(`a[href="/project/${project}"]`).click();
if (calculated) {
    await app.page.getByRole('button', { name: '查看結果' }).click();
    await app.page.getByText('估計總花費').waitFor();
} else {
    await app.page.getByRole('button', { name: '執行爬蟲' }).waitFor();
}
await close(app);

step('移除前說明資料還在');
// 移除程式會換成暫存資料夾裡的 _unins.tmp 或 _iu14D2N.tmp 繼續執行
const uninstaller = '^(unins000|_unins|_iu)';
spawn(path.join(INSTALL_DIR, 'unins000.exe'), { stdio: 'ignore' });
await waitUntil('確認訊息寫出資料的位置', () => windowText(uninstaller).includes('%LOCALAPPDATA%\\YGOscraper'));
execFileSync('powershell', ['-NoProfile', '-Command', `Get-Process | Where-Object Name -match '${uninstaller}' | Stop-Process -Force`]);
assert.ok(fs.existsSync(path.join(INSTALL_DIR, 'YGOscraper.exe')));

step('移除');
before = snapshot(DATA_HOME);
assert.equal(runSetup(path.join(INSTALL_DIR, 'unins000.exe')), 0);
// 移除程式會先把自己複製到暫存資料夾再執行，所以要等它做完
await waitUntil('刪除程式資料夾', () => !fs.existsSync(INSTALL_DIR));
assert.ok(!fs.existsSync(SHORTCUT), '捷徑沒刪掉');
assert.ok(!registryHas(UNINSTALL_KEY), '「已安裝的應用程式」還看得到');
assert.deepEqual(snapshot(DATA_HOME), before, '移除動到了使用者資料');

step('重裝到有中文和空格的路徑，資料夾也用中文');
const chineseDir = path.join(LOCAL, '測試 資料夾', '遊戲王');
assert.equal(runSetup(newSetup, `/DIR=${chineseDir}`), 0);
app = await launch(chineseDir);
await assertLegacyData(app);
await close(app);
app = await launch(chineseDir, { YGOSCRAPER_HOME: path.join(LOCAL, '小明 的資料') });
await buyOneCard(app, 'chinese-path');
await close(app);
assert.equal(runSetup(path.join(chineseDir, 'unins000.exe')), 0);
await waitUntil('刪除程式資料夾', () => !fs.existsSync(chineseDir));

step('電腦缺少 WebView2 時，安裝檔會補裝');
// 只清掉版本號，讓安裝檔以為沒有裝過
execFileSync('reg', ['delete', `HKLM\\SOFTWARE\\WOW6432Node\\${WEBVIEW2_KEY}`, '/v', 'pv', '/f']);
assert.equal(runSetup(newSetup), 0);
await waitUntil('補裝 WebView2', () =>
    [`HKLM\\SOFTWARE\\WOW6432Node\\${WEBVIEW2_KEY}`, `HKCU\\Software\\${WEBVIEW2_KEY}`]
        .some((key) => spawnSync('reg', ['query', key, '/v', 'pv']).status === 0));
app = await launch(INSTALL_DIR);
await assertLegacyData(app);
await close(app);

console.log('\n全部通過');
process.exit(0);
