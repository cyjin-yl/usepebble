# Pebble WebUI

A Vite, React and TypeScript console for the one-to-four-channel Pebble HID relay. The current target, capture viewport, remembered-device library and controls share one workspace; the action trace records what the host tried, not what the target necessarily received.

```sh
npm ci
npm run dev
```

Open the URL Vite prints. `?demo=1` forces an offline simulation and sends no network requests to the bridge. Its device registry is a read-only preview. Without the flag, the UI connects to the loopback bridge; an unavailable or disconnected bridge is shown as offline, disables mutations and retries. Switching a channel's target invalidates its previous frame and input-capture binding.

Bridge mode supports a searchable, paginated remembered-device library, an adjustable connection budget bounded by fitted radios, pinning and roaming eligibility, companion cast controls and explicit removal. The library count is independent of the one-to-four channel navigation. Serial mode shows unverified bond/connectivity states and disables controls that require an unimplemented radio gateway.

Run `npm run build` to produce `dist/`. Set `PEBBLE_WEB_DIST` to that directory when starting the Python bridge to serve the application, API and WebSockets from one origin. See the [bridge guide](../../packages/bridge/README.md) and [API contract](../../packages/bridge/API.md). The Vite development server proxies `/api` and `/ws` to `127.0.0.1:8030`. Neither mode is intended as a publicly exposed device control service.

## Proto UI

The lockfile pins every `@proto.ui/*` package to `0.3.0-rc.1`. The CLI-generated React facade uses `@proto.ui/adapter-react` and `@proto.ui/prototypes-shadcn`. The app imports `@proto.ui/core` for explicit switch label association and imports the generated `proto-ui-style.css` once. Controls use Shadcn Rhea; the application stylesheet sets desktop utility layout and its smaller control radii. The system light/dark preference is the default.

```sh
npx @proto.ui/cli@0.3.0-rc.1 init --prototypes shadcn --yes
for part in button tabs switch select dialog input textarea tooltip label; do
  npx @proto.ui/cli@0.3.0-rc.1 add react "shadcn-$part" --no-interactive
done
```

## Browser verification

```sh
npm run build
npx playwright install chromium
npm run test:smoke
PEBBLE_SMOKE_BRIDGE=1 npm run test:smoke
```

The smoke script launches the built preview, exercises the Proto UI controls, checks for console and page errors, and writes [`docs/assets/usepebble-web.png`](../../docs/assets/usepebble-web.png). `PEBBLE_SMOKE_BRIDGE=1` starts and cleans up its own isolated mock bridge and registry, then checks real HTTP/WebSocket traffic, device creation and selection, pinned state, capacity reduction without forgetting, roaming control, search and narrow-screen layout. Install the Python bridge first; set `PYTHON` to choose its interpreter. Set `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` to use an existing system Chromium. Alternatively, `PEBBLE_SMOKE_URL=http://127.0.0.1:8030` uses an already-running **mock-mode** bridge; that test temporarily creates a device and changes the connection limit. Do not point it at physical hardware.
