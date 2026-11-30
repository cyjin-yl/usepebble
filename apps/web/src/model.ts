export type Capability = 'switch' | 'frame' | 'hid' | 'power' | 'pair' | 'disconnect'
export type Channel = {
  id: number; label: string; target_id: string | null; width: number | null; height: number | null;
  power_enabled: boolean | null; connected: boolean | null;
  capabilities: Record<Capability, boolean>; reasons: Partial<Record<Capability, string>>;
}
export type Channels = { mode: 'mock' | 'serial'; active_channel: number | null; channels: Channel[] }
export type Trace = { id: string | number; at: number | string; source: string; kind: string; message: string; channel_id?: number | null }
export type Run = { id: string; title: string; status: string; detail: string }
export type Operator = { run: Run | null; events: Trace[]; vlm: { available: boolean; model?: string | null } }
export type Hid = { action: 'press_key'; key: string } | { action: 'type_text'; text: string } |
  { action: 'tap_absolute'; x: number; y: number } | { action: 'move_relative'; dx: number; dy: number }

export async function request<T>(path: string, body?: object, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, body === undefined ? { signal, cache: 'no-store' } : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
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
export const targetName = (channel: Channel) => channel.target_id ?? 'Unassigned'
export const connectionLabel = (channel: Channel) => channel.connected === true ? 'Connected' :
  channel.connected === null && channel.target_id ? 'Connection unknown' :
    channel.power_enabled === false ? 'Rail off' : channel.target_id ? 'Disconnected' : 'Unconfigured'

export function timeLabel(at: Trace['at']) {
  if (typeof at === 'string' && /^\d\d:\d\d:\d\d$/.test(at)) return at
  const time = new Date(typeof at === 'number' && at < 1e12 ? at * 1000 : at)
  return Number.isNaN(time.getTime()) ? '—' : time.toLocaleTimeString('en-GB', { hour12: false })
}
