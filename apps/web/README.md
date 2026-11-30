# Pebble WebUI

A Vite, React and TypeScript companion for the four-channel Pebble HID relay. The current target, capture viewport and controls share one workspace; the action trace records what the host tried, not what the target necessarily received.

```sh
npm ci
npm run dev
```

Open the URL Vite prints. `?demo=1` forces an offline simulation and sends no network requests to the bridge. Without the flag, the UI tries the loopback bridge first. If it was connected and drops, inputs stay disabled until it reconnects; the UI does not silently send real input to a simulator.

Run `npm run build` to produce `dist/`. Set `AIRKVM_WEB_DIST` to that directory when starting the Python bridge to serve the application, API and WebSockets from one origin. See the [bridge guide](../../packages/bridge/README.md) and [API contract](../../packages/bridge/API.md). The Vite development server proxies `/api` and `/ws` to `127.0.0.1:8030`. Neither mode is intended as a publicly exposed device control service.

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
```

The smoke script launches the built preview, exercises the Proto UI controls, checks for console and page errors, and writes [`docs/assets/usepebble-web.png`](../../docs/assets/usepebble-web.png). Set `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` to use an existing system Chromium. Set `PEBBLE_SMOKE_URL=http://127.0.0.1:8030` to additionally test same-origin HTTP and WebSocket communication with a running **mock-mode** bridge serving the build. Do not point this integration test at physical hardware.
