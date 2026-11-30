# GitHub 部署指南

機場 Demo 位於既有 repository `jjfishjj/omniverse-ops-starter` 的 `demos/airport-digital-twin-demo/` 子目錄，保留 repo 原有的工廠 starter。GitHub Actions 會檢查此子專案、建置容器，並可發布到 GitHub Container Registry（GHCR）；Web bridge 與 OpenUSD runtime 則在 Docker、VM 或受控 RTX／Omniverse 主機上執行。

## 1. 本機啟動

在 repository 根目錄執行：

```bash
cd demos/airport-digital-twin-demo
cp .env.example .env
docker compose up --build
```

瀏覽 `http://127.0.0.1:8765/web/`。`local-demo` 只適合 PoC，會保留模擬登入與 Demo agent；不可當作正式身分驗證或 Nucleus 發布證據。

## 2. GitHub Actions 與 GHCR

- `.github/workflows/airport-demo-ci.yml`：在機場子目錄變更時執行 Python、Node、USD 語法檢查與 Docker build。
- `.github/workflows/airport-demo-publish.yml`：推送 `airport-v1.0.0` 這類 tag 後，將 image 發布到 `ghcr.io/jjfishjj/omniverse-ops-starter-airport-demo`。

GHCR 發布需要 repository 的 Actions 具有 `packages: write` 權限。image 發布後，可在受控主機使用該 tag 或 digest 拉取。

正式環境應從 secret manager 注入 `AIRPORT_OIDC_PROXY_SECRET`、`AIRPORT_WORKLOAD_PROXY_SECRET`、`AIRPORT_SIGNING_SECRET`、Teams／Slack webhook，以及 `OMNIVERSE_NUCLEUS_URL`；不要把值寫入 repository、`.env` 或 image layer。

## 3. 受控環境啟動

正式部署至少要覆寫：

```bash
AIRPORT_IDENTITY_MODE=oidc-proxy
AIRPORT_CONNECTION_AGENT_DEMO=0
AIRPORT_ALLOW_LEGACY_DEPLOY_TOKEN=0
AIRPORT_REQUIRE_AGENT_ATTESTATION_VERIFIER=1
```

Production 的 Nucleus publish 仍應由已驗證的 RTX／Omniverse Agent 執行。此 Web container 只提供治理控制面與 OpenUSD session layer bridge，不會把 Nucleus 憑證放進瀏覽器。

## 4. GitHub Pages 限制

GitHub Pages 只能提供靜態檔案，不能執行 `src/omniverse_bridge.py`、session layer 寫入、登入、ACL 稽核或 Nucleus 整合。因此本專案的完整 Demo 不以 Pages 作為部署目標；使用 Docker Compose、GHCR 加受控主機，或在有後端的雲端平台部署。

## 5. 版本發布建議

先讓 Pull Request 通過 `airport-demo-ci.yml`，再依現有 Review → Staging → Production 流程建立 `airport-vX.Y.Z` release tag。GHCR image tag 應與 Git tag 對應，回復時保留上一個可驗證的 image digest。
