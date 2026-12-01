export type Capability = 'switch' | 'frame' | 'hid' | 'power' | 'pair' | 'disconnect'
export type Channel = {
  id: number; label: string; target_id: string | null; target_name?: string | null; width: number | null; height: number | null;
  power_enabled: boolean | null; connected: boolean | null;
  capabilities: Record<Capability, boolean>; reasons: Partial<Record<Capability, string>>; gateway?: Gateway;
}
export type Gateway = {
  version: 1; local_only: true; source: 'esp_gpio_latch'; ble_ack: false;
} & ({
  available: true; fitted_channels: number; active_limit: number; qualified_channels: number;
  powered_mask: number; ready_mask: number; faulted: boolean; power_qualified: boolean;
} | { available: false; error: string })
export type Channels = { mode: 'mock' | 'serial'; active_channel: number | null; channels: Channel[] }
export type Trace = { id: string | number; at: number | string; source: string; kind: string; message: string; channel_id?: number | null }
export type Run = { id: string; title: string; status: string; detail: string }
export type Operator = { run: Run | null; events: Trace[]; vlm: { available: boolean; model?: string | null } }
export type Hid = { action: 'press_key'; key: string } | { action: 'type_text'; text: string } |
  { action: 'tap_absolute'; x: number; y: number } | { action: 'move_relative'; dx: number; dy: number }

export type Method = 'GET' | 'POST' | 'PATCH' | 'DELETE'
export async function request<T>(path: string, body?: object, signal?: AbortSignal, method?: Method, headers: Record<string, string> = {}): Promise<T> {
  const response = await fetch(path, {
    method: method ?? (body === undefined ? 'GET' : 'POST'),
    signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(10000)]) : AbortSignal.timeout(10000), cache: 'no-store',
    headers: { ...(body === undefined ? {} : { 'Content-Type': 'application/json' }), ...headers },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  })
  if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) {
    const detail: unknown = await response.json().then((value) => value.detail).catch(() => undefined)
    throw new Error(typeof detail === 'string' ? detail : `Bridge request failed (${response.status}).`)
  }
  return response.json() as Promise<T>
}

export const demoNames = ['Bench Mac', 'Linux station', 'Test phone', 'Spare']
export const demoChannels = (): Channels => ({
  mode: 'mock', active_channel: 1,
  channels: demoNames.map((name, index) => ({
    id: index + 1, label: `CH${index + 1}`, target_id: name,
    width: index === 3 ? null : 1440, height: index === 3 ? null : 900,
    power_enabled: index < 2, connected: index === 0,
    capabilities: { switch: true, frame: index < 3, hid: index < 3, power: true, pair: true, disconnect: true }, reasons: {},
  })),
})
export const demoTrace: Trace[] = [
  { id: 'init', at: '10:41:08', source: 'System', channel_id: null, kind: 'session', message: 'Opened local demo' },
  { id: 'power', at: '10:41:09', source: 'Pebble', channel_id: 1, kind: 'rail', message: 'Enabled TPS22918 rail' },
  { id: 'route', at: '10:41:12', source: 'Operator', channel_id: 1, kind: 'route', message: 'Selected Bench Mac' },
  { id: 'frame', at: '10:41:13', source: 'Receiver', channel_id: 1, kind: 'frame', message: 'Received 1440 × 900 sample frame' },
]
export const demoOperator = (): Operator => ({ run: null, events: demoTrace, vlm: { available: false } })
export const targetName = (channel: Channel) => channel.target_name ?? channel.target_id ?? 'Unassigned'
export const connectionLabel = (channel: Channel) => channel.connected === true ? 'Connected' :
  channel.connected === null && channel.target_id ? 'Connection unknown' :
    channel.power_enabled === false ? 'Rail off' : channel.target_id ? 'Disconnected' : 'Unconfigured'

export function effectMessage(effect: string) {
  switch (effect) {
    case 'uart_drained': return 'Pebble finished forwarding the input. Bluetooth delivery is unverified.'
    case 'local_power_changed': return 'Local power switch updated. Bluetooth connection is unverified.'
    case 'uart_submitted': return 'UART write completed. Device response is not available.'
    case 'simulated': return 'Simulation completed.'
    case 'host_selection': return 'Input channel selected.'
    default: return 'Request accepted by bridge.'
  }
}

export function timeLabel(at: Trace['at']) {
  if (typeof at === 'string' && /^\d\d:\d\d:\d\d$/.test(at)) return at
  const time = new Date(typeof at === 'number' && at < 1e12 ? at * 1000 : at)
  return Number.isNaN(time.getTime()) ? '—' : time.toLocaleTimeString('en-GB', { hour12: false })
}

export type Companion = {
  enrolled: boolean; online: boolean; capabilities: { casting?: boolean; platform?: string };
  session: { state: string; detail?: string }; pending?: { id: string; action: string } | null;
}
export type Device = {
  id: string; name: string; kind: string; width: number; height: number;
  pinned: boolean; auto_connect: boolean; auto_cast: boolean;
  bond_state: string; connected: boolean | null; channel: number | null; companion?: Companion;
}
export type Devices = {
  mode: 'mock' | 'serial'; active_device: string | null;
  capacity: { paired_limit: number; paired_count: number; hardware_channels: number; active_limit: number; connected_count: number | null };
  roaming: { enabled: boolean; idle_seconds: number; min_dwell_seconds: number };
  capabilities: { register: boolean; connect: boolean; disconnect: boolean; roam: boolean };
  devices: Device[];
}
export const demoDevices = (): Devices => ({
  mode: 'mock', active_device: demoNames[0],
  capacity: { paired_limit: 256, paired_count: 8, hardware_channels: 4, active_limit: 4, connected_count: 1 },
  roaming: { enabled: false, idle_seconds: 30, min_dwell_seconds: 15 },
  capabilities: { register: true, connect: true, disconnect: true, roam: true },
  devices: [...demoNames, 'Studio laptop', 'Media PC', 'Living room tablet', 'Workshop PC'].map((name, index) => ({
    id: name, name, kind: index === 2 || index === 6 ? 'mobile' : 'desktop', width: 1440, height: 900,
    pinned: false, auto_connect: false, auto_cast: false, bond_state: 'simulated', connected: index === 0, channel: index === 0 ? 1 : null,
  })),
})
