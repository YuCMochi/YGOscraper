# YGOscraper

給遊戲王牌友用的本地 app：找出露天上含運費最便宜、而且確實是那張卡的買法。

- 開始任何工作前，先讀 [docs/acceptance.md](docs/acceptance.md)。所有 PR 都照它開發和審查。
- 從 `dev` 開分支，PR 也以 `dev` 為目標。不要合併到 `main`。
- v1.0 之前介面堪用就好，不要花時間美化。
- PR、issue、commit 訊息和程式註解都用繁體中文。

檢查指令：

```bash
pytest -m "not integration"      # 單元測試
pytest -m integration            # 需要能連到露天、Konami 和 GitHub
ruff check .
cd frontend && npm run lint && npm run build
```
